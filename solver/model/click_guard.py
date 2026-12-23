"""Какие кнопки модели нажимать нельзя."""
import logging
import re

from ..page_phrases import DONE_RE
from ..run.settings import Settings
from ..session import TestSession
from ..text import _is_nav_text, short

_START_RE = re.compile(r"\s*(пройти тест|начать|приступить|start)", re.I)
# «Сдать тест», «Завершить», «Отправить» — но не «Отправить ответ» одного вопроса
_FINAL_RE = re.compile(
    r"^\s*(?:заверш|законч|сдать|отправить(?!\s+ответ\s*$)|узнать результат|finish|submit(?!\s+answer))", re.I)
_LEAVE_RE = re.compile(r"^\s*(?:заверш|законч|сдать|отправ|узнать результат|проверить|следующ|finish|submit)", re.I)


class ClickGuard:
    """Не даёт модели сдать тест за человека, начать его заново и уйти со страницы, где остались вопросы."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        self._settings = settings
        self._session = session

    def refusal(self, text: str) -> str | None:
        """Почему кнопку с таким текстом нажимать нельзя; None — можно."""
        return self._restart_refusal(text) or self._final_refusal(text) or self._leave_refusal(text)

    def _restart_refusal(self, text: str) -> str | None:
        if self._session.book.answers and _START_RE.match(text):
            return "Тест уже идёт — «Начать»/«Пройти тест» не нажимаю. Новых вопросов нет — сделай wait."
        return None

    def _final_refusal(self, text: str) -> str | None:
        is_test_going = self._session.ready and (self._session.book.answers or self._session.shown)
        is_final = _FINAL_RE.search(text) or (DONE_RE.search(text) and self._is_everything_answered())
        if self._settings.press_final_button or not is_test_going or not is_final:
            return None
        logging.info("✋ «%s» не нажимаю: финальную кнопку нажимает человек.", text)
        return (f"«{text}» НЕ нажата и не будет: её нажимает человек. Если в блоке есть вопросы "
                "без ответа — ответь на них через answer, если нет — вызови finish_test.")

    def _is_everything_answered(self) -> bool:
        """Вопросы кончились или только что отвечены: «Готово» теперь может сдать весь тест."""
        shown = self._session.shown
        return self._session.all_done or (bool(shown) and all(self._session.book.is_answered(question) for question in shown))

    def _leave_refusal(self, text: str) -> str | None:
        book = self._session.book
        left = [question for question in self._session.shown
                if not book.is_answered(question) and question.key not in book.stuck] if self._session.ready else []
        if not left or not (_is_nav_text(text) or _LEAVE_RE.search(text) or DONE_RE.search(text)) or book.may_leave(left[0]):
            return None
        logging.info("✋ «%s» не нажимаю: на странице ещё есть вопросы без ответа.", text)
        return (f"«{text}» НЕ нажата: на странице ещё есть вопросы без ответа. Сначала answer "
                f"на В1 «{short(left[0].text)}», остальные появятся после него. Кнопку нажмёт скрипт.")
