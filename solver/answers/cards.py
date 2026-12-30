"""Ответ перетаскиванием карточек на места."""
import asyncio
import logging
import re
import time

from ..page_js import _DESCRIBE_JS, _DRAG_FIND_JS, _EMPTY_POOL_JS, _IN_ZONE_JS, _ZONE_SEL
from ..questions import OptionMatcher, Question, QuestionType, is_pair, split_pair
from ..questions.question import Card, Place
from ..text import _norm
from .base import AnswerError, AnswerWriter
from .mouse import DragWay

_DROP_WAIT = 1.5   # сек: сайт может сохранять ответ на сервере и перерисовать карточки не сразу
# модель честно называет и карточку, которой нет места: «She regretted… → (no match)»
_NO_PLACE_RE = re.compile(r"^\W*(?:(?:нет|без)(?: (?:пары|места|соответствия))?|лишн\w*(?: карточк\w*)?|не использ\w*|никуда"
                          r"|no(?: match| pair| place)?|none|extra(?: card)?|unused|not used)?\W*$", re.I)


class _CardsLost(Exception):
    """После броска карточки на странице уже не распознать."""


class CardDragWriter(AnswerWriter):
    """Перетаскивает карточки по одной: «карточка → место»."""

    types = (QuestionType.MATCH_DRAG,)
    _best_way = DragWay.PLAYWRIGHT   # что сработало на этом сайте в прошлый раз
    _can_put_away = True             # карточку можно убрать с места обратно

    async def write(self, question: Question, values: list[str]) -> None:
        pairs = [self._pair(question, *split_pair(value)) for value in self._as_pairs(question, values)]
        self._reader.is_quiet = True   # каждый бросок и так записан, страница целиком после него не нужна
        try:
            await self._arrange(question, {question.cards[card].text: place for card, place in pairs})
        except _CardsLost:
            logging.info("🤏 После броска карточки на странице не узнать — ищу каждую по надписи.")
            for card, place in pairs:
                await self._place(question, card, place)
        finally:
            self._reader.is_quiet = False

    @staticmethod
    def _as_pairs(question: Question, values: list[str]) -> list[str]:
        """Пары без лишних карточек. Слова для пропусков, названные просто по порядку, раскладывает по порядку."""
        values = [value for value in values if not (is_pair(value) and _NO_PLACE_RE.match(split_pair(value)[1]))]
        if values and all(map(is_pair, values)):
            return values
        places = [place.text for place in question.places]
        if question.has_gaps and len(values) == len(places) and not any(map(is_pair, values)):
            return [f"{value} → {place}" for value, place in zip(values, places)]
        example = f"{question.cards[0].text} → {places[0]}"
        raise AnswerError(f"мест {len(places)}, в ответе значений {len(values)}. Для каждого места передай пару "
                          f"'элемент → место', например '{example}'. Лишние карточки не называй.")

    # --- раскладываем, каждый раз глядя, где что лежит ---
    async def _arrange(self, question: Question, wanted: dict[str, int]) -> None:
        """wanted — карточка → номер места. Уже лежащие верно не трогает, лишние с мест убирает."""
        self._can_put_away = True
        was_placed: set[str] = set()
        for _ in range(3 * len(question.cards) + 3):
            now = await self._look(question, wanted)
            filled = {card.place for card in now.cards if wanted.get(card.text) == card.place}
            # в ответе две карточки на одно место, а помещается одна: вытесненную не возвращаем, иначе это бесконечно
            wrong = [card for card in now.cards if card.place != wanted.get(card.text, -1)
                     and not (card.text in was_placed and wanted[card.text] in filled)]
            if not wrong:
                return
            taken = {card.place for card in now.cards}
            # сначала те, чьё место свободно: тогда никого не надо двигать
            card = next((card for card in wrong if card.text in wanted and wanted[card.text] not in taken),
                        next((card for card in wrong if card.text in wanted), wrong[0]))
            if card.text not in wanted:
                if not await self._put_away(question, card, wanted):
                    raise AnswerError(f"не удалось убрать лишнюю карточку «{card.text}».")
                continue
            place = wanted[card.text]
            strangers = [other for other in now.cards if other.place == place and wanted.get(other.text) != place]
            # на занятое место многие сайты не пускают, поэтому сначала освобождаем его
            if strangers and self._can_put_away:
                self._can_put_away = await self._put_away(question, strangers[0], wanted)
                if self._can_put_away:
                    continue
            if await self._move(question, card, wanted, place):
                was_placed.add(card.text)
                continue
            await self._describe(question, wanted, card, place)
            raise AnswerError(f"не удалось перетащить «{card.text}» в «{question.places[place].text}».")
        raise AnswerError("карточки встали не полностью.")

    async def _look(self, question: Question, wanted: dict[str, int]) -> Question:
        """Вопрос, каким он стал: метки прежних карточек могли пропасть вместе с ними."""
        for _ in range(4):
            fresh = (await self._reader.read()).find(question.key)
            if fresh and len(fresh.places) == len(question.places) and wanted.keys() <= {card.text for card in fresh.cards}:
                return fresh
            await asyncio.sleep(0.15)
        raise _CardsLost

    async def _move(self, question: Question, card: Card, wanted: dict[str, int], place: int) -> bool:
        """Пробует все способы, начиная с того, что уже сработал. True — карточка на месте place (-1 — убрана с мест)."""
        for way in sorted(DragWay, key=lambda way: way is not self._best_way):
            fresh = await self._look(question, wanted)
            source = self._card(fresh, card.text)
            if source.place == place:
                logging.info("🤏 «%s» уже %s.", card.text, self._where(question, place))
                return True
            target = fresh.places[place].id if place >= 0 else await self._pool(fresh)
            if not target:
                logging.info("🤏 «%s»: не нашёл, куда убрать.", card.text)
                return False   # убрать некуда
            if not await self._mouse.drag_by(way, question.frame, source.id, target,
                                             what=f"«{card.text}» → " + (f"«{question.places[place].text}»" if place >= 0 else "к неразложенным")):
                continue
            now = await self._wait_move(question, card.text, wanted, source.place)
            logging.info("🤏 После броска «%s» лежит %s.", card.text, self._where(question, now))
            if now == place:
                self._best_way = way
                return True
        return False

    @staticmethod
    def _where(question: Question, place: int) -> str:
        return f"на месте «{question.places[place].text}»" if place >= 0 else "среди неразложенных"

    async def _wait_move(self, question: Question, text: str, wanted: dict[str, int], before: int) -> int:
        """Где карточка оказалась после броска."""
        deadline = time.perf_counter() + _DROP_WAIT
        while True:
            await asyncio.sleep(0.1)
            place = self._card(await self._look(question, wanted), text).place
            if place != before or time.perf_counter() > deadline:
                return place

    async def _put_away(self, question: Question, card: Card, wanted: dict[str, int]) -> bool:
        """Убирает карточку с места к неразложенным. Некуда — на свободное место."""
        if await self._move(question, card, wanted, -1):
            return True
        fresh = await self._look(question, wanted)
        taken = {other.place for other in fresh.cards}
        free = next((number for number in range(len(fresh.places)) if number not in taken), None)
        return free is not None and await self._move(question, card, wanted, free)

    async def _pool(self, now: Question) -> str:
        """Где лежат неразложенные карточки. Все на местах — ищем пустую рамку. Метки живут до следующего чтения страницы."""
        return now.pool_id or await now.frame.evaluate(
            _EMPTY_POOL_JS, [[place.id for place in now.places], f"pool{self._reader.reading_number}"]) or ""

    @staticmethod
    def _card(question: Question, text: str) -> Card:
        found = next((card for card in question.cards if card.text == text), None)
        if found is None:
            raise _CardsLost
        return found

    async def _describe(self, question: Question, wanted: dict[str, int], card: Card, place: int) -> None:
        """По разметке карточки и места видно, чем сайт перетаскивает: без этого сбой по логу не разобрать."""
        fresh = await self._look(question, wanted)
        ids = [self._card(fresh, card.text).id, fresh.places[place].id]
        logging.info("Карточка: %s. Место: %s.", *await question.frame.evaluate(_DESCRIBE_JS, ids))

    # --- запасной путь: по одной карточке, ищем её по надписи ---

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
        if not await self._mouse.drag(question.frame, source_id, target_id, False, is_placed,
                                      f"«{card.text}» → «{place.text}»"):
            raise AnswerError(f"не удалось перетащить «{card.text}» в «{place.text}».")
