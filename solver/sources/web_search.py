"""Поиск в интернете в фоновых вкладках Chrome."""
import asyncio
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlparse

from playwright.async_api import Page

from ..questions import SearchEvidence
from ..run.settings import Settings
from ..text import _CAPTCHA_RE
from .background_tabs import BackgroundTabs
from .chrome import connected_browser
from .page_scripts import RESULT_LINKS_JS, RESULTS_TEXT_JS

# Ссылки, которые при глубоком поиске НЕ открываем: сами поисковики, видео, соцсети и сайты с тестами
# (там чужие ответы — часто неверные, это не источник)
_SKIPPED_SITES_RE = re.compile(
    r"google\.|yandex\.|(?:^|\.)ya\.ru|bing\.|microsoft\.|youtube\.|youtu\.be|rutube|vk\.com|ok\.ru|t\.me|"
    r"dzen\.ru|pinterest|instagram|facebook|twitter|x\.com|tiktok|"
    r"onlinetestpad|testograd|moretestov|webask|kahoot|quizizz|myquiz|udoba|uchitelya|infourok|"
    r"(?:^|[.-])tests?[.-]|quiz|vikto", re.I)
_MAX_SITES = 2   # столько сайтов из выдачи читаем при глубоком поиске


@dataclass(frozen=True)
class SearchResult:
    """Что нашлось и где. Ничего не нашлось — обе строки пустые."""
    engine: str = ""
    text: str = ""


@dataclass
class _Findings:
    """Собранное за один поиск: выдачи поисковиков и ссылки из них."""
    results: list[SearchResult] = field(default_factory=list)
    links: list[str] = field(default_factory=list)


class WebSearch:
    """Ищет и считает поиски: их число ограничено на весь тест, а на один вопрос даётся один поиск."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._total = 0
        self.was_used = False   # после последнего ответа уже искали

    # --- лимиты ---
    @property
    def is_limit_reached(self) -> bool:
        return self._total >= self._settings.max_searches

    def count(self, query: str) -> None:
        """Записывает начатый поиск."""
        self._total += 1
        self.was_used = True
        logging.info("🔎 Поиск (%d/%d): %s", self._total, self._settings.max_searches, query)

    def answer_given(self) -> None:
        """Ответ дан — по следующему вопросу снова можно искать."""
        self.was_used = False

    # --- поиск ---
    async def find(self, ws_url: str, query: str, evidence: SearchEvidence | None = None) -> SearchResult:
        """Читает выдачу. evidence знает вопрос: ответа в выдаче не видно — добавляется следующий поисковик,
        а если его нет и там — абзацы с сайтов из выдачи (глубокий поиск)."""
        async with connected_browser(ws_url) as browser:
            tabs = await BackgroundTabs.create(browser)
            findings = await self._ask_engines(tabs, query, evidence)
            if not findings.results:
                return SearchResult()
            result = self._join(findings.results)
            is_answered = evidence is None or any(evidence.has_answer(found.text) for found in findings.results)
            if is_answered or not findings.links:
                return result
            return await self._add_sites(tabs, result, findings.links[:_MAX_SITES], evidence)

    async def _ask_engines(self, tabs: BackgroundTabs, query: str, evidence: SearchEvidence | None) -> _Findings:
        findings = _Findings()
        for engine, address, selector in self._settings.search_engines:
            tab_id, page = await self._open(tabs, address.format(q=quote_plus(query)), selector, 6)
            try:
                text = await self._read_results(page, engine, query, selector) if page else ""
                if not text:
                    continue
                if evidence is not None:
                    findings.links += await self._new_links(page, selector, findings.links)
                findings.results.append(SearchResult(engine, text))
                if evidence is None or evidence.has_answer(text) or len(findings.results) >= 2:
                    break
                # в выдаче нет ни одного варианта рядом со словами вопроса — смотрим ещё один поисковик
                logging.info("В выдаче %s ответа не видно — добавляю выдачу следующего поисковика.", engine)
            finally:
                await tabs.close(tab_id)
        return findings

    @staticmethod
    async def _open(tabs: BackgroundTabs, url: str, selector: str, wait: float) -> tuple[str, Page | None]:
        tab_id = await tabs.open(url)
        page = await tabs.page(tab_id)
        if page is not None:
            try:
                await page.wait_for_selector(selector, timeout=int(wait * 1000))
            except Exception:
                pass
        return tab_id, page

    # --- выдача ---
    async def _read_results(self, page: Page, engine: str, query: str, selector: str) -> str:
        """Текст выдачи или '', если она не годится."""
        text = " ".join((await page.evaluate(RESULTS_TEXT_JS, selector) or "").split())
        is_unavailable = page.url.startswith("chrome-error://")
        if (is_unavailable or len(text) < 300 or _CAPTCHA_RE.search(text[:3000])
                or not self._is_relevant(query, text)):   # выдача «для ботов» не по теме
            logging.info("Поисковик %s не дал выдачу (капча/пусто) — пробую следующий.", engine)
            return ""
        return text

    @staticmethod
    def _is_relevant(query: str, text: str) -> bool:
        """Хотя бы одно значимое слово запроса (по основе из 5 букв) есть в выдаче."""
        text = text.lower()
        stems = {word[:5] for word in re.findall(r"\w{5,}", query.lower())}
        return not stems or any(stem in text for stem in stems)

    @staticmethod
    async def _new_links(page: Page, selector: str, known: list[str]) -> list[str]:
        try:
            return [link for link in await page.evaluate(RESULT_LINKS_JS, selector)
                    if not _SKIPPED_SITES_RE.search(urlparse(link).netloc) and link not in known]
        except Exception:
            return []

    def _join(self, results: list[SearchResult]) -> SearchResult:
        limit = self._settings.search_result_chars
        if len(results) == 1:
            return SearchResult(results[0].engine, results[0].text[:limit])
        share = limit * 3 // 5
        return SearchResult(" + ".join(result.engine for result in results),
                            "\n".join(f"[{result.engine}] {result.text[:share]}" for result in results))

    # --- глубокий поиск ---
    async def _add_sites(self, tabs: BackgroundTabs, result: SearchResult, links: list[str],
                         evidence: SearchEvidence) -> SearchResult:
        """Ответа нет ни в одной выдаче — читаем сами сайты."""
        parts = [part for link in links if (part := await self._read_site(tabs, link, evidence))]
        hosts = ", ".join(urlparse(link).netloc for link in links)
        if not parts:
            logging.info("🔍 Глубокий поиск: открыл %s — абзацев по вопросу нет.", hosts)
            return result
        logging.info("🔍 Глубокий поиск: в выдачах ответа нет — прочитал страницы (%s), нашёл абзацы по вопросу.", hosts)
        return SearchResult(result.engine + " + страницы",
                            result.text[:self._settings.search_result_chars // 2] + "\n" + "\n".join(parts))

    async def _read_site(self, tabs: BackgroundTabs, link: str, evidence: SearchEvidence) -> str:
        """Абзацы сайта про этот вопрос."""
        tab_id = None   # если сайт не открылся за 8 секунд, вкладка остаётся: см. «Найденные ошибки» в PROGRESS.md
        try:
            tab_id, page = await asyncio.wait_for(self._open(tabs, link, "body", 4), 8)
            if page is None:
                return ""
            await asyncio.sleep(0.8)
            text = await asyncio.wait_for(page.evaluate("() => document.body ? document.body.innerText : ''"), 4)
            paragraphs = evidence.paragraphs(text or "")
            return f"[Страница {urlparse(link).netloc}] {paragraphs}" if paragraphs else ""
        except Exception:
            return ""
        finally:
            if tab_id:
                await tabs.close(tab_id)
