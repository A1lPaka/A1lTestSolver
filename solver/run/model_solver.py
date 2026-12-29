"""Решатель «модель»: думает Ollama, шаги крутит browser-use."""
import asyncio
from typing import Any

from ..events import Listener, Note, Stage, StageStarted
from ..model import QuizModel, check_model
from ..page import ResultPlace
from ..session import AnswerRecord, TestSession
from ..sources import ChromeTab
from .preparation import TestPreparation
from .quiz_agent import QuizAgent
from .settings import Settings
from .task_text import TaskText
from .test_solver import TestSolver


class ModelSolver(TestSolver):
    """Локальная модель. Чем бы тест ни кончился, модель выгружается."""

    def __init__(self, settings: Settings, tell: Listener) -> None:
        self._settings = settings
        self._tell = tell
        self._session: TestSession | None = None
        self._model: QuizModel | None = None
        self._agent: QuizAgent | None = None

    async def check(self) -> None:
        await asyncio.to_thread(check_model, self._settings.model)

    async def connect(self, ws_url: str, test_tab: ChromeTab, preparation: TestPreparation) -> None:
        """Память об ответах и лимит поисков у новой сессии пустые."""
        task = TaskText(self._settings, preparation.subject).build(test_tab.title, preparation.notes, preparation.persona_notes)
        self._session = TestSession(self._settings, preparation.subject, preparation.library, self._tell)
        self._model = QuizModel(self._settings, self._session)
        self._agent = QuizAgent(self._settings, self._session, self._model)
        await self._agent.connect(ws_url, test_tab.id, task)

    async def run(self) -> None:
        await self._agent.run()

    def stop(self) -> None:
        if self._agent is not None:
            self._agent.stop()   # если browser-use проглотит отмену, следующий шаг он всё равно не начнёт

    @property
    def answers(self) -> list[AnswerRecord]:
        return self._session.book.log

    @property
    def steps(self) -> Any:
        return self._agent.steps

    async def read_score(self) -> str:
        return await self._session.result.final_score()

    @property
    def result_place(self) -> ResultPlace:
        return self._session.result.place

    async def release(self) -> None:
        """Освобождает память видеокарты и отключается от Chrome."""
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
