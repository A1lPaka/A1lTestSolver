"""Один запуск: от подготовки до выгрузки модели."""
import asyncio
import logging
import time
from dataclasses import replace
from functools import partial

from ..events import ErrorHappened, Event, Finished, HumanChoice, Listener, Note, Outcome, Stage, StageStarted
from ..sources import Chrome, ChromeTab
from .history import RunHistory, RunRecord
from .human_question import HumanQuestion
from .preparation import TestPreparation
from .report import Report
from .run_log import RunLog
from .score_watch import ScoreWatch
from .settings import Settings
from .solvers_list import create_solver

_SCORE_TIMEOUT = 5   # сек: берём результат, только если он уже на экране; появится позже — заметит ScoreWatch
_FAILED = {
    Stage.PREPARING: "Не удалось подготовиться к тесту",
    Stage.CONNECTING: "Не удалось подключить агента к вкладке с тестом",
    Stage.SOLVING: "Агент завершился с ошибкой",
}


class TestRun:
    """Проводит один тест: run — весь путь, stop — остановка. О ходе сообщает событиями, сам ничего не печатает
    и не спрашивает. Чем бы всё ни кончилось, решатель всё освобождает, а последним приходит Finished."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, settings: Settings, chrome: Chrome, log: RunLog, history: RunHistory, tell: Listener) -> None:
        """chrome уже подключён: из него выбирали вкладки."""
        self._settings = settings
        self._chrome = chrome
        self._log = log
        self._history = history
        self._listener = tell
        self._human = HumanQuestion(chrome, self._tell)
        self._preparation = TestPreparation(settings, chrome, self._human, self._tell)
        self._solver = create_solver(settings, self._tell)
        self._stage = Stage.PREPARING
        self._started_at = 0.0
        self._work: asyncio.Task | None = None   # подготовка и решение: то, что прерывает stop
        self._loop: asyncio.AbstractEventLoop | None = None
        self._is_stopped = False
        self.score_watch: ScoreWatch | None = None   # после теста: кто дождётся балла; пусто — ждать нечего

    async def run(self, test_tab: ChromeTab, note_tabs: list[ChromeTab]) -> Outcome:
        """Весь тест. Один объект — один запуск."""
        report = None
        outcome = Outcome.FAILED
        logging.info("Решатель: %s, модель: %s, размышления: %s. Вкладка: «%s» %s. Вкладок с конспектами: %d.",
                     self._settings.solver.name, self._settings.model, self._settings.think, test_tab.title, test_tab.url, len(note_tabs))
        try:
            outcome = await self._do_work(test_tab, note_tabs)
            if self._stage is Stage.SOLVING:   # отчёт нужен, даже если решение прервали
                report = await self._make_report(test_tab)
                if outcome is Outcome.DONE and not report.score:
                    self.score_watch = ScoreWatch(self._chrome, test_tab, self._solver.result_place,
                                                  partial(self._save_late_score, report))
        finally:
            await self._solver.release()
        self._tell(Finished(outcome, report.summary, report.score, report.seconds) if report else Finished(outcome))
        return outcome

    def _tell(self, event: Event) -> None:
        """Сообщает о событии. Окно уже закрыто или не справилось — это не повод бросать тест и не выгружать модель."""
        try:
            self._listener(event)
        except Exception:
            logging.exception("Событие %s не доставлено", type(event).__name__)

    def stop(self) -> None:
        """Прерывает работу, даже посреди размышлений модели. Можно вызывать из другого потока, например из окна."""
        self._is_stopped = True
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cancel_work)

    def choose(self, choice: HumanChoice) -> None:
        """Человек ответил на HumanNeeded с кнопками. Тоже можно вызывать из другого потока."""
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._human.answer, choice)

    # --- работа, которую можно прервать ---
    async def _do_work(self, test_tab: ChromeTab, note_tabs: list[ChromeTab]) -> Outcome:
        self._loop = asyncio.get_running_loop()
        self._work = asyncio.create_task(self._solve(test_tab, note_tabs))
        if self._is_stopped:   # остановили раньше, чем начали
            self._cancel_work()
        try:
            await asyncio.wait({self._work})
        except asyncio.CancelledError:   # Ctrl+C в консоли
            self._is_stopped = True
            self._cancel_work()
            await asyncio.wait({self._work})
        return self._outcome()

    def _cancel_work(self) -> None:
        if self._work.done():
            return
        self._solver.stop()
        self._work.cancel()

    def _outcome(self) -> Outcome:
        """Чем кончилась работа. Об ошибке и остановке сообщает сразу, не дожидаясь отчёта."""
        if self._is_stopped:
            self._tell(Note("Остановлено пользователем."))
            return Outcome.STOPPED
        # отмена без просьбы пользователя — тоже ошибка: так browser-use бросает зависшую работу
        error = asyncio.CancelledError("работа прервана") if self._work.cancelled() else self._work.exception()
        if error is None:
            return Outcome.DONE
        logging.error("%s", _FAILED[self._stage], exc_info=error)
        self._tell(ErrorHappened(f"{_FAILED[self._stage]}: {error}"))
        return Outcome.FAILED

    async def _solve(self, test_tab: ChromeTab, note_tabs: list[ChromeTab]) -> None:
        self._start_stage(Stage.PREPARING)
        await self._solver.check()
        await self._preparation.prepare(test_tab, note_tabs)
        self._chrome.show(test_tab)
        self._start_stage(Stage.CONNECTING)
        await self._connect(test_tab)
        self._start_stage(Stage.SOLVING)
        await self._solver.run()

    def _start_stage(self, stage: Stage) -> None:
        if self._is_stopped:   # остановили, когда прошлый этап уже заканчивался
            raise asyncio.CancelledError
        self._stage = stage
        self._tell(StageStarted(stage))

    async def _connect(self, test_tab: ChromeTab) -> None:
        self._started_at = time.perf_counter()
        await self._solver.connect(self._chrome.ws_url, test_tab, self._preparation)
        self._log.attach()

    # --- отчёт ---
    async def _make_report(self, test_tab: ChromeTab) -> Report:
        seconds = time.perf_counter() - self._started_at
        self._tell(StageStarted(Stage.READING_SCORE))
        score = await self._read_score()
        report = Report(test_tab, self._solver.answers, self._solver.steps, score, seconds)
        self._save(report)
        return report

    async def _read_score(self) -> str:
        try:
            return await asyncio.wait_for(self._solver.read_score(), _SCORE_TIMEOUT)
        except Exception:
            return ""

    def _save(self, report: Report) -> None:
        """Отчёт и строка в журнале. Файл занят — не страшно: ответы придут в Finished."""
        try:
            self._history.add(self._record(report))
        except Exception as error:
            self._tell(Note(f"Не удалось записать журнал прогонов ({error})."))
        try:
            report.save(self._settings.report_file)
            self._tell(Note(f"Отчёт сохранён в файл {self._settings.report_file}, полный лог — {self._log.path}"))
        except Exception as error:
            self._tell(Note(f"Не удалось сохранить отчёт ({error})."))

    def _save_late_score(self, report: Report, score: str) -> None:
        """Балл узнали, когда всё уже записано: вписываем его в журнал, отчёт и лог."""
        for save in (partial(self._history.set_score, self._log.path.name, score),
                     partial(replace(report, score=score).save, self._settings.report_file),
                     partial(self._log.add_line, f"Результат на странице: {score}")):
            try:
                save()
            except Exception:
                logging.exception("Балл записан не везде")

    def _record(self, report: Report) -> RunRecord:
        return RunRecord(
            date=time.strftime("%d.%m.%Y", report.finished_at), time=time.strftime("%H:%M", report.finished_at),
            title=report.tab.title, url=report.tab.url, score=report.score, answers=str(len(report.answers)),
            seconds=f"{report.seconds:.0f}", log_name=self._log.path.name)
