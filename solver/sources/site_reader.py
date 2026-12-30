"""Глубокий поиск: читает сами сайты из выдачи."""
import asyncio
import re

from ..action_log import SEARCH
from ..questions import SearchEvidence
from .background_tabs import BackgroundTabs
from .page_scripts import PAGE_TEXT_JS
from .search_results import Source, SourceKind
from .source_votes import Verdict

# Видео, соцсети и файлы: текста по вопросу там не прочитать, а файл Chrome начал бы скачивать
_NOT_READ_RE = re.compile(r"youtube\.|youtu\.be|rutube|vk\.com|vk\.ru|ok\.ru|t\.me|dzen\.ru|pinterest|instagram|facebook|twitter|"
                          r"^x\.com|tiktok|reddit", re.I)
_FILE_RE = re.compile(r"\.(?:pdf|docx?|pptx?|xlsx?|rtf|zip)(?:$|[?#])|/(?:download|bitstream|getfile)(?:/|$|\?)", re.I)
_MAX_SITES = 2       # столько сайтов читаем, одновременно
_SITE_SECONDS = 8    # на один сайт


class SiteReader:
    """Заменяет строку выдачи абзацами с самого сайта. Новых источников не добавляет."""

    async def read(self, tabs: BackgroundTabs, sources: list[Source], verdict: Verdict, evidence: SearchEvidence) -> None:
        chosen = self._choose(sources, verdict, evidence)
        if not chosen:
            return
        # return_exceptions: и при «Стоп» ждём, пока закроются обе вкладки
        await asyncio.gather(*(self._read_site(tabs, source, evidence) for source in chosen), return_exceptions=True)
        read = [source.site for source in chosen if source.was_read]
        SEARCH.info("🔍 Глубокий поиск (%s): %s", ", ".join(source.site for source in chosen),
                     f"абзацы по вопросу есть на {', '.join(read)}" if read else "абзацев по вопросу нет")

    @staticmethod
    def _choose(sources: list[Source], verdict: Verdict, evidence: SearchEvidence) -> list[Source]:
        """Спорят — по одному сайту с каждой стороны. Иначе те, где больше слов вопроса."""
        def can_read(source: Source) -> bool:
            return (source.kind is SourceKind.SITE and bool(source.link) and not _NOT_READ_RE.search(source.site)
                    and not _FILE_RE.search(source.link))

        sides = [next(filter(can_read, group), None) for group in verdict.votes.values()]
        others = sorted(filter(can_read, sources), key=lambda source: -evidence.relevance(f"{source.title} {source.text}"))
        chosen: list[Source] = []
        for source in [*filter(None, sides), *others]:
            if source not in chosen:
                chosen.append(source)
        return chosen[:_MAX_SITES]

    @staticmethod
    async def _read_site(tabs: BackgroundTabs, source: Source, evidence: SearchEvidence) -> None:
        try:
            async with asyncio.timeout(_SITE_SECONDS):
                async with tabs.opened(source.link) as tab_id:
                    page = await tabs.page(tab_id)
                    if page is None:
                        return
                    await asyncio.sleep(0.8)   # текст многих сайтов дорисовывает скрипт
                    text = evidence.paragraphs(await page.evaluate(PAGE_TEXT_JS) or "")
        except Exception:
            return   # сайт не открылся или не успел: остаётся строка из выдачи
        if text:
            source.text, source.was_read = text, True
