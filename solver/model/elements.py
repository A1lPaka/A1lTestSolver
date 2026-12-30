"""Элементы страницы из списка browser-use: сверка текста и перетаскивание."""
import asyncio
import difflib
import re
from typing import Any

from browser_use import Browser

from ..text import _EDGE, _norm

_LABEL_LEVELS = 3          # насколько выше галочки искать её подпись
_SAME_WITH_TYPO = 0.9      # «страница» и «страницу» похожи, «первую» и «вторую» — нет
_LONG_ENOUGH = 8           # знаков: в коротком слове одна буква меняет смысл
_DRAG_STEPS = 15   # плавно: так перетаскивание понимают SortableJS и подобные


def texts_of(node: Any) -> list[str]:
    """Под какими текстами модель могла видеть этот элемент."""
    texts = {_norm(node.get_all_children_text())}
    try:
        texts.add(_norm(node.get_meaningful_text_for_llm()))
    except Exception:
        pass
    return [text for text in [*texts, _label_of(node)] if text]


def _label_of(node: Any) -> str:
    """У самого кружка или галочки текста нет, только служебное «on». Подпись лежит в соседнем элементе той же строки."""
    attributes = getattr(node, "attributes", None) or {}
    if attributes.get("type") not in ("radio", "checkbox"):
        return ""
    row = node
    for _ in range(_LABEL_LEVELS):
        row = getattr(row, "parent_node", None)
        if row is None or _count_inputs(row) > 1:
            return ""   # выше уже соседние варианты
        text = _norm(row.get_all_children_text())
        if text:
            return text
    return ""


def _count_inputs(node: Any) -> int:
    own = str(getattr(node, "tag_name", "")).lower() == "input"
    return own + sum(map(_count_inputs, getattr(node, "children", None) or []))


def is_misspelled(expected: str, node: Any, others: list[Any]) -> bool:
    """Модель ошиблась в букве: «На вторую страница». Верим индексу, только если больше ни на что на странице
    это не похоже: «Аполлона» и «Аполона» могут оказаться разными вариантами."""
    def is_near(other: Any) -> bool:
        return any(re.findall(r"\d+", text) == re.findall(r"\d+", expected)
                   and difflib.SequenceMatcher(None, text, expected).ratio() >= _SAME_WITH_TYPO for text in texts_of(other))
    expected = _norm(expected)
    return len(expected) >= _LONG_ENOUGH and is_near(node) and not any(is_near(other) for other in others if other is not node)


def is_same_element(expected: str, node: Any) -> bool:
    """Тот ли это элемент, который назвала модель. «Начать» ↔ «Начать Enter», «26» ↔ «26 см»: совпадение
    целым словом в любую сторону."""
    expected = _norm(expected)
    if not expected:
        return False
    return any(text == expected or _has_word(text, expected) or _has_word(expected, text) for text in texts_of(node))


def _has_word(text: str, word: str) -> bool:
    return bool(re.search(rf"(?<!{_EDGE}){re.escape(word)}(?!{_EDGE})", text))


class ElementDragger:
    """Перетаскивает один элемент на другой настоящими движениями мыши."""

    def __init__(self, browser: Browser) -> None:
        self._browser = browser

    async def drag(self, source: Any, target: Any) -> bool:
        """False — не удалось узнать, где элементы на экране."""
        cdp = await self._browser.cdp_client_for_node(source)
        try:
            await cdp.cdp_client.send.DOM.scrollIntoViewIfNeeded(
                params={"backendNodeId": source.backend_node_id}, session_id=cdp.session_id)
        except Exception:
            pass
        start = await self._browser.get_element_coordinates(source.backend_node_id, cdp)
        end = await self._browser.get_element_coordinates(target.backend_node_id, cdp)
        if not start or not end:
            return False
        await self._move(cdp, self._center(start), self._center(end))
        return True

    @staticmethod
    def _center(box: Any) -> tuple[float, float]:
        return box.x + box.width / 2, box.y + box.height / 2

    @staticmethod
    async def _move(cdp: Any, start: tuple[float, float], end: tuple[float, float]) -> None:
        async def mouse(kind: str, x: float, y: float, **details: Any) -> None:
            await cdp.cdp_client.send.Input.dispatchMouseEvent(params={"type": kind, "x": x, "y": y, **details},
                                                               session_id=cdp.session_id)

        await mouse("mouseMoved", *start)
        await mouse("mousePressed", *start, button="left", buttons=1, clickCount=1)
        for i in range(1, _DRAG_STEPS + 1):
            x, y = (a + (b - a) * i / _DRAG_STEPS for a, b in zip(start, end))
            await mouse("mouseMoved", x, y, button="left", buttons=1)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        await mouse("mouseReleased", *end, button="left", buttons=0, clickCount=1)
        await asyncio.sleep(0.4)
