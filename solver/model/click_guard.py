"""Какие кнопки модели нажимать нельзя."""
import logging
import re

from ..page_phrases import DONE_RE
from ..run.settings import Settings
from ..session import TestSession
from ..text import _is_nav_text, short

_START_RE = re.compile(r"\s*(пройти тест|начать|приступить|start)", re.I)
# «Сдать тест», «Завершить», «Узнать, кто я» — но не «Отправить ответ» одного вопроса
_FINAL_RE = re.compile(
    r"^\s*(?:заверш|законч|сдать|отправить(?!\s+ответ\s*$)|узнать[,\s]+(?!ответ|правильн|больше|подробн)|finish|submit(?!\s+answer))", re.I)
_LEAVE_RE = re.compile(r"^\s*(?:заверш|законч|сдать|отправ|узнать|проверить|следующ|finish|submit)", re.I)


class ClickGuard:
    """Не даёт модели сдать тест за человека, начать его заново и уйти со страницы, где остались вопросы."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        self._settings = settings
        self._session = session

    def refusal(self, text: str) -> str | None:
        """Почему кнопку с таким текстом нажимать нельзя; None — можно."""
        return self._stale_refusal(text) or self._restart_refusal(text) or self._final_refusal(text) or self._leave_refusal(text)

    def _stale_refusal(self, text: str) -> str | None:
        """После ответа программа сама ушла на новую страницу, а модель хочет ещё раз нажать «Ответить», которую видела
        на прошлой: на новой под тем же номером такая же кнопка, и вопрос ушёл бы без ответа."""
        if not self._session.ready or not self._session.tab.has_moved_on or not (_is_nav_text(text) or _LEAVE_RE.search(text)):
            return None
        logging.info("✋ «%s» не нажимаю: страница уже сменилась.", text)
        return f"«{text}» НЕ нажата: страница уже сменилась, скрипт сам перешёл дальше. Посмотри на новый вопрос."

    def _restart_refusal(self, text: str) -> str | None:
        if self._session.book.answers and _START_RE.match(text):
            return "Тест уже идёт — «Начать»/«Пройти тест» не нажимаю. Новых вопросов нет — сделай wait."
        return None

    def _final_refusal(self, text: str) -> str | None:
        is_test_going = self._session.ready and (self._session.book.answers or self._session.shown)
        is_final = _FINAL_RE.search(text) or ((DONE_RE.search(text) or text in self._session.final_texts) and self._is_everything_answered())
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
        left = [question for question in self._session.left_on_page if question.key not in book.stuck] if self._session.ready else []
        if not left or not (_is_nav_text(text) or _LEAVE_RE.search(text) or DONE_RE.search(text)) or book.may_leave(left[0]):
            return None
        logging.info("✋ «%s» не нажимаю: на странице ещё есть вопросы без ответа.", text)
        return (f"«{text}» НЕ нажата: на странице ещё есть вопросы без ответа. Сначала answer "
                f"на «{short(left[0].text)}», остальные появятся после него. Кнопку нажмёт скрипт.")
