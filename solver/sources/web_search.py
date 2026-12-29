"""Поиск в интернете: три поисковика сразу, при нужде — сами сайты."""
import asyncio
import time
from dataclasses import dataclass, field, replace

from ..action_log import SEARCH
from ..privacy import PrivacyFilter
from ..questions import SearchEvidence
from ..run.settings import Settings
from .background_tabs import BackgroundTabs
from .chrome import connected_browser
from .search_engine import SearchEngine
from .search_results import EngineAnswer, Source, SourceMerger
from .site_reader import SiteReader
from .source_votes import Agreement, Verdict, VoteCounter

_ENOUGH_ANSWERS = 2   # столько поисковиков ответило — последнего ждём совсем недолго


@dataclass
class SearchFindings:
    """Всё, что дал один поиск."""
    query: str
    answers: list[EngineAnswer] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    verdict: Verdict = Verdict(Agreement.NOTHING)


class WebSearch:
    """Ищет и считает поиски: их число ограничено на весь тест, а на один вопрос даётся один поиск."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._engines = [SearchEngine(*engine, settings.search_wait) for engine in settings.search_engines]
        self._privacy = PrivacyFilter([settings.registration_name, settings.registration_school])
        self._sites = SiteReader()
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
        SEARCH.info("🔎 Поиск (%d/%d): %s", self._total, self._settings.max_searches, query)

    def answer_given(self) -> None:
        """Ответ дан — по следующему вопросу снова можно искать."""
        self.was_used = False

    # --- поиск ---
    def clean(self, query: str) -> str:
        """Запрос без личных данных."""
        return " ".join(self._privacy.clean(query).split())

    async def find(self, ws_url: str, query: str, evidence: SearchEvidence | None = None) -> SearchFindings:
        """evidence знает вопрос: ответа не видно или источники спорят — читаются ещё и сами сайты."""
        findings, counter = SearchFindings(query), VoteCounter(evidence)
        async with connected_browser(ws_url) as browser:
            tabs = await BackgroundTabs.create(browser)
            findings.answers = await self._ask_engines(tabs, query)
            findings.sources = SourceMerger().merge(findings.answers)
            findings.verdict = counter.count(findings.sources)
            if evidence is not None and not findings.verdict.is_clear:
                await self._sites.read(tabs, findings.sources, findings.verdict, evidence)
                findings.verdict = counter.count(findings.sources)
        return findings

    async def _ask_engines(self, tabs: BackgroundTabs, query: str) -> list[EngineAnswer]:
        engines = [engine for engine in self._engines if engine.is_available]
        started = time.perf_counter()
        tasks = [asyncio.create_task(engine.ask(tabs, query)) for engine in engines]
        try:
            await self._wait_enough(tasks)
        finally:   # опоздавших не ждём, а при «Стоп» бросаем всех; каждый сам закроет свою вкладку
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        late = EngineAnswer("", trouble="не успел", seconds=time.perf_counter() - started)
        answers = [replace(late, engine=engine.name) if task.cancelled() else task.result()
                   for engine, task in zip(engines, tasks)]
        for answer in answers:
            SEARCH.info("🔎 %s: %s за %.1f с", answer.engine, answer.trouble or f"сайтов {len(answer.hits)}", answer.seconds)
        return answers

    async def _wait_enough(self, tasks: list[asyncio.Task[EngineAnswer]]) -> None:
        """Ждёт всех, но когда двое уже что-то нашли, третьему даёт немного времени."""
        waiting, deadline = set(tasks), float("inf")
        while waiting and time.perf_counter() < deadline:
            left = None if deadline == float("inf") else deadline - time.perf_counter()
            _, waiting = await asyncio.wait(waiting, timeout=left, return_when=asyncio.FIRST_COMPLETED)
            answered = sum(task.done() and bool(task.result().hits) for task in tasks)
            if answered >= _ENOUGH_ANSWERS and deadline == float("inf"):
                deadline = time.perf_counter() + self._settings.search_late_wait
