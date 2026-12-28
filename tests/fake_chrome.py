"""Придуманный Chrome: вкладки и сайты без интернета и без настоящего браузера."""
import asyncio
from contextlib import asynccontextmanager
from typing import Any

import pytest

from solver.sources import chrome as chrome_module


class FakeResponse:
    """Файл, скачанный по ссылке."""

    def __init__(self, data: bytes) -> None:
        self.ok, self.status, self._data = bool(data), 200 if data else 404, data

    async def body(self) -> bytes:
        return self._data


class FakePage:
    """Вкладка. scripts — что вернёт каждый скрипт; ошибка вместо ответа — скрипт упадёт."""

    def __init__(self, url: str = "", title: str = "", scripts: dict[str, Any] | None = None, file: bytes = b"") -> None:
        self.url, self.scripts = url, scripts or {}
        self.id = ""
        self.context: Any = None
        self.frames = [self]
        self._title, self._file = title, file

    @property
    def request(self) -> "FakePage":
        return self

    async def get(self, url: str, timeout: float) -> FakeResponse:
        return FakeResponse(self._file)

    def is_closed(self) -> bool:
        return self.context is not None and self not in self.context.pages

    async def title(self) -> str:
        return self._title

    async def evaluate(self, js: str, argument: Any = None) -> Any:
        answer = self.scripts.get(js)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def wait_for_selector(self, selector: str, timeout: float) -> None:
        pass

    async def wait_for_load_state(self, state: str, timeout: float) -> None:
        pass


class FakeSession:
    """Команды браузеру: узнать id вкладки, открыть и закрыть фоновую."""

    def __init__(self, chrome: "FakeChrome", page: FakePage | None = None) -> None:
        self._chrome, self._page = chrome, page

    async def send(self, command: str, params: dict | None = None) -> dict:
        if command == "Target.getTargetInfo":
            return {"targetInfo": {"targetId": self._page.id}}
        if command == "Target.createTarget":
            return {"targetId": self._chrome.open(params["url"])}
        self._chrome.close_tab(params["targetId"])
        return {}

    async def detach(self) -> None:
        pass


class FakeChrome:
    """Браузер и его единственное окно. sites — начало адреса и страница, которая там откроется."""

    def __init__(self, sites: dict[str, FakePage] | None = None, tabs: list[FakePage] | None = None) -> None:
        self.sites = sites or {}
        self.pages: list[FakePage] = []
        self.opened: list[str] = []   # адреса всех открытых фоновых вкладок
        for page in tabs or []:
            self._add(page)
        self.tabs_at_start = list(self.pages)

    @property
    def contexts(self) -> list["FakeChrome"]:
        return [self]

    @property
    def chromium(self) -> "FakeChrome":
        return self

    @property
    def request(self) -> FakePage:
        return self.pages[0]

    async def connect_over_cdp(self, ws_url: str) -> "FakeChrome":
        return self

    async def close(self) -> None:
        pass

    async def new_browser_cdp_session(self) -> FakeSession:
        return FakeSession(self)

    async def new_cdp_session(self, page: FakePage) -> FakeSession:
        return FakeSession(self, page)

    def open(self, url: str) -> str:
        self.opened.append(url)
        page = next((site for start, site in self.sites.items() if url.startswith(start)), None) or FakePage()
        page.url = page.url or url
        return self._add(page)

    def close_tab(self, tab_id: str) -> None:
        self.pages = [page for page in self.pages if page.id != tab_id]

    def _add(self, page: FakePage) -> str:
        page.id, page.context = f"tab{len(self.opened)}-{len(self.pages)}", self
        self.pages.append(page)
        return page.id


def install(monkeypatch: pytest.MonkeyPatch, chrome: FakeChrome, module: Any = chrome_module) -> FakeChrome:
    """Подставляет придуманный Chrome вместо настоящего и убирает ожидания."""
    @asynccontextmanager
    async def playwright() -> Any:
        yield chrome

    real_sleep = asyncio.sleep
    monkeypatch.setattr(module, "async_playwright", playwright)
    monkeypatch.setattr(asyncio, "sleep", lambda _: real_sleep(0))
    return chrome
