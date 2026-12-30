"""Меню вопросов: номера, вкладки или карточки, по которым вопросы открывают по одному."""
import logging
import re

from ..answers import Mouse
from ..page import PageButton, PageSnapshot, QuestionWaiter
from ..text import _norm
from .answer_book import AnswerBook
from .linked_question import LinkedQuestions, own_number

# «Вопрос 1 Ответ сохранён» → «1», «Задание Б» → «б»: подпись после ответа меняется, а номер остаётся
_NAME_RE = re.compile(r"^(?:вопрос|задание|задача|карточка|часть|раздел|блок|question|task|part)?\s*№?\s*(\d{1,3}|[a-zа-я])(?!\w)", re.I)
_OPEN_WAIT = 4.0   # сек: сколько ждать вопрос после нажатия


def item_name(item: PageButton) -> str:
    """Имя пункта меню, которое не меняется после ответа."""
    text = _norm(item.text)
    found = _NAME_RE.match(text)
    return found[1] if found else text


class QuestionMenu:
    """Открывает вопросы, до которых не ведёт кнопка «Далее». Вопрос, которому нужен другой вопрос, откладывает."""

    def __init__(self, waiter: QuestionWaiter, mouse: Mouse, book: AnswerBook) -> None:
        self._waiter = waiter
        self._mouse = mouse
        self._book = book
        self._linked = LinkedQuestions(book)
        self._opened: set[str] = set()
        self._postponed: list[str] = []

    async def open_unanswered(self, snapshot: PageSnapshot) -> PageSnapshot:
        """На экране всё отвечено — открывает следующие, пока не найдёт вопрос без ответа."""
        while not self._book.unanswered(snapshot) or self._postpone(snapshot):
            opened = await self._open_next(snapshot)
            if opened is None:
                break
            snapshot = opened
        return snapshot

    def _postpone(self, snapshot: PageSnapshot) -> bool:
        """«Период полураспада указан в вопросе 4»: сначала открываем остальные. Дважды один вопрос не откладываем."""
        question = self._book.unanswered(snapshot)[0]
        number = own_number(question)
        if not number or number in self._postponed or not self._linked.is_waiting(question, snapshot.questions):
            return False
        if not any(item_name(item) not in {number, *self._done()} for item in snapshot.menu):
            return False
        logging.info("↪️ Вопросу %s нужны данные из другого вопроса — вернусь к нему позже.", number)
        self._postponed.append(number)
        return True

    def _done(self) -> set[str]:
        return self._opened | self._book.answered_numbers

    async def _open_next(self, snapshot: PageSnapshot) -> PageSnapshot | None:
        items = [item for item in snapshot.menu if not item.is_disabled]
        self._opened |= {item_name(item) for item in items if item.is_current}
        later = set(self._postponed) - self._book.answered_numbers
        fresh = [item for item in items if item_name(item) not in self._done() | later]
        returned = [item for item in items if item_name(item) in later - self._opened]
        if not fresh and not returned:
            return None
        item = (fresh or returned)[0]
        self._opened.add(item_name(item))
        error = await self._mouse.click(item.frame, item.id, f"меню вопросов: «{item.text}»")
        if error:
            return snapshot   # этот пункт уже помечен: в следующий раз возьмём другой
        self._waiter.button_pressed()
        return await self._waiter.wait(timeout=_OPEN_WAIT, force=True)
