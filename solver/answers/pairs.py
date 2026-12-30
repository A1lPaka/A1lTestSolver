"""Ответ соединением пар: клик слева, потом клик справа."""
import asyncio
import logging
from typing import Any

from ..page_js import _PAIRS_JS
from ..questions import Question, QuestionType, is_pair, split_pair
from .base import AnswerError, AnswerWriter


class PairClickWriter(AnswerWriter):
    """«Соедините пары»: клик по элементу слева, потом по его паре справа."""

    types = (QuestionType.PAIRS,)

    async def write(self, question: Question, values: list[str]) -> None:
        plan = self._plan(question, values)
        self._reader.remember_pairs(question.pairs.left, question.pairs.right)
        await self._run(question, "mark")   # после первого клика тексты «обрастут» номерами — запоминаем исходные
        for number, (left, right) in enumerate(sorted(plan.items())):
            await self._join(question, number, left, right)
        await self._run(question, "done")

    def _plan(self, question: Question, values: list[str]) -> dict[int, int]:
        """Номер слева → номер справа."""
        left, right = question.pairs.left, question.pairs.right
        plan = dict(self._pair(left, right, value) for value in values)
        missing = [text for i, text in enumerate(left) if i not in plan]
        if missing and len(left) <= len(right):
            raise AnswerError(f"нет пары для: {self._names(missing)} — передай пары для ВСЕХ элементов слева.")
        if len(set(plan.values())) < len(plan) and len(left) <= len(right):
            twice = [text for i, text in enumerate(right) if list(plan.values()).count(i) > 1]
            raise AnswerError(f"справа указаны дважды: {self._names(twice)} — у каждого элемента слева своя пара.")
        return plan

    def _pair(self, left: list[str], right: list[str], value: str) -> tuple[int, int]:
        if not is_pair(value):
            raise AnswerError(f"«{value}» — это не пара. Передай каждую отдельно: '{left[0]} → …'. "
                              f"Справа есть: {self._names(right)}.")
        first, second = (part.strip() for part in split_pair(value))
        try:
            left_index = self._index(left, first, "элемент")
        except AnswerError as error:   # модель могла написать наоборот: «Лапласа → ∇²φ = 0»
            try:
                left_index, second = self._index(left, second, "элемент"), first
            except AnswerError:
                raise error from None
        return left_index, self._index(right, second, "элемент")

    async def _join(self, question: Question, number: int, left: int, right: int) -> None:
        left_text, right_text = question.pairs.left[left], question.pairs.right[right]
        logging.info("🔗 Соединяю «%s» → «%s»", left_text, right_text)
        before = await self._run(question, "state")
        for side, index, text in (("l", left, left_text), ("r", right, right_text)):
            found = await self._run(question, "find", side, index, f"pair{self._reader.reading_number}_{number}{side}")
            if not found:
                # на части сайтов верно соединённые пары исчезают — но этот элемент ещё не трогали
                raise AnswerError(f"элемент «{text}» " + ("пропал со страницы." if number else "не найден на странице."))
            await self._click(question, found, what=f"«{text}» {'слева' if side == 'l' else 'справа'}")
            await asyncio.sleep(0.12)
        if await self._run(question, "state") == before:
            raise AnswerError(f"страница не отреагировала на пару «{left_text} → {right_text}».")

    @staticmethod
    async def _run(question: Question, mode: str, side: str = "", index: int = 0, new_id: str = "") -> Any:
        """mode: mark — запомнить тексты, find — пометить элемент, state — вид столбцов, done — убрать пометки."""
        pairs = question.pairs
        return await question.frame.evaluate(
            _PAIRS_JS, [pairs.box_id, pairs.tag, pairs.left, pairs.right, mode, side, index, new_id])
