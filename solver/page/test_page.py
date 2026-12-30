"""Вкладка с тестом: подключение, фреймы, прокрутка, всплывающие окна."""
import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from ..action_log import ChangeLog, why
from ..page_js import (
    _AD_FRAME_RE, _CLOSE_POPUPS_JS, _IMAGES_LOADING_JS, _OPEN_DETAILS_JS, _REVEAL_JS, _SCROLL_DOWN_JS,
)
from ..questions import Question
from ..sources import wait_page
from ..sources.chrome import tab_id
from .shadow import ShadowFrame, find_shadows, real_frame


class TestPage:
    """Вкладка с тестом в Chrome пользователя (отдельное подключение через Playwright).
    О вопросах и ответах ничего не решает, только даёт доступ к странице."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self) -> None:
        self._playwright = None
        self.browser = None
        self.page = None
        self._frame_troubles = ChangeLog()
        self.test_frame = None   # фрейм, где был последний ответ, то есть сам тест
        self.has_moved_on = False   # за этот шаг страница сменилась: вопросы, которые видела модель, уже не те

    # --- подключение ---
    async def attach(self, ws_url: str, target_id: str, leaves_dialogs: bool = False) -> None:
        """leaves_dialogs — на окна сайта («Точно завершить?») отвечает человек, программа их не трогает."""
        self._playwright = await async_playwright().start()
        self.browser = await self._playwright.chromium.connect_over_cdp(ws_url)
        self.page = await wait_page(self.browser, target_id)
        if self.page is None:
            raise RuntimeError("Playwright не нашёл вкладку с тестом")
        if leaves_dialogs:   # без слушателя Playwright сам нажал бы «Отмена», причём во всех вкладках
            self.page.context.on("dialog", lambda dialog: None)
        else:
            self.page.on("dialog", self._accept_dialog)

    @staticmethod
    async def _accept_dialog(dialog: Any) -> None:
        """alert / confirm / prompt сайта: без ответа страница «зависает»."""
        logging.info("Окно сайта (%s): «%s» — нажимаю OK.", dialog.type, dialog.message[:100])
        try:
            await dialog.accept()
        except Exception:
            pass

    async def close(self) -> None:
        """Отключается от Chrome. Сам Chrome остаётся открытым."""
        try:
            if self.browser:
                await self.browser.close()
        finally:
            if self._playwright:
                await self._playwright.stop()
            self._playwright = self.browser = self.page = None

    @property
    def is_ready(self) -> bool:
        return self.page is not None and not self.page.is_closed()

    @property
    def is_closed(self) -> bool:
        """Вкладка была подключена, но её закрыли. Не подключалась вовсе — это не «закрыта»."""
        return self.page is not None and self.page.is_closed()

    async def tab_id(self) -> str:
        return await tab_id(self.page)

    # --- фреймы ---
    @property
    def live_test_frame(self) -> Any:
        """Фрейм с тестом, если он известен и ещё на месте."""
        frame = self.test_frame
        return frame if frame is not None and not frame.is_detached() else None

    def frames(self) -> list:
        """Фреймы, где может быть тест: без рекламы, счётчиков и отсоединённых."""
        return [f for f in self.page.frames
                if not f.is_detached() and (f is self.page.main_frame or not _AD_FRAME_RE.search(f.url or ""))]

    async def shadows(self) -> list[ShadowFrame]:
        """Скрытые части страницы, где тоже может быть тест."""
        found: list[ShadowFrame] = []
        for frame in self.frames():
            try:
                found += await asyncio.wait_for(find_shadows(frame), 2)
            except Exception as error:
                self._frame_troubles.tell(f"👁️ Скрытые части страницы не проверил: {why(error)}")
        return found

    def frames_test_first(self) -> list:
        """Где искать результат. Тест живёт во вложенном фрейме — только в нём: на странице вокруг бывают баллы
        чужих тестов («Максимум 15 баллов»)."""
        test = self.live_test_frame
        if test is not None and real_frame(test) is not self.page.main_frame:
            return [test]
        return ([test] if test else []) + self.frames()

    async def run_in_frames(self, frames: list, js: str, make_arg: Callable[[int], Any] | None = None,
                            timeout: float = 4) -> list:
        """Выполняет js во всех фреймах одновременно: по очереди выходило до 4–6 секунд на каждый.
        make_arg — аргумент для фрейма по его номеру. Фрейм не ответил — вместо результата None."""
        async def run(frame: Any, number: int) -> Any:
            try:
                return await asyncio.wait_for(frame.evaluate(js, make_arg(number) if make_arg else None), timeout)
            except Exception as error:
                self._frame_troubles.tell(f"👁️ Часть страницы не ответила ({urlparse(getattr(frame, 'url', '')).netloc or 'без адреса'}): {why(error)}")
                return None
        return await asyncio.gather(*(run(frame, i) for i, frame in enumerate(frames)))

    async def run_everywhere(self, js: str) -> list:
        return await self.run_in_frames(self.frames(), js)

    # --- подготовка страницы ---
    async def scroll_test(self) -> None:
        """Прокрутка внутри теста. Если тест во фрейме (WebAsk на сайте) — только во фрейме,
        внешнюю страницу не трогаем, иначе она «уезжает» вниз."""
        if self.live_test_frame is None:
            return
        try:
            await asyncio.wait_for(self.live_test_frame.evaluate(_SCROLL_DOWN_JS), 3)
            logging.info("↕️ Прокрутил тест вниз.")
        except Exception as error:
            logging.info("↕️ Прокрутить не вышло: %s", why(error))

    async def scroll_to_last_options(self, questions: list[Question]) -> bool:
        """Долистывает до последнего варианта каждого вопроса: варианты ниже экрана могут подгружаться.
        True — страница сдвинулась, её надо прочитать заново."""
        moved = False
        for question in questions:
            parts = question.options or question.fields or question.rows or question.cards
            if not parts:
                continue
            try:
                moved |= bool(await asyncio.wait_for(question.frame.evaluate(_REVEAL_JS, parts[-1].id), 3))
            except Exception as error:
                logging.info("↕️ Долистать до последнего варианта не вышло: %s", why(error))
        if moved:
            logging.info("↕️  Долистал до последнего варианта — проверяю, нет ли ещё вариантов ниже.")
        return moved

    async def close_popups(self) -> list[str]:
        """Закрывает всплывающие окна (cookie, подписки, реклама), мешающие кликам."""
        closed = [text for found in await self.run_everywhere(_CLOSE_POPUPS_JS) for text in (found or [])]
        if closed:
            logging.info("🪟 Закрыл всплывающее окно: %s", ", ".join(f"«{text}»" for text in closed))
            await asyncio.sleep(0.4)
        return closed

    async def open_details(self) -> None:
        """«Справка: матрица переходов ▸» — данные для задачи бывают спрятаны под раскрывающейся строкой."""
        await self.run_everywhere(_OPEN_DETAILS_JS)

    async def wait_images(self, limit: float = 3.0) -> bool:
        """Ждёт, пока догрузятся картинки на экране (не дольше limit). True — пришлось ждать.
        Без этого вопрос по рисунку выглядит обычным текстом, и модель отвечает вслепую."""
        end, waited = time.perf_counter() + limit, False
        while time.perf_counter() < end:
            if not any(await self.run_everywhere(_IMAGES_LOADING_JS)):
                break
            waited = True
            await asyncio.sleep(0.15)
        if waited:
            logging.info("🖼️ Ждал картинки %.1f с.", time.perf_counter() - end + limit)
        return waited
