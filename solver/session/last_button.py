"""Кнопка «Сохранить и продолжить», которая в конце теста его сдаёт."""
import re

from ..page import PageSnapshot
from .answer_book import AnswerBook
from .linked_question import own_number
from .question_menu import item_name

ANSWER_BUTTON_RE = re.compile(
    r"^\s*(?:ответить|проверить|(?:отправить|подтвердить|принять|сохранить) ответ|submit answer|check)\s*$", re.I)


class LastButton:
    """По меню номеров видит, что отвечено всё. Тогда «Далее» вести уже некуда: она может сдать тест, а сдаёт его человек."""

    def __init__(self, book: AnswerBook) -> None:
        self._book = book

    def hold(self, snapshot: PageSnapshot, is_just_answered: bool = False) -> None:
        """Переносит такие кнопки в финальные. is_just_answered — ответ ещё не сохранён: если вопрос не последний по счёту,
        кнопка сохранит его и откроет соседний, поэтому один раз нажать можно."""
        if not self._is_all_answered(snapshot) or (is_just_answered and not snapshot.menu[-1].is_current):
            return
        held = [button for button in snapshot.active_next_buttons if not ANSWER_BUTTON_RE.search(button.text)]
        snapshot.next_buttons = [button for button in snapshot.next_buttons if button not in held]
        snapshot.final_buttons += held

    def _is_all_answered(self, snapshot: PageSnapshot) -> bool:
        """Номера бывают и у разделов по нескольку вопросов. Меню вопросов — то, где открытый номер совпал с номером вопроса."""
        current = {item_name(item) for item in snapshot.menu if item.is_current}
        if not current & {own_number(question) for question in snapshot.questions}:
            return False
        return not self._book.unanswered(snapshot) and {item_name(item) for item in snapshot.menu} <= self._book.answered_numbers
