"""Страница инкогнито в Chrome с тестом."""
from playwright.async_api import Browser, Page


class IncognitoPage:
    """Одно свёрнутое окно инкогнито на весь тест: без аккаунта, истории и cookie основного профиля.
    Закроется само, когда программа отключится от Chrome."""

    def __init__(self) -> None:
        self._page: Page | None = None

    async def get(self, browser: Browser) -> Page:
        """Открытая страница. Окно закрыли — откроет новое."""
        if self._page is None or self._page.is_closed():
            context = await browser.new_context(no_viewport=True)
            self._page = await context.new_page()
            await self._minimize(self._page)
        return self._page

    @staticmethod
    async def _minimize(page: Page) -> None:
        """Чтобы окно не закрывало тест."""
        session = await page.context.new_cdp_session(page)
        try:
            window = await session.send("Browser.getWindowForTarget")
            await session.send("Browser.setWindowBounds",
                               {"windowId": window["windowId"], "bounds": {"windowState": "minimized"}})
        except Exception:
            pass   # не свернулось — работать это не мешает
        finally:
            await session.detach()
