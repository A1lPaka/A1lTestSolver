"""Элементы страницы из списка browser-use: сверка текста и перетаскивание."""
import asyncio
import re
from typing import Any

from browser_use import Browser

from ..text import _EDGE, _norm

_DRAG_STEPS = 15   # плавно: так перетаскивание понимают SortableJS и подобные


def texts_of(node: Any) -> list[str]:
    """Под какими текстами модель могла видеть этот элемент."""
    texts = {_norm(node.get_all_children_text())}
    try:
        texts.add(_norm(node.get_meaningful_text_for_llm()))
    except Exception:
        pass
    return [text for text in texts if text]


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
