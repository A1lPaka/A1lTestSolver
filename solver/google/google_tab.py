"""Вкладка Google в Chrome с тестом."""
from playwright.async_api import Browser, Page

from ..sources.background_tabs import BackgroundTabs


class GoogleTab:
    """Одна фоновая вкладка на весь тест. В обычной вкладке капчу может пройти человек, и Google это запомнит."""

    def __init__(self) -> None:
        self._tabs: BackgroundTabs | None = None
        self._id = ""
        self._page: Page | None = None

    async def get(self, browser: Browser) -> Page:
        """Открытая страница. Вкладку закрыли — откроет новую."""
        if self._page is None or self._page.is_closed():
            self._tabs = self._tabs or await BackgroundTabs.create(browser)
            self._id = await self._tabs.open("about:blank")
            self._page = await self._tabs.page(self._id)
            if self._page is None:
                raise RuntimeError("вкладка не появилась")
        return self._page

    async def close(self) -> None:
        if self._tabs is not None:
            await self._tabs.close(self._id)
            await self._tabs.disconnect()
        self._tabs = self._page = None
