"""Ответ расстановкой по порядку."""
import asyncio
import logging

from ..action_log import listed
from ..page import QuestionReader
from ..page_js import _READ_ORDER_JS
from ..questions import Question, QuestionType
from ..questions.question import Card
from .base import AnswerError, AnswerWriter


class CardList:
    """Карточки на странице в их нынешнем порядке. Многие сайты после каждой перестановки рисуют список
    заново, и прежние метки пропадают — тогда находим этот же вопрос на странице ещё раз."""

    def __init__(self, reader: QuestionReader, question: Question) -> None:
        self._reader = reader
        self._question = question
        self._box_id = question.cards_box_id
        self._cards = question.cards

    async def read(self) -> list[Card] | None:
        """None — списка на странице больше нет."""
        for _ in range(3):
            order = await self._question.frame.evaluate(_READ_ORDER_JS, self._box_id) or []
            by_id = {card.id: card for card in self._cards}
            if len(order) == len(by_id) and set(order) == set(by_id):
                return [by_id[card_id] for card_id in order]
            fresh = (await self._reader.read()).find(self._question.key)
            if fresh:
                self._box_id, self._cards = fresh.cards_box_id, fresh.cards
            else:
                await asyncio.sleep(0.2)
        return None

    async def texts(self) -> list[str] | None:
        cards = await self.read()
        return None if cards is None else [card.text for card in cards]


class OrderWriter(AnswerWriter):
    """Переставляет карточки по одной, пока порядок не станет нужным."""

    types = (QuestionType.ORDER,)

    async def write(self, question: Question, values: list[str]) -> None:
        wanted = self._wanted_order(question, values)
        cards = CardList(self._reader, question)
        logging.info("🔃 Нужный порядок: %s", listed(wanted))
        for _ in range(len(wanted) ** 2):
            current = await cards.read()
            if current is None:
                raise AnswerError("список элементов пропал со страницы.")
            logging.info("🔃 Порядок сейчас: %s", listed([card.text for card in current]))
            if [card.text for card in current] == wanted:
                return
            await self._fix_first_wrong(question, cards, current, wanted)
        if await cards.texts() != wanted:
            raise AnswerError("порядок выставился не полностью.")

    def _wanted_order(self, question: Question, values: list[str]) -> list[str]:
        texts = [card.text for card in question.cards]
        picked = [self._index(texts, value, "элемент") for value in values]
        missing = [text for i, text in enumerate(texts) if i not in picked]
        twice = [text for i, text in enumerate(texts) if picked.count(i) > 1]
        if missing or twice:
            raise AnswerError(f"элементов {len(texts)}, нужны ВСЕ, каждый один раз."
                              + (f" Не хватает: {self._names(missing)}." if missing else "")
                              + (f" Названы дважды: {self._names(twice)}." if twice else ""))
        return [texts[i] for i in picked]

    async def _fix_first_wrong(self, question: Question, cards: CardList, current: list[Card], wanted: list[str]) -> None:
        """Двигает нужную карточку на первое неверное место."""
        before = [card.text for card in current]
        place = next(i for i, (now, need) in enumerate(zip(before, wanted)) if now != need)
        source_place = before.index(wanted[place], place)
        source = current[source_place]

        async def is_moved() -> bool:
            after = await cards.texts()
            return after is not None and after != before

        if source.up:   # стрелки ↑/↓ надёжнее перетаскивания; по одному нажатию — список мог перерисоваться
            await self._mouse.click(question.frame, source.up, f"стрелка вверх у «{source.text}»")
            for _ in range(6):
                if await is_moved():
                    return
                await asyncio.sleep(0.1)
            logging.info("🔃 Стрелка ничего не поменяла — перетаскиваю.")
        if not await self._mouse.drag(question.frame, source.id, current[place].id, source_place > place, is_moved,
                                      f"«{source.text}» на место {place + 1}"):
            raise AnswerError("не получилось переставить элементы (сайт не принимает перетаскивание).")
