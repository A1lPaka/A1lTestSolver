"""Полный текст произведения: Викитека, а если там нет — поисковики."""
import asyncio
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus, unquote

from ..events import Listener, Note
from ..run.settings import Settings
from ..text import _CAPTCHA_RE
from .background_tabs import BackgroundTabs
from .chrome import connected_browser
from .page_scripts import BOOK_CHAPTERS_JS, MAIN_TEXT_JS, WIKISOURCE_LINKS_JS, WIKISOURCE_RESULT_JS
from .search_engine import SearchEngine
from .search_results import EngineAnswer
from .test_title import LiteraryWork

_MIN_TEXT = 2000        # короче — это не произведение, а его описание
_ENOUGH_TEXT = 40_000   # столько текста хватает, вторую страницу не ищем
_MAX_LINKS = 6          # столько ссылок берём из одной выдачи
_TOO_SHORT = "мало текста"
_WIKISOURCE_SEARCH = "https://ru.wikisource.org/w/index.php?ns0=1&search="

# Видео, соцсети и сами поисковики: текста книги там нет
_NOT_BOOKS_RE = re.compile(r"^(?:youtube\.com|youtu\.be|rutube\.ru|vk\.com|vk\.ru|ok\.ru|dzen\.ru|ya\.ru|(?:google|yandex|bing)\.[a-z.]+)$", re.I)


@dataclass(frozen=True)
class BookText:
    """Найденный текст и откуда он."""
    url: str
    text: str


class BookFinder:
    """Ищет одно произведение в фоновых вкладках и читает 1–2 самых подходящих страницы."""

    def __init__(self, ws_url: str, work: LiteraryWork, settings: Settings, tell: Listener) -> None:
        self._ws_url = ws_url
        self._work = work
        self._settings = settings
        self._tell = tell
        self._tabs: BackgroundTabs | None = None
        self._found: list[BookText] = []
        self._engines = [SearchEngine(*engine, settings.search_wait) for engine in settings.search_engines]
        self._addresses: dict[str, str] = {}   # ссылка → где на самом деле оказались: Google ведёт через свою страницу

    async def find(self) -> list[BookText]:
        async with connected_browser(self._ws_url) as browser:
            self._tabs = await BackgroundTabs.create(browser)
            links = await self._wikisource_links()   # полные тексты классики, без капчи и рекламы
            await self._read_links(links)
            await self._search_engines(set(links))
        return self._found

    # --- где искать ---
    async def _wikisource_links(self) -> list[str]:
        try:
            return await self._run(_WIKISOURCE_SEARCH + quote_plus(self._work.name), WIKISOURCE_RESULT_JS,
                                   wait_for=".mw-search-results, #mw-content-text") or []
        except Exception:
            return []

    async def _search_engines(self, seen: set[str]) -> None:
        """Поисковики по очереди, пока текст не найдётся. seen — ссылки, которые уже читали."""
        for query in (self._work.query, f"{self._work.name} текст онлайн"):
            for engine in self._engines:
                if self._found:
                    return
                answer = await engine.ask(self._tabs, query)
                links = self._book_links(answer, seen)
                seen.update(links)
                self._tell(Note(f"🔎 {engine.name}: «{query}» — {answer.trouble or f'ссылок: {len(links)}'}"))
                await self._read_links(links)

    @staticmethod
    def _book_links(answer: EngineAnswer, seen: set[str]) -> list[str]:
        """Новые ссылки, где может быть текст, без повторов."""
        links = [hit.link for hit in answer.hits if hit.link and not hit.is_ai and not _NOT_BOOKS_RE.search(hit.site)]
        return [link for link in dict.fromkeys(links) if link not in seen][:_MAX_LINKS]

    # --- чтение страниц ---
    def _address(self, link: str) -> str:
        """Настоящий адрес уже открытой страницы."""
        return self._addresses.get(link, link)

    async def _read_links(self, links: list[str]) -> None:
        queue = links[:4]
        done = 0
        while done < len(queue) and done < 5:
            url = queue[done]
            done += 1
            book = await self._chapters_or_nothing(url)
            text = book.get("text") or ""
            if len(text) < _MIN_TEXT:
                book = {}   # берём обычный текст страницы: к сборке по главам он не относится
                try:
                    text = await self._main_text(url)
                except Exception as error:
                    self._tell(Note(f"📖 {self._address(url)[:80]}: не открылась ({type(error).__name__})"))
                    continue
            problem = self._problem(text)
            author_page = await self._author_page(self._address(url)) if problem == _TOO_SHORT else None
            if author_page and author_page not in queue:
                self._tell(Note(f"📖 Викитека: страница-развилка — перехожу на «{unquote(author_page.rsplit('/wiki/', 1)[-1])[:60]}»"))
                queue.insert(queue.index(url) + 1, author_page)
                continue
            if problem:
                self._tell(Note(f"📖 {self._address(url)[:80]}: {problem} — пропускаю"))
                continue
            if book.get("pages", 0) > 1:
                self._tell(Note(f"📚 собрал по главам: {book['pages']} стр., {len(text)} символов за {book['seconds']} с"))
            self._found.append(BookText(self._address(url), text))
            if sum(len(found.text) for found in self._found) > _ENOUGH_TEXT or len(self._found) >= 2:
                return

    async def _chapters_or_nothing(self, url: str) -> dict[str, Any]:
        """Сборка по главам упала или не успела — не беда: дальше попробуем обычный текст страницы."""
        try:
            return await self._read_chapters(url)
        except Exception:
            return {}

    async def _read_chapters(self, url: str) -> dict[str, Any]:
        """Книга, собранная по главам: text, pages, seconds."""
        seconds = self._settings.book_seconds
        return await self._run(url, BOOK_CHAPTERS_JS, [seconds * 1000, self._settings.library_max_chars, 4],
                               limit=seconds + 20) or {}

    async def _main_text(self, url: str) -> str:
        return await self._run(url, MAIN_TEXT_JS) or ""

    def _problem(self, text: str) -> str:
        """Почему страница не подходит; '' — подходит."""
        if len(text) < _MIN_TEXT:
            return _TOO_SHORT
        if _CAPTCHA_RE.search(text[:2000]):
            return "капча"
        stems = self._work.key_stems
        if stems and sum(stem in text.lower() for stem in stems) < max(1, len(stems) // 2):
            return "нет слов из названия"
        if not self._work.is_in(text):
            return f"это другое произведение (нет названия «{self._work.title}»)"
        return ""

    async def _author_page(self, url: str) -> str | None:
        """Викитека показала развилку: несколько произведений с одним названием, «Название (Автор)».
        Берём ссылку с фамилией автора."""
        stems = self._work.key_stems
        if "wikisource.org/wiki/" not in url or not stems:
            return None
        try:
            links = await self._run(url, WIKISOURCE_LINKS_JS) or []
        except Exception:
            links = []
        title = unquote(url.rsplit("/wiki/", 1)[-1]).replace("_", " ").lower()
        return next((link for link, name in links if name.lower().startswith(title + " (")
                     and any(stem in name.lower() for stem in stems)), None)

    async def _run(self, url: str, js: str, argument: Any = None, wait_for: str | None = None, limit: float = 10) -> Any:
        """Открывает страницу в фоновой вкладке, выполняет js и закрывает вкладку."""
        tab_id = await self._tabs.open(url)
        try:
            page = await self._tabs.page(tab_id, 12)
            if page is None:
                return None
            if wait_for is None:
                await asyncio.sleep(1.0)
            else:
                await self._wait_for(page, wait_for)
            self._addresses[url] = page.url
            return await asyncio.wait_for(page.evaluate(js, argument), limit)
        finally:
            await self._tabs.close(tab_id)

    @staticmethod
    async def _wait_for(page: Any, selector: str) -> None:
        try:
            await page.wait_for_selector(selector, timeout=6000)
        except Exception:
            pass
