"""Текст из PDF: файл во вкладке или просмотрщик, встроенный в страницу сайта."""
import asyncio
import io
import logging
import re
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import pypdf
from playwright.async_api import Page

from ..events import Listener, Note
from ..run.settings import Settings
from .page_scripts import PDF_VIEWER_TEXT_JS


class PdfReader:
    """Читает PDF целиком. Сканы и фотографии не читает: текста в них нет."""

    def __init__(self, settings: Settings, tell: Listener) -> None:
        self._tell = tell
        self._max_chars = settings.library_max_chars

    async def read(self, page: Page) -> str | None:
        """Текст PDF из вкладки. None — PDF здесь нет, '' — есть, но прочитать не удалось."""
        text = await self._read_file(page)
        return text if text is not None else await self._read_viewer(page)

    # --- файл, открытый во вкладке ---
    async def _read_file(self, page: Page) -> str | None:
        """Сам просмотрщик Chrome текста не отдаёт, поэтому берём файл."""
        is_pdf = await self._content_type(page) == "application/pdf"
        path = urlparse(page.url).path
        if not is_pdf and not path.lower().endswith(".pdf"):
            return None
        name = unquote(path.rsplit("/", 1)[-1]) or "PDF"
        try:
            data = await self._load(page)
            if b"%PDF" not in data[:1024]:
                if is_pdf:
                    raise ValueError("сайт не отдал файл — скачайте PDF и откройте его в этом Chrome")
                return None   # адрес кончается на .pdf, но это обычная страница
            text, page_count = await asyncio.to_thread(self.extract, data)
            text = self._fix_math_chars(text)
        except Exception as error:
            self._tell(Note(f"⚠️ {name}: не удалось прочитать PDF ({error})."))
            return ""
        self._tell_result(name, text, page_count)
        return text

    @staticmethod
    async def _content_type(page: Page) -> str:
        try:
            return await asyncio.wait_for(page.evaluate("() => document.contentType"), 3)
        except Exception:
            return ""

    @staticmethod
    async def _load(page: Page) -> bytes:
        """Файл с диска (file://) или по ссылке, с куками этого же Chrome."""
        url = urlparse(page.url)
        if page.url.startswith("file:"):
            local = url2pathname(url.path) if not url.netloc else f"\\\\{url.netloc}" + url2pathname(url.path)
            return await asyncio.to_thread(Path(local).read_bytes)
        response = await page.context.request.get(page.url, timeout=60000)
        if not response.ok:
            raise ValueError(f"сайт ответил {response.status}")
        return await response.body()

    def _tell_result(self, name: str, text: str, page_count: int) -> None:
        if len(text) < 40 * min(page_count, 20):
            self._tell(Note(f"⚠️ {name}: в PDF почти нет текста (стр.: {page_count}) — похоже, это скан или фото. "
                            "Такие я читать не умею."))
            return
        self._tell(Note(f"📄 {name}: страниц {page_count}, прочитано символов {len(text)}"
                        + (" — файл очень большой, взято только начало." if len(text) > self._max_chars else ".")))

    # --- просмотрщик внутри страницы сайта ---
    async def _read_viewer(self, page: Page) -> str | None:
        for frame in page.frames:
            try:
                found = await asyncio.wait_for(frame.evaluate(PDF_VIEWER_TEXT_JS, self._max_chars), 40)
            except Exception:
                continue
            if found and len(found["text"].strip()) > 200:
                self._tell(Note(f"📄 {await page.title()}: PDF на странице, прочитаны все страницы ({found['pages']}), "
                                f"символов {len(found['text'])}."))
                return self._fix_math_chars(found["text"])
        return None

    # --- разбор файла ---
    def extract(self, data: bytes) -> tuple[str, int]:
        """Текст PDF и число страниц."""
        logging.getLogger("pypdf").setLevel(logging.ERROR)   # иначе сыплет замечаниями о мелких огрехах файла
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("файл закрыт паролем")
        text = "\n".join(self._without_headers(self._page_lines(reader))).replace("\u00ad", "")
        text = re.sub(r"(?<=[а-яёa-z])[-‐]\n(?=[а-яёa-z])", "", text)   # пере-\nнос → перенос
        return text, len(reader.pages)

    def _page_lines(self, reader: pypdf.PdfReader) -> list[list[str]]:
        pages, size = [], 0
        for page in reader.pages:
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""   # одна битая страница не должна лишать всего конспекта
            pages.append([line.strip() for line in text.split("\n") if line.strip()])
            size += len(text)
            if size > self._max_chars * 1.2:   # больше всё равно не поместится
                break
        return pages

    @staticmethod
    def _without_headers(pages: list[list[str]]) -> list[str]:
        """Выбрасывает колонтитулы: крайние строки, которые повторяются на многих страницах."""
        def pattern(line: str) -> str:
            return re.sub(r"\d+", "#", line)   # «Глава 2 · 15» и «Глава 2 · 16» — один колонтитул

        seen = Counter(edge for lines in pages for edge in {pattern(line) for line in lines[:2] + lines[-2:]})
        headers = {edge for edge, count in seen.items() if count >= max(3, len(pages) * 0.3)}
        return ["\n".join(line for i, line in enumerate(lines)
                          if not ((i < 2 or i >= len(lines) - 2) and pattern(line) in headers))
                for lines in pages]

    @staticmethod
    def _fix_math_chars(text: str) -> str:
        """«푎11» → «a11»: просмотрщик PDF теряет старший бит у математических букв, и они выглядят корейскими."""
        if len(re.findall(r"[\uac00-\ud3ff]", text)) > 20:
            return text   # настоящий корейский текст
        text = re.sub(r"[\ud400-\ud7ff]", lambda char: chr(ord(char[0]) + 0x10000), text)
        return re.sub(r"[\U0001d400-\U0001d7ff]", lambda char: unicodedata.normalize("NFKC", char[0]), text)
