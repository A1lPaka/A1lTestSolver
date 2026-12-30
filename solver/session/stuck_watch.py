"""Топтание на месте: модель шаг за шагом делает одно и то же, а тест не двигается."""
import logging
import re

from ..action_log import why
from ..page import PageSnapshot, QuestionWaiter, TestPage
from ..questions import Question
from .answer_book import AnswerBook
from .human_help import HumanHelp

_MAX_SAME_STEPS = 6   # на один вопрос хватает двух-трёх шагов: поиск, ответ и одна поправка
_REASON = "Программа не может пройти дальше."
_TEXT_JS = "() => (document.body ? document.body.innerText : '').slice(0, 20000)"


class StuckWatch:
    """Считает шаги, за которые на странице ничего не изменилось. Предел — зовёт человека, а не повторяет до бесконечности."""

    def __init__(self, tab: TestPage, waiter: QuestionWaiter, human: HumanHelp, book: AnswerBook) -> None:
        self._tab = tab
        self._waiter = waiter
        self._human = human
        self._book = book
        self._last_look: tuple = ()
        self._same_steps = 0

    async def check(self, snapshot: PageSnapshot) -> None:
        """Вызывать один раз перед каждым шагом. Если надо, ждёт, пока человек сдвинет тест с места."""
        look = await self._look(snapshot)
        self._same_steps = self._same_steps + 1 if look == self._last_look else 0
        self._last_look = look
        if self._same_steps < _MAX_SAME_STEPS or snapshot.final_buttons and not self._book.unanswered(snapshot):
            return
        logging.info("🔁 %d шагов подряд ничего не меняется.", self._same_steps)
        self._same_steps = 0
        left = self._book.unanswered(snapshot)
        if left:
            await self._ask_about(left[0])
        else:
            await self._human.show_question(f"{_REASON} Ответьте на вопрос сами или перейдите к следующему.", self._is_moved)
        self._waiter.answer_given()

    async def _ask_about(self, question: Question) -> None:
        await self._human.answer(question, _REASON)
        self._book.add_answer(question, ["ответил человек"], False)

    async def _is_moved(self, now: PageSnapshot) -> bool:
        return await self._look(now) != self._last_look

    async def _look(self, snapshot: PageSnapshot) -> tuple:
        """Вид страницы без цифр: часы и таймеры идут сами по себе."""
        texts = []
        for frame in self._tab.frames():
            try:
                texts.append(re.sub(r"\d+", "", await frame.evaluate(_TEXT_JS)))
            except Exception as error:
                logging.debug("Текст фрейма не прочитан: %s", why(error))
        return len(self._book.log), frozenset(question.key for question in self._book.unanswered(snapshot)), *texts
