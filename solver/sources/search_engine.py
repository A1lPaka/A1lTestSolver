"""Один поисковик: открыть выдачу в фоновой вкладке и прочитать её."""
import asyncio
import re
import time
from typing import Any
from urllib.parse import quote_plus

from playwright.async_api import Page

from ..action_log import SEARCH
from ..text import _CAPTCHA_RE
from .background_tabs import BackgroundTabs
from .page_scripts import RESULTS_JS
from .search_results import EngineAnswer, SearchHit, real_link, site_name

_MAX_FAILS = 3        # столько неудач подряд — и до конца теста не спрашиваем
_CHECK_EVERY = 0.2    # сек
_NO_RESULTS_RE = re.compile(r"ничего не (?:найдено|нашлось)|did not match any|нет результатов", re.I)
_CAPTCHA_PAGE_RE = re.compile(r"/sorry/|showcaptcha", re.I)


class SearchEngine:
    """Помнит свои неудачи. Капчу не проходит: это просто неудача."""

    def __init__(self, name: str, address: str, selector: str, wait: float) -> None:
        self.name = name
        self._address = address
        self._selector = selector
        self._wait = wait
        self._fails = 0   # сколько раз подряд не ответил

    @property
    def is_available(self) -> bool:
        return self._fails < _MAX_FAILS

    async def ask(self, tabs: BackgroundTabs, query: str) -> EngineAnswer:
        started = time.perf_counter()
        hits, trouble = [], ""
        try:
            async with asyncio.timeout(self._wait):
                async with tabs.opened(self._address.format(q=quote_plus(query))) as tab_id:
                    hits, trouble = await self._read(await tabs.page(tab_id), query)
        except TimeoutError:
            trouble = "нет выдачи"
        except Exception as error:
            trouble = f"страница не открылась ({type(error).__name__})"
        self._remember(trouble)
        return EngineAnswer(self.name, hits, trouble, time.perf_counter() - started)

    def _remember(self, trouble: str) -> None:
        self._fails = self._fails + 1 if trouble else 0
        if not self.is_available:
            SEARCH.info("🔎 %s: %d неудачи подряд — до конца теста его не спрашиваю.", self.name, _MAX_FAILS)

    async def _read(self, page: Page | None, query: str) -> tuple[list[SearchHit], str]:
        """Ждёт выдачу. Возвращает строки или причину, по которой их не будет."""
        if page is None:
            return [], "вкладка не открылась"
        count = 0
        while True:
            state = await self._state(page)
            hits = [hit for item in state["hits"] if (hit := self._hit(item))]
            if hits and len(hits) == count:   # список больше не растёт
                return (self._with_ai(hits, state["ai"]), "") if self._is_relevant(query, hits) else ([], "выдача не по теме")
            count = len(hits)
            if not hits and (_CAPTCHA_PAGE_RE.search(page.url) or _CAPTCHA_RE.search(state["page"])):
                return [], "капча"
            if not hits and _NO_RESULTS_RE.search(state["page"]):
                return [], ""   # честный ответ, а не неудача
            await asyncio.sleep(_CHECK_EVERY)

    async def _state(self, page: Page) -> dict[str, Any]:
        try:
            return await page.evaluate(RESULTS_JS, self._selector) or {"hits": [], "ai": "", "page": ""}
        except Exception:
            if page.is_closed():
                raise
            return {"hits": [], "ai": "", "page": ""}   # страница как раз переходит на другой адрес

    @staticmethod
    def _hit(item: dict[str, str]) -> SearchHit | None:
        link = real_link(item["link"])
        # у Google адрес сайта есть только в подписи, у остальных вернее сама ссылка
        site = site_name(item["address"]) if "google." in site_name(link) else site_name(link)
        text = " ".join(item["text"].split())
        return SearchHit(site, " ".join(item["title"].split()), text, link) if site and (text or item["title"]) else None

    def _with_ai(self, hits: list[SearchHit], text: str) -> list[SearchHit]:
        text = " ".join(text.split())
        return [*hits, SearchHit(f"ИИ {self.name}", "", text, is_ai=True)] if text else hits

    @staticmethod
    def _is_relevant(query: str, hits: list[SearchHit]) -> bool:
        """Хотя бы одно значимое слово запроса (по основе из 5 букв) есть в выдаче: «для ботов» бывает не по теме."""
        text = " ".join(f"{hit.title} {hit.text}" for hit in hits).lower()
        stems = {word[:5] for word in re.findall(r"\w{5,}", query.lower())}
        return not stems or any(stem in text for stem in stems)
