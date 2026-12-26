"""Конспекты из вкладок, которые выбрал пользователь."""
from dataclasses import dataclass

from playwright.async_api import Page

from ..events import Listener, Note
from ..run.settings import Settings
from .chrome import ChromeTab, connected_browser, tab_id
from .library import ReferenceLibrary
from .page_scripts import PAGE_TEXT_JS
from .pdf_reader import PdfReader


@dataclass(frozen=True)
class Notes:
    """Что из конспектов попадёт прямо в задание модели."""
    text: str = ""
    is_whole: bool = False   # конспект короткий и отдан целиком


@dataclass(frozen=True)
class _TabText:
    name: str
    text: str
    is_pdf: bool = False

    @property
    def one_line(self) -> str:
        """Без лишних пробелов и переносов: экономия токенов."""
        return " ".join(self.text.split())


class NotesReader:
    """Читает вкладки с конспектами: целиком в справочный текст, начало (или всё, если коротко) — в задание."""

    def __init__(self, ws_url: str, pdf: PdfReader, library: ReferenceLibrary, settings: Settings,
                 tell: Listener) -> None:
        self._ws_url = ws_url
        self._pdf = pdf
        self._library = library
        self._settings = settings
        self._tell = tell

    async def read(self, tab_ids: list[str]) -> Notes:
        if not tab_ids:
            return Notes()
        found = await self._read_tabs(tab_ids)
        tabs = [found[wanted] for wanted in tab_ids if wanted in found]
        for tab in tabs:
            if not tab.is_pdf and len(tab.text.strip()) < 300:   # о пустых PDF предупреждает сам PdfReader
                self._tell(Note(f"⚠️ «{tab.name}»: текста во вкладке почти нет, как конспект она не поможет."))
        tabs = [tab for tab in tabs if tab.text.strip()]
        if not tabs:
            return Notes()
        for tab in tabs:   # целиком — в справочный текст: к вопросам пойдут подходящие отрывки
            self._library.add(tab.name, tab.text, is_chosen=True)
        return self._for_task(tabs)

    async def _read_tabs(self, tab_ids: list[str]) -> dict[str, _TabText]:
        """Узнаёт вкладки по id, а не по порядку."""
        found = {}
        async with connected_browser(self._ws_url) as browser:
            for page in [page for context in browser.contexts for page in context.pages]:
                current = await tab_id(page)
                if current in tab_ids:
                    found[current] = await self._read_tab(page)
        return found

    async def _read_tab(self, page: Page) -> _TabText:
        pdf_text = await self._pdf.read(page)   # из PDF на странице — без меню и подвала сайта
        if pdf_text is not None:
            return _TabText(ChromeTab("", await page.title(), page.url).name, pdf_text, is_pdf=True)
        parts = []
        for frame in page.frames:  # главный фрейм идёт первым
            try:
                parts.append((await frame.evaluate(PAGE_TEXT_JS)).strip())
            except Exception:
                continue
        return _TabText(await page.title(), "\n".join(part for part in parts if part))

    def _for_task(self, tabs: list[_TabText]) -> Notes:
        """Делит место в задании поровну между вкладками."""
        total = sum(len(tab.one_line) for tab in tabs)
        is_whole = total <= self._settings.whole_notes_chars
        if is_whole:
            self._tell(Note(f"📒 Конспект короткий ({total} симв.) — модель получит его целиком."))
        limit = self._settings.whole_notes_chars if is_whole else self._settings.notes_in_task_chars // len(tabs)
        blocks = []
        for tab in tabs:
            text = tab.one_line
            if len(text) > limit:
                cut = text.rfind(" ", 0, limit)
                text = text[: cut if cut > 0 else limit] + " …"
            blocks.append(f"--- МАТЕРИАЛ ({tab.name}) ---\n{text}")
        return Notes("\n\n".join(blocks), is_whole)
