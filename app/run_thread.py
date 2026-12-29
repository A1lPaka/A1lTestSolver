"""Один тест в своём потоке: окно в это время не зависает."""
import asyncio
import logging
from dataclasses import replace

from PySide6.QtCore import QThread, Signal

from solver.events import ErrorHappened, Event, Finished, HumanChoice, Outcome
from solver.run.event_printer import EventPrinter
from solver.run.history import RunHistory
from solver.run.run_log import RunLog
from solver.run.score_watch import ScoreWatch
from solver.run.settings import Settings, SolverKind
from solver.run.test_run import TestRun
from solver.sources import Chrome, ChromeTab
from ui.choices import Persona, PersonaMode, SolverChoice, StartChoice

OWN_PERSONA = "standard"    # так Settings называет обычную личность модели
SOLVERS = {SolverChoice.MODEL: SolverKind.MODEL, SolverChoice.GOOGLE: SolverKind.GOOGLE}


def persona_setting(persona: Persona) -> str:
    """Выбор из окна в том виде, в каком его ждёт Settings.persona."""
    if persona.mode is PersonaMode.OFF:
        return ""
    return persona.character.strip() or OWN_PERSONA


class RunThread(QThread):
    """Проводит тест, который выбрали в окне, и пересылает окну события. Один объект — один тест."""
    happened = Signal(object)    # Event; Finished всегда последний и приходит, когда лог уже закрыт

    def __init__(self, settings: Settings, choice: StartChoice) -> None:
        super().__init__()
        self._choice = choice
        settings = replace(settings, solver=SOLVERS[choice.solver], model=choice.model,
                           persona=persona_setting(choice.persona))
        self._chrome = Chrome(settings.port)
        self._log = RunLog(settings)
        self._printer = EventPrinter()
        self._finished = Finished(Outcome.FAILED)
        self._test = TestRun(settings, self._chrome, self._log, RunHistory(settings.history_file), self._tell)

    def run(self) -> None:
        """Это выполняется в отдельном потоке."""
        try:
            self._log.start()
            asyncio.run(self._test.run(*self._find_tabs()))
        except Exception as error:
            logging.exception("Тест прерван")
            self._tell(ErrorHappened(str(error) or type(error).__name__))
        finally:
            self._log.stop()
        self.happened.emit(self._finished)

    def stop(self) -> None:
        """Просит закончить и не ждёт: в конце, как всегда, придёт Finished."""
        self._test.stop()

    @property
    def score_watch(self) -> ScoreWatch | None:
        """Кто дождётся балла. Смотреть после Finished; None — ждать нечего."""
        return self._test.score_watch

    def choose(self, choice: HumanChoice) -> None:
        """Человек нажал кнопку в просьбе о помощи."""
        self._test.choose(choice)

    def _tell(self, event: Event) -> None:
        """Finished придерживаем до закрытия лога: после него человек может сразу начать новый тест."""
        self._printer.tell(event)    # напечатанное попадает в лог
        if isinstance(event, Finished):
            self._finished = event
        else:
            self.happened.emit(event)

    def _find_tabs(self) -> tuple[ChromeTab, list[ChromeTab]]:
        """Выбранные вкладки. Конспект успели закрыть — что делать, спросит подготовка, а без вкладки с тестом нельзя."""
        try:
            self._chrome.connect()
            tabs = {tab.id: tab for tab in self._chrome.tabs()}
        except Exception as error:
            raise RuntimeError("Chrome закрыт или не отвечает. Запустите браузер и попробуйте ещё раз.") from error
        if self._choice.test_id not in tabs:
            raise RuntimeError("Вкладка с тестом закрыта. Откройте её и выберите заново.")
        return tabs[self._choice.test_id], [tabs.get(note) or ChromeTab(note, "Конспект", "") for note in self._choice.note_ids]
