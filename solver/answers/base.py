"""Общая основа: как поставить ответ на странице."""
from abc import ABC, abstractmethod

from ..page import QuestionReader, TestPage
from ..questions import OptionMatcher, Question, QuestionType
from .mouse import Mouse


class AnswerError(Exception):
    """Ответ не поставлен. Текст ошибки читает модель, поэтому он объясняет, что исправить."""


class AnswerWriter(ABC):
    """Ставит ответ на вопросы своего вида. Новый вид — новый наследник и строка в answers/__init__.py."""

    types: tuple[QuestionType, ...] = ()   # на какие виды вопросов умеет отвечать

    def __init__(self, tab: TestPage, reader: QuestionReader, mouse: Mouse) -> None:
        self._tab = tab
        self._reader = reader
        self._mouse = mouse

    @abstractmethod
    async def write(self, question: Question, values: list[str]) -> None:
        """Ставит ответ и проверяет, что страница его приняла. Не вышло — AnswerError."""

    async def _click(self, question: Question, element_id: str, name: str = "", what: str = "") -> None:
        """name — что именно нажимали: добавляется к тексту ошибки. what — то же, но только для лога."""
        error = await self._mouse.click(question.frame, element_id, what or (f"вариант «{name}»" if name else ""))
        if error:
            raise AnswerError(f"«{name}»: {error}" if name else error)

    @staticmethod
    def _names(texts: list[str]) -> str:
        """Чего именно не хватает: по названию модель исправляет ответ, а по одному числу — нет."""
        return " | ".join(f"«{text}»" for text in texts)

    @staticmethod
    def _index(texts: list[str], wanted: str, what: str = "вариант") -> int:
        """Номер текста, который имела в виду модель."""
        return AnswerWriter._found(OptionMatcher(texts, what).find(wanted))

    @staticmethod
    def _found(result: tuple[int | None, str | None]) -> int:
        """Ответ OptionMatcher: номер найденного текста или AnswerError с его объяснением."""
        index, error = result
        if error:
            raise AnswerError(error)
        return index
