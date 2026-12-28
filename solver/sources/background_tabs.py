"""Фоновые вкладки: открыть сайт в Chrome пользователя, не трогая вкладку с тестом."""
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from playwright.async_api import Browser, CDPSession, Page

from .chrome import wait_page


class BackgroundTabs:
    """Открывает и закрывает фоновые вкладки. Поиск в обычном Chrome реже получает капчу."""

    def __init__(self, browser: Browser, session: CDPSession) -> None:
        self._browser = browser
        self._session = session

    @classmethod
    async def create(cls, browser: Browser) -> "BackgroundTabs":
        return cls(browser, await browser.new_browser_cdp_session())

    @asynccontextmanager
    async def opened(self, url: str) -> AsyncIterator[str]:
        """Вкладка на время блока: with даёт её id. Закроется после ошибки, по истечении времени и по «Стоп»,
        даже если прервали раньше, чем Chrome успел сообщить id."""
        opening = asyncio.create_task(self.open(url))
        try:
            yield await asyncio.shield(opening)
        finally:
            with suppress(Exception):   # не открылась — закрывать нечего
                await self.close(await asyncio.wait_for(opening, 3))

    async def open(self, url: str) -> str:
        """Открывает вкладку и возвращает её id."""
        return (await self._session.send("Target.createTarget", {"url": url, "background": True}))["targetId"]

    async def page(self, tab_id: str, timeout: float = 8.0) -> Page | None:
        return await wait_page(self._browser, tab_id, timeout)

    async def close(self, tab_id: str) -> None:
        try:
            await self._session.send("Target.closeTarget", {"targetId": tab_id})
        except Exception:
            pass   # вкладку уже закрыли

    async def disconnect(self) -> None:
        """Нужен, когда само подключение к браузеру остаётся жить дальше."""
        try:
            await self._session.detach()
        except Exception:
            pass
