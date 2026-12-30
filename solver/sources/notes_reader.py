"""Конспекты из вкладок, которые выбрал пользователь."""
import asyncio
import logging
from dataclasses import dataclass

from playwright.async_api import Browser, Frame, Page

from ..events import Listener, Note
from ..run.settings import Settings
from .chrome import ChromeTab, connected_browser, tab_id
from .library import ReferenceLibrary
from .tables import spell_tables
from .page_scripts import PAGE_TEXT_JS
from .pdf_reader import PdfReader, UnreadablePdf

_ANSWER_WAIT = 10   # сек: столько ждём ответа страницы, дальше считаем её зависшей
_MIN_TEXT = 300     # знаков: меньше — скорее страница входа или ошибка, чем конспект


@dataclass(frozen=True)
class Notes:
    """Что из конспектов попадёт прямо в задание модели."""
    text: str = ""
    is_whole: bool = False   # конспект короткий и отдан целиком


@dataclass(frozen=True)
class NoteTrouble:
    """Конспект, который не прочитался, и почему."""
    tab: ChromeTab
    reason: str


@dataclass(frozen=True)
class _TabText:
    name: str
    text: str

    @property
    def one_line(self) -> str:
        """Без лишних пробелов и переносов: экономия токенов."""
        return " ".join(self.text.split())


class NotesReader:
    """Читает вкладки с конспектами: целиком в справочный текст, начало (или всё, если коротко) — в задание.
    Сначала read, сколько угодно раз: неудачные вкладки можно прочитать снова. В конце один раз finish."""

    def __init__(self, ws_url: str, pdf: PdfReader, library: ReferenceLibrary, settings: Settings,
                 tell: Listener) -> None:
        self._ws_url = ws_url
        self._pdf = pdf
        self._library = library
        self._settings = settings
        self._tell = tell
        self._found: dict[ChromeTab, _TabText] = {}   # что прочитано

    async def read(self, tabs: list[ChromeTab]) -> list[NoteTrouble]:
        """Читает вкладки одновременно и возвращает те, которые не прочитались. Одна другой не мешает."""
        for tab in tabs:
            self._found.setdefault(tab, _TabText(tab.name, ""))   # запоминает порядок, в котором их выбрали
        try:
            async with connected_browser(self._ws_url) as browser:
                pages = await self._pages(browser)
                reasons = await asyncio.gather(*(self._read_tab(tab, pages.get(tab.id)) for tab in tabs))
        except Exception as error:
            logging.exception("Конспекты не прочитались")
            reasons = [f"нет связи с Chrome ({self._in_short(error)})"] * len(tabs)
        return [NoteTrouble(tab, reason) for tab, reason in zip(tabs, reasons) if reason]

    def finish(self) -> Notes:
        """Раскладывает всё, что прочиталось."""
        tabs = [tab for tab in self._found.values() if tab.text.strip()]
        if not tabs:
            return Notes()
        for tab in tabs:   # целиком — в справочный текст: к вопросам пойдут подходящие отрывки
            self._library.add(tab.name, tab.text, is_chosen=True)
        return self._for_task(tabs)

    @staticmethod
    async def _pages(browser: Browser) -> dict[str, Page]:
        """Все открытые вкладки. Узнаёт их по id, а не по порядку. Какая-то закрылась на ходу — её здесь не будет."""
        async def find_id(page: Page) -> str:
            try:
                return await asyncio.wait_for(tab_id(page), _ANSWER_WAIT)
            except Exception:
                return ""

        pages = [page for context in browser.contexts for page in context.pages]
        return dict(zip(await asyncio.gather(*map(find_id, pages)), pages))

    async def _read_tab(self, tab: ChromeTab, page: Page | None) -> str:
        """Запоминает текст вкладки. Возвращает, почему её нельзя считать прочитанной, или ''."""
        if page is None:
            return "вкладка закрыта"
        try:
            await asyncio.wait_for(page.evaluate("1"), _ANSWER_WAIT)   # зависла — узнаём сразу
            text = await self._pdf.read(page)   # из PDF на странице — без меню и подвала сайта
            is_pdf = text is not None
            if not is_pdf:
                parts = await asyncio.gather(*map(self._frame_text, page.frames))   # главный фрейм идёт первым
                text = "\n".join(part for part in parts if part)
        except TimeoutError:
            return "страница не отвечает"
        except UnreadablePdf as error:
            return str(error)
        except Exception as error:
            return f"не открылась ({self._in_short(error)})"
        self._found[tab] = _TabText(tab.name, spell_tables(text))
        size = len(text.strip())
        if is_pdf or size >= _MIN_TEXT:
            return ""
        return f"почти нет текста (знаков: {size})" if size else "нет текста"

    @staticmethod
    async def _frame_text(frame: Frame) -> str:
        """Зависла вставка с рекламой — конспекту это не мешает."""
        try:
            return (await asyncio.wait_for(frame.evaluate(PAGE_TEXT_JS), _ANSWER_WAIT)).strip()
        except Exception:
            return ""

    @staticmethod
    def _in_short(error: Exception) -> str:
        return (str(error) or repr(error)).splitlines()[0][:100]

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
