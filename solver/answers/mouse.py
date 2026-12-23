"""Мышь: клик и перетаскивание на странице теста."""
import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from ..page import TestPage
from ..page_js import _HTML5_DRAG_JS


def element(frame: Any, element_id: str) -> Any:
    """Элемент страницы по метке, которую поставил QuestionReader."""
    return frame.locator(f'[data-qa="{element_id}"]').first


class Mouse:
    """Нажимает и перетаскивает. Если обычный способ сайт не принял, пробует запасные."""

    def __init__(self, tab: TestPage) -> None:
        self._tab = tab

    async def click(self, frame: Any, element_id: str) -> str:
        """Возвращает текст ошибки или '', если клик удался."""
        target = element(frame, element_id)
        try:
            await target.click(timeout=3000)
        except Exception:
            if await self._click_under_popup(target):
                return ""
            try:
                await target.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")
            except Exception as e:
                return f"не удалось кликнуть ({str(e).splitlines()[0][:120]})"
        await self._move_away()
        await asyncio.sleep(0.15)
        return ""

    async def _click_under_popup(self, target: Any) -> bool:
        """Клик перехватило всплывающее окно: закрываем его и пробуем ещё раз."""
        if not await self._tab.close_popups():
            return False
        try:
            await target.click(timeout=3000)
        except Exception:
            return False
        await asyncio.sleep(0.15)
        return True

    async def _move_away(self) -> None:
        """Убирает мышь в угол: подсветка при наведении не должна сойти за выбор."""
        try:
            await self._tab.page.mouse.move(2, 2)
        except Exception:
            pass

    async def drag(self, frame: Any, source_id: str, target_id: str, is_upward: bool,
                   is_done: Callable[[], Awaitable[bool]]) -> bool:
        """Перетаскивает тремя способами по очереди, пока is_done не подтвердит результат."""
        async def with_playwright() -> None:
            await element(frame, source_id).drag_to(element(frame, target_id), timeout=3000)

        async def by_hand() -> None:
            await self._drag_by_steps(element(frame, source_id), element(frame, target_id), is_upward)

        async def with_events() -> None:
            await frame.evaluate(_HTML5_DRAG_JS, [source_id, target_id, is_upward])

        for attempt in (with_playwright, by_hand, with_events):
            try:
                await attempt()
                await asyncio.sleep(0.4)
                if await is_done():
                    return True
            except Exception:
                pass
        return False

    async def _drag_by_steps(self, source: Any, target: Any, is_upward: bool) -> None:
        """Медленно, как рукой: SortableJS и похожие не замечают мгновенного перетаскивания."""
        await source.scroll_into_view_if_needed(timeout=2000)
        start, end = await source.bounding_box(), await target.bounding_box()
        if not start or not end:
            raise RuntimeError("элемента нет на экране")
        mouse = self._tab.page.mouse
        start_x, start_y = start["x"] + start["width"] / 2, start["y"] + start["height"] / 2
        end_x, end_y = end["x"] + end["width"] / 2, end["y"] + end["height"] * (0.25 if is_upward else 0.75)
        await mouse.move(start_x, start_y)
        await mouse.down()
        await mouse.move(start_x + 4, start_y + 4, steps=3)
        await mouse.move(end_x, end_y, steps=15)
        await asyncio.sleep(0.2)
        await mouse.move(end_x, end_y + 1)
        await mouse.up()
