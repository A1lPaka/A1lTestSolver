"""Мышь: клик и перетаскивание на странице теста."""
import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from enum import Enum, auto
from typing import Any

from ..action_log import why
from ..page import TestPage
from ..page_js import _HTML5_DRAG_JS

_AD_CLOSE_WAIT = 6.0   # сек: крестик у рекламы часто появляется не сразу
# Окно, перехватившее клик, — реклама (class="ad-pause active"), а не подпись или шапка самой страницы
_AD_OVER_RE = re.compile(r'class="(?:[^"]*[\s_-])?(?:ads?|advert\w*|adfox|reklama)(?:[\s_-][^"]*)?".*intercepts pointer', re.I)
_HOLD = 0.25   # сек: столько держим карточку, прежде чем тащить
_TO_CENTER_JS = "e => e.scrollIntoView({block: 'center', behavior: 'instant'})"
_IS_ON_SCREEN_JS = """e => {
  const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
  if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) return false;
  const top = e.getRootNode().elementFromPoint(x, y);   // поверх может лежать прилипшая шапка
  return !!top && (e.contains(top) || top.contains(e));
}"""


class DragWay(Enum):
    """Способ перетащить карточку."""
    PLAYWRIGHT = auto()
    HAND = auto()
    EVENTS = auto()
    CLICKS = auto()


_WAY_NAMES = {DragWay.PLAYWRIGHT: "обычный бросок", DragWay.HAND: "медленно, как рукой",
              DragWay.EVENTS: "событиями страницы", DragWay.CLICKS: "двумя щелчками"}


def element(frame: Any, element_id: str) -> Any:
    """Элемент страницы по метке, которую поставил QuestionReader."""
    return frame.locator(f'[data-qa="{element_id}"]').first


class Mouse:
    """Нажимает и перетаскивает. Если обычный способ сайт не принял, пробует запасные."""

    def __init__(self, tab: TestPage) -> None:
        self._tab = tab

    async def click(self, frame: Any, element_id: str, what: str = "") -> str:
        """Возвращает текст ошибки или '', если клик удался. what — на что нажимаем, для лога."""
        what, way = what or "элемент без подписи", ""
        target = element(frame, element_id)
        try:
            await target.click(timeout=3000)
        except Exception as error:
            logging.info("🖱️ Клик: %s — обычный не вышел: %s", what, why(error))
            if await self._click_under_popup(target, is_ad=bool(_AD_OVER_RE.search(str(error)))):
                logging.info("🖱️ Клик: %s — вышел, когда закрыл всплывающее окно.", what)
                return ""
            way = " — запасным способом, из кода страницы"
            try:
                await target.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")
            except Exception as e:
                logging.info("🖱️ Клик: %s — запасной тоже не вышел: %s", what, why(e))
                return f"не удалось кликнуть ({(str(e) or repr(e)).splitlines()[0][:120]})"
        logging.info("🖱️ Клик: %s%s", what, way)
        await self._move_away()
        await asyncio.sleep(0.15)
        return ""

    async def _click_under_popup(self, target: Any, is_ad: bool) -> bool:
        """Клик перехватило всплывающее окно: закрываем его и пробуем ещё раз. Реклама: ждём, пока её дадут закрыть."""
        end = time.perf_counter() + (_AD_CLOSE_WAIT if is_ad else 0)
        while not await self._tab.close_popups():
            if time.perf_counter() >= end:
                return False
            await asyncio.sleep(0.5)
        try:
            await target.click(timeout=3000)
        except Exception as error:
            logging.info("🖱️ Повторный клик не вышел: %s", why(error))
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
                   is_done: Callable[[], Awaitable[bool]], what: str = "") -> bool:
        """Перетаскивает разными способами по очереди, пока is_done не подтвердит результат."""
        for way in (DragWay.PLAYWRIGHT, DragWay.HAND, DragWay.EVENTS):
            if await self.drag_by(way, frame, source_id, target_id, 0.25 if is_upward else 0.75, what):
                await asyncio.sleep(0.4)
                if await is_done():
                    logging.info("🤏 Карточка встала на место.")
                    return True
                logging.info("🤏 Бросок сделан, но карточка не встала — пробую следующий способ.")
        return False

    async def drag_by(self, way: DragWay, frame: Any, source_id: str, target_id: str, height: float = 0.5,
                      what: str = "") -> bool:
        """Один бросок одним способом. height — в какую часть цели: 0 — верхний край, 1 — нижний. False — не вышло и начать."""
        source, target = element(frame, source_id), element(frame, target_id)
        logging.info("🤏 Тащу %s: %s", what or "карточку", _WAY_NAMES[way])
        try:
            if way is DragWay.PLAYWRIGHT:
                await source.drag_to(target, timeout=3000)
            elif way is DragWay.HAND:
                await self._drag_by_hand(source, target, height)
            elif way is DragWay.EVENTS:
                await frame.evaluate(_HTML5_DRAG_JS, [source_id, target_id, height < 0.5])
            else:   # на некоторых сайтах карточку выбирают щелчком, а вторым щелчком указывают место
                await source.click(timeout=1500)
                await target.click(timeout=1500)
        except Exception as error:
            logging.info("🤏 Бросок не вышел: %s", why(error))
            return False
        finally:
            await self._release()
        return True

    async def _release(self) -> None:
        """Бросок мог сорваться на полпути: не оставляем кнопку мыши нажатой."""
        try:
            await self._tab.page.mouse.up()
        except Exception:
            pass

    async def _drag_by_hand(self, source: Any, target: Any, height: float) -> None:
        """Медленно, как рукой: многие сайты не замечают мгновенного перетаскивания, а некоторые ждут, пока карточку подержат."""
        await self._show_both(source, target)
        start = await self._box(source)
        mouse = self._tab.page.mouse
        x, y = start["x"] + start["width"] / 2, start["y"] + start["height"] / 2
        await mouse.move(x, y)
        await mouse.down()
        await asyncio.sleep(_HOLD)
        await mouse.move(x + 4, y + 4, steps=3)
        await mouse.move(x + 12, y + 8, steps=3)
        if not await target.evaluate(_IS_ON_SCREEN_JS, timeout=2000):   # место далеко: прокручиваем, не отпуская карточку
            await target.evaluate(_TO_CENTER_JS, timeout=2000)
            await asyncio.sleep(0.2)
        end = await self._box(target)
        x, y = end["x"] + end["width"] / 2, end["y"] + end["height"] * height
        await mouse.move(x, y, steps=15)
        await asyncio.sleep(0.2)
        await mouse.move(x, y + 1)
        await asyncio.sleep(0.05)
        await mouse.up()

    @staticmethod
    async def _show_both(source: Any, target: Any) -> None:
        """Карточку и место — на экран вместе, если они туда помещаются."""
        await source.scroll_into_view_if_needed(timeout=2000)
        if not await target.evaluate(_IS_ON_SCREEN_JS, timeout=2000):
            await target.scroll_into_view_if_needed(timeout=2000)
            if not await source.evaluate(_IS_ON_SCREEN_JS, timeout=2000):
                await source.evaluate(_TO_CENTER_JS, timeout=2000)
        await asyncio.sleep(0.05)

    @staticmethod
    async def _box(item: Any) -> dict[str, float]:
        box = await item.bounding_box(timeout=2000)
        if not box:
            raise RuntimeError("элемента нет на экране")
        return box
