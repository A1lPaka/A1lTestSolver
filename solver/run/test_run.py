"""Один запуск: от подготовки до выгрузки модели."""
import asyncio
import time
from typing import Any

from ..model import QuizModel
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


class TestRun:
    """Проводит один тест. Вызывать по порядку: prepare, start, solve, unload_model, close."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, settings: Settings, chrome: Chrome, log: RunLog, history: RunHistory, test_tab: ChromeTab) -> None:
        self._settings = settings
        self._chrome = chrome
        self._log = log
        self._history = history
        self._test_tab = test_tab
        self._preparation = TestPreparation(settings, chrome)
        self._session: TestSession | None = None
        self._model: QuizModel | None = None
        self._agent: QuizAgent | None = None
        self._started_at = 0.0

    async def prepare(self, note_tabs: list[ChromeTab]) -> None:
        """Читает конспекты и узнаёт, о чём тест."""
        await self._preparation.prepare(self._test_tab, note_tabs)
        self._chrome.show(self._test_tab)

    async def start(self) -> None:
        """Создаёт агента. Не удалось подключиться к вкладке — будет ошибка.
        Память об ответах и лимит поисков у новой сессии пустые, а тема и конспекты уже готовы."""
        self._started_at = time.perf_counter()
        subject = self._preparation.subject
        task = TaskText(self._settings, subject).build(self._test_tab.title, self._preparation.notes)
        self._session = TestSession(self._settings, subject, self._preparation.library)
        self._model = QuizModel(self._settings, self._session)
        self._agent = QuizAgent(self._settings, self._session, self._model)
        await self._agent.connect(self._chrome.ws_url, self._test_tab.id, task)
        self._log.attach()

    async def solve(self) -> Report:
        """Решает тест. Отчёт есть всегда, даже если работу прервали или случилась ошибка."""
        steps = None
        try:
            steps = await self._agent.run()
        except (KeyboardInterrupt, asyncio.CancelledError):
            print("\nОстановлено пользователем.")
        except Exception as error:
            print(f"\nАгент завершился с ошибкой: {error}")
        return await self._finish(steps or self._agent.steps)

    async def _finish(self, steps: Any) -> Report:
        seconds = time.perf_counter() - self._started_at
        print(f"\nИщу результат на странице (до {_SCORE_TIMEOUT} секунд), потом покажу отчёт. Не закрывайте окно.")
        report = Report(self._test_tab, self._session.book.log, steps, await self._read_score(), seconds)
        self._history.add(RunRecord(
            date=time.strftime("%d.%m.%Y", report.finished_at), time=time.strftime("%H:%M", report.finished_at),
            title=self._test_tab.title, url=self._test_tab.url, score=report.score, answers=str(len(report.answers)),
            seconds=f"{seconds:.0f}", log_name=self._log.path.name))
        return report

    async def _read_score(self) -> str:
        try:
            return await asyncio.wait_for(self._session.result.final_score(), _SCORE_TIMEOUT)
        except Exception:
            return ""

    def unload_model(self) -> None:
        self._model.unload()

    async def close(self) -> None:
        await self._agent.close()
