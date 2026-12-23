"""Chrome пользователя: подключение, список вкладок и поиск нужной."""
import asyncio
import json
import socket
import time
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlparse

from playwright.async_api import Browser, Page, async_playwright

from .page_scripts import DESCRIPTION_JS

_OPEN_TIMEOUT = 0.3   # сек: на этом же компьютере открытый порт отвечает сразу
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # в обход прокси


@dataclass(frozen=True)
class ChromeTab:
    """Одна вкладка."""
    id: str
    title: str
    url: str

    @property
    def name(self) -> str:
        """Название вкладки; у PDF без заголовка — имя файла."""
        if self.title and self.title.strip().lower() != "untitled":
            return self.title
        return unquote(urlparse(self.url).path.rsplit("/", 1)[-1]) or "Без названия"


@asynccontextmanager
async def connected_browser(ws_url: str) -> AsyncIterator[Browser]:
    """Подключается к открытому Chrome на время блока. Сам Chrome остаётся открытым: close() только отключает от него."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(ws_url)
        try:
            yield browser
        finally:
            await browser.close()


async def tab_id(page: Page) -> str:
    """id вкладки: по нему её узнаём, потому что порядок вкладок ненадёжен."""
    session = await page.context.new_cdp_session(page)
    try:
        info = await session.send("Target.getTargetInfo")
    finally:
        await session.detach()
    return info["targetInfo"]["targetId"]


async def wait_page(browser: Browser, wanted_id: str, timeout: float = 8.0) -> Page | None:
    """Страница вкладки с данным id (она появляется не мгновенно)."""
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        for page in [page for context in browser.contexts for page in context.pages]:
            try:
                found_id = await tab_id(page)
            except Exception:
                continue  # вкладка закрылась, пока мы её перебирали
            if found_id == wanted_id:
                await _wait_loaded(page, deadline)
                return page
        await asyncio.sleep(0.2)
    return None


async def _wait_loaded(page: Page, deadline: float) -> None:
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=max(1, deadline - time.perf_counter()) * 1000)
    except Exception:
        pass


class Chrome:
    """Chrome с открытым портом управления. Здесь только вкладки, их содержимое читают другие."""

    def __init__(self, port: int) -> None:
        self._port = port
        self.ws_url = ""   # адрес для подключения; известен после connect

    def is_open(self) -> bool:
        """Запущен ли Chrome. Отвечает быстро: connect при закрытом Chrome ждёт две секунды."""
        try:
            with socket.create_connection(("127.0.0.1", self._port), timeout=_OPEN_TIMEOUT):
                return True
        except OSError:
            return False

    def connect(self) -> None:
        """Узнаёт адрес для подключения. Chrome не запущен — будет ошибка."""
        self.ws_url = self._get("/json/version")["webSocketDebuggerUrl"]

    def tabs(self) -> list[ChromeTab]:
        """Обычные вкладки, без служебных и расширений."""
        return [ChromeTab(tab["id"], tab.get("title") or "", tab.get("url") or "") for tab in self._get("/json")
                if tab.get("type") == "page"
                and not tab.get("url", "").startswith(("devtools://", "chrome-extension://"))]

    def show(self, tab: ChromeTab) -> None:
        """Выводит вкладку на передний план."""
        self._get(f"/json/activate/{tab.id}")

    async def description(self, tab: ChromeTab) -> str:
        """Описание страницы и её заголовок. Не прочиталось — пустая строка: без описания можно обойтись."""
        try:
            async with connected_browser(self.ws_url) as browser:
                page = await wait_page(browser, tab.id, 5)
                return "" if page is None else await asyncio.wait_for(page.evaluate(DESCRIPTION_JS), 5)
        except Exception:
            return ""

    def _get(self, path: str) -> Any:
        with _opener.open(f"http://127.0.0.1:{self._port}{path}", timeout=3) as response:
            body = response.read().decode("utf-8")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return body
