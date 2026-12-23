"""Ответ перетаскиванием карточек на места."""
from ..page_js import _DRAG_FIND_JS, _IN_ZONE_JS, _ZONE_SEL
from ..questions import OptionMatcher, Question, QuestionType, is_pair, split_pair
from ..questions.question import Card, Place
from ..text import _norm
from .base import AnswerError, AnswerWriter


class CardDragWriter(AnswerWriter):
    """Перетаскивает карточки по одной: «карточка → место»."""

    types = (QuestionType.MATCH_DRAG,)

    async def write(self, question: Question, values: list[str]) -> None:
        for value in values:
            if not is_pair(value):
                raise AnswerError("передай пары в виде 'элемент → место'.")
            await self._place(question, *self._pair(question, *split_pair(value)))

    def _pair(self, question: Question, left: str, right: str) -> tuple[int, int]:
        """(номер карточки, номер места)."""
        try:
            return self._find(question.cards, left, "элемент"), self._find(question.places, right, "место")
        except AnswerError as error:   # модель написала пару наоборот: «место → элемент»
            try:
                return self._find(question.cards, right, "элемент"), self._find(question.places, left, "место")
            except AnswerError:
                raise error from None

    def _find(self, group: list[Card] | list[Place], text: str, what: str) -> int:
        """По букве на карточке («E») или по тексту."""
        for i, item in enumerate(group):
            if item.code and _norm(text).strip(" .)") == _norm(item.code):
                return i
        return self._found(OptionMatcher([item.text for item in group], what).find(text))

    async def _place(self, question: Question, card_index: int, place_index: int) -> None:
        card, place = question.cards[card_index], question.places[place_index]
        written = card.code or card.text   # что написано на самой карточке
        # после каждого перетаскивания сайт может перерисовать карточки, поэтому ищем их заново
        search = [question.places_box_id, written, place_index, len(question.places),
                  f"dr{self._reader.reading_number}_{card_index}_", _ZONE_SEL]

        async def is_placed() -> bool:
            found = await question.frame.evaluate(_DRAG_FIND_JS, search)
            return found[2] if found else await question.frame.evaluate(_IN_ZONE_JS, [card.id, place.id, written])

        found = await question.frame.evaluate(_DRAG_FIND_JS, search)
        if found and found[2]:
            return   # уже на месте
        source_id, target_id = found[:2] if found else (card.id, place.id)
        if not await self._mouse.drag(question.frame, source_id, target_id, False, is_placed):
            raise AnswerError(f"не удалось перетащить «{card.text}» в «{place.text}».")
