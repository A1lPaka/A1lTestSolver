"""Один запуск: от подготовки до выгрузки модели."""
import asyncio
import logging
import time

from ..events import ErrorHappened, Event, Finished, Listener, Note, Outcome, Stage, StageStarted
from ..model import QuizModel, check_model
from ..session import TestSession
from ..sources import Chrome, ChromeTab
from .history import RunHistory, RunRecord
from .preparation import TestPreparation
from .quiz_agent import QuizAgent
from .report import Report
from .run_log import RunLog
from .settings import Settings
from .task_text import TaskText

_SCORE_TIMEOUT = 25
_SCORE_TIMEOUT_STOPPED = 5   # остановили вручную: берём результат, только если он уже на экране
_FAILED = {
    Stage.PREPARING: "Не удалось подготовиться к тесту",
    Stage.CONNECTING: "Не удалось подключить агента к вкладке с тестом",
    Stage.SOLVING: "Агент завершился с ошибкой",
}


class TestRun:
    """Проводит один тест: run — весь путь, stop — остановка. О ходе сообщает событиями, сам ничего не печатает
    и не спрашивает. Чем бы всё ни кончилось, модель выгружается, а последним приходит Finished."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, settings: Settings, chrome: Chrome, log: RunLog, history: RunHistory, tell: Listener) -> None:
        """chrome уже подключён: из него выбирали вкладки."""
        self._settings = settings
        self._chrome = chrome
        self._log = log
        self._history = history
        self._listener = tell
        self._preparation = TestPreparation(settings, chrome, self._tell)
        self._session: TestSession | None = None
        self._model: QuizModel | None = None
        self._agent: QuizAgent | None = None
        self._stage = Stage.PREPARING
        self._started_at = 0.0
        self._work: asyncio.Task | None = None   # подготовка и решение: то, что прерывает stop
        self._loop: asyncio.AbstractEventLoop | None = None
        self._is_stopped = False

    async def run(self, test_tab: ChromeTab, note_tabs: list[ChromeTab]) -> Outcome:
        """Весь тест. Один объект — один запуск."""
        report = None
        outcome = Outcome.FAILED
        try:
            outcome = await self._do_work(test_tab, note_tabs)
            if self._stage is Stage.SOLVING:   # отчёт нужен, даже если решение прервали
                report = await self._make_report(test_tab, outcome)
        finally:
            await self._release()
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
        if self._agent is not None:
            self._agent.stop()   # если browser-use проглотит отмену, следующий шаг он всё равно не начнёт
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
        await asyncio.to_thread(check_model, self._settings.model)
        await self._preparation.prepare(test_tab, note_tabs)
        self._chrome.show(test_tab)
        self._start_stage(Stage.CONNECTING)
        await self._connect(test_tab)
        self._start_stage(Stage.SOLVING)
        await self._agent.run()

    def _start_stage(self, stage: Stage) -> None:
        if self._is_stopped:   # остановили, когда прошлый этап уже заканчивался
            raise asyncio.CancelledError
        self._stage = stage
        self._tell(StageStarted(stage))

    async def _connect(self, test_tab: ChromeTab) -> None:
        """Создаёт агента. Память об ответах и лимит поисков у новой сессии пустые, а тема и конспекты уже готовы."""
        self._started_at = time.perf_counter()
        subject = self._preparation.subject
        task = TaskText(self._settings, subject).build(test_tab.title, self._preparation.notes)
        self._session = TestSession(self._settings, subject, self._preparation.library, self._tell)
        self._model = QuizModel(self._settings, self._session)
        self._agent = QuizAgent(self._settings, self._session, self._model)
        await self._agent.connect(self._chrome.ws_url, test_tab.id, task)
        self._log.attach()

    # --- отчёт ---
    async def _make_report(self, test_tab: ChromeTab, outcome: Outcome) -> Report:
        seconds = time.perf_counter() - self._started_at
        self._tell(StageStarted(Stage.READING_SCORE))
        score = await self._read_score(_SCORE_TIMEOUT_STOPPED if outcome is Outcome.STOPPED else _SCORE_TIMEOUT)
        report = Report(test_tab, self._session.book.log, self._agent.steps, score, seconds)
        self._save(report)
        return report

    async def _read_score(self, timeout: float) -> str:
        try:
            return await asyncio.wait_for(self._session.result.final_score(), timeout)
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

    def _record(self, report: Report) -> RunRecord:
        return RunRecord(
            date=time.strftime("%d.%m.%Y", report.finished_at), time=time.strftime("%H:%M", report.finished_at),
            title=report.tab.title, url=report.tab.url, score=report.score, answers=str(len(report.answers)),
            seconds=f"{report.seconds:.0f}", log_name=self._log.path.name)

    # --- конец ---
    async def _release(self) -> None:
        """Освобождает память видеокарты и отключается от Chrome. Сам Chrome остаётся открытым."""
        try:
            if self._model is not None:
                await self._unload_model()
        finally:
            if self._agent is not None:
                await self._agent.close()

    async def _unload_model(self) -> None:
        self._tell(StageStarted(Stage.UNLOADING))
        try:
            await asyncio.to_thread(self._model.unload)
            self._tell(Note("Модель выгружена, память освобождена."))
        except Exception as error:
            self._tell(Note(f"Не удалось выгрузить модель ({error}). Вручную: ollama stop {self._settings.model}"))
