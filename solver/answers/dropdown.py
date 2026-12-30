"""Ответ выпадающими списками: обычными и самодельными."""
import asyncio
import logging
import re
from typing import Any

from ..action_log import listed, why
from ..page_js import _ANY_VISIBLE_JS, _POPUP_JS
from ..questions import Question, QuestionType, Row, is_pair, split_pair
from .base import AnswerError, AnswerWriter
from .mouse import element


class DropdownWriter(AnswerWriter):
    """Выбирает пункт в каждом списке. У самодельного списка пункты появляются, только когда его откроешь."""

    types = (QuestionType.SELECT, QuestionType.MATCH)

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self._seen_items: dict[str, list[str]] = {}   # ключ вопроса → пункты самодельного списка
        self._with_search: set[str] = set()           # списки с поиском: видна только часть пунктов

    async def write(self, question: Question, values: list[str]) -> None:
        plan = self._plan(question, values)
        self._check_all_rows(question, plan)
        for row, value in plan:
            value = self._code(question.legend, value) if question.legend else value
            try:
                if row.select_id:
                    await self._choose_native(question, row, value)
                else:
                    await self._choose_custom(question, row, value)
            except AnswerError as error:
                raise AnswerError(f"«{row.label}»: {error}" if row.label else str(error)) from None

    async def look_inside(self, question: Question) -> None:
        """Открывает самодельный список, записывает его пункты в вопрос (для подсказки модели) и закрывает."""
        if question.key not in self._seen_items:
            self._seen_items[question.key] = await self._read_items(question, question.rows[0])
        question.opened_items = self._seen_items[question.key]
        question.opened_items_are_partial = question.key in self._with_search

    async def _read_items(self, question: Question, row: Row) -> list[str]:
        logging.info("📋 Открываю список, чтобы узнать его пункты.")
        try:
            items = await self._open(question.frame, row)
            if items and await self._search_field(question.frame):
                self._with_search.add(question.key)
            await self._close(question.frame, row, items, pause=0.2)
        except Exception as error:
            logging.info("📋 Пункты прочитать не вышло: %s", why(error))
            return []
        return [item["text"] for item in items][:20]

    # --- какой строке какой пункт ---
    def _plan(self, question: Question, values: list[str]) -> list[tuple[Row, str]]:
        rows = question.rows
        if len(rows) == 1:
            return [(rows[0], values[0])]
        if all(is_pair(value) for value in values):
            pairs = [split_pair(value) for value in values]
            return [(rows[self._index(question.row_labels, left, "строка")], right) for left, right in pairs]
        if len(values) == len(rows):
            return list(zip(rows, values))
        raise AnswerError(f"строк {len(rows)}, а значений {len(values)} — передай пару 'строка → вариант' для каждой строки: "
                          f"{self._names(question.row_labels)}.")

    @staticmethod
    def _check_all_rows(question: Question, plan: list[tuple[Row, str]]) -> None:
        """Нужны все строки — иначе сайт ответит «Ответьте, пожалуйста, на вопрос»."""
        missing = [row.label for row in question.rows if not row.chosen and all(row is not planned for planned, _ in plan)]
        if missing and len(question.rows) > 1:
            raise AnswerError("нет ответа для строк: " + self._names(missing)
                              + " — передай пары для ВСЕХ строк.")

    def _code(self, legend: dict[str, str], value: str) -> str:
        """Модель написала расшифровку вместо номера («→ Обезличенная информация…») — переводим в номер."""
        value = value.strip()
        if value in legend:
            return value
        start = re.sub(r"^\s*([0-9]{1,2}|[А-ЯЁA-Z])\s*[).:—–-]\s*.*$", r"\1", value)
        if start in legend:
            return start
        try:
            return list(legend)[self._index(list(legend.values()), value)]
        except AnswerError:
            return value

    # --- выбор пункта ---
    async def _choose_native(self, question: Question, row: Row, value: str) -> None:
        item = row.choices[self._index([item.text for item in row.choices], value)]
        logging.info("📋 Список%s: выбираю «%s» из пунктов: %s", self._named(row), item.text,
                     listed([item.text for item in row.choices]))
        select = element(question.frame, row.select_id)
        await select.select_option(index=item.index, force=True, timeout=3000)
        if await select.evaluate("e => e.selectedIndex") != item.index:
            raise AnswerError(f"пункт «{item.text}» не выбрался.")
        logging.info("📋 Проверил: выбран «%s».", item.text)

    @staticmethod
    def _named(row: Row) -> str:
        return f" «{row.label[:60]}»" if row.label else ""

    async def _choose_custom(self, question: Question, row: Row, value: str) -> None:
        items = await self._open(question.frame, row)
        if not items:
            raise AnswerError("список не открылся.")
        try:
            chosen = self._item(items, value)
        except AnswerError:
            logging.info("📋 Пункта «%s» среди видимых нет — ищу через строку поиска в списке.", value)
            chosen = await self._find_by_typing(question.frame, value)
            if chosen is None:
                await self._close(question.frame, row, items, pause=0.15)
                raise
        await self._click(question, chosen["id"], what=f"пункт списка «{chosen['text']}»")
        await asyncio.sleep(0.3)
        await self._mark_chosen(question.frame, row)

    def _item(self, items: list[dict], value: str) -> dict:
        return items[self._index([item["text"] for item in items], value, "пункт")]

    async def _find_by_typing(self, frame: Any, value: str) -> dict | None:
        """Список с поиском показывает только часть пунктов — вписываем ответ в его строку поиска."""
        field = await self._search_field(frame)
        if not field:
            logging.info("📋 Строки поиска в списке нет.")
            return None
        await element(frame, field[0]["id"]).fill(value, timeout=2000)
        await asyncio.sleep(0.6)
        found = await frame.evaluate(_POPUP_JS, ["list", f"s{self._reader.reading_number}_"])
        logging.info("📋 Вписал «%s» в поиск, нашлось: %s", value, listed([item["text"] for item in found or []]))
        try:
            return self._item(found, value) if found else None
        except AnswerError:
            return None

    @staticmethod
    async def _mark_chosen(frame: Any, row: Row) -> None:
        """Пометка «выбрано» для QuestionReader: у самодельного списка после выбора просто меняется текст."""
        try:
            await element(frame, row.id).evaluate("e => e.setAttribute('data-qa-dd', '1')", timeout=500)
        except Exception as error:
            logging.info("📋 Не пометил список как выбранный: %s", why(error))

    # --- открыть и закрыть самодельный список ---
    async def _open(self, frame: Any, row: Row) -> list[dict]:
        """Пункты открытого списка: {id, text}."""
        for attempt in range(1, 3):   # если список был открыт, первый клик его закрывает
            await frame.evaluate(_POPUP_JS, ["mark", ""])
            await self._mouse.click(frame, row.id, f"список{self._named(row)}")
            await asyncio.sleep(0.4)
            items = await frame.evaluate(_POPUP_JS, ["list", f"p{self._reader.reading_number}_", row.id])
            ads = await frame.evaluate("() => window.__qaAds || []")
            if ads:
                logging.info("📋 Это реклама, а не пункты списка: %s", listed(ads))
            if items:
                logging.info("📋 Список открыт, пунктов %d: %s", len(items), listed([item["text"] for item in items]))
                return items
            logging.info("📋 Попытка %d: пункты не появились.", attempt)
        return []

    async def _close(self, frame: Any, row: Row, items: list[dict], pause: float) -> None:
        await self._tab.page.keyboard.press("Escape")
        await asyncio.sleep(pause)
        if items and await frame.evaluate(_ANY_VISIBLE_JS, [item["id"] for item in items]):
            await self._mouse.click(frame, row.id, "список, чтобы закрыть: Escape не помог")   # Escape не закрыл список — закрываем кликом

    async def _search_field(self, frame: Any) -> list[dict]:
        """Строка поиска внутри открытого списка, если она есть."""
        return await frame.evaluate(_POPUP_JS, ["search", f"f{self._reader.reading_number}_"])
