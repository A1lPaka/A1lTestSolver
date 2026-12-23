"""Поиск по картинке в Яндексе."""
import asyncio
import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import quote

from playwright.async_api import Browser, Page

from ..run.settings import Settings
from ..text import _CAPTCHA_RE
from .background_tabs import BackgroundTabs
from .page_scripts import IMAGE_RESULTS_JS

_GUESS_RE = re.compile(
    r"(?:скорее всего|похоже|кажется|возможно|вероятно)[^\n]{0,25}?(?:на (?:изображении|картинке|фото\w*)|это)"
    r"\s*[:—–-]?\s*([^\n]{3,80})", re.I)
_NAME_RE = re.compile(r"\b[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2}\b")
_NOT_NAMES = {"Яндекс", "Картинки", "Похожие", "Все", "Скачать", "Найти", "Сайты", "Ещё", "Другие", "Размер", "Фото"}
_RESULTS_SELECTOR = '[class*="CbirSites"],[class*="CbirTags"],[class*="cbir"],[class*="Cbir"]'


@dataclass(frozen=True)
class ImageLabel:
    """Подпись к картинке."""
    text: str = ""             # пусто — ничего не нашлось
    is_captcha: bool = False   # Яндекс вместо ответа показал капчу


class ImageSearch:
    """Узнаёт, что на картинке, по её адресу в интернете."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def find(self, browser: Browser, image_url: str) -> ImageLabel:
        tabs = await BackgroundTabs.create(browser)
        tab_id = await tabs.open(self._settings.image_search_url.format(url=quote(image_url, safe="")))
        try:
            page = await tabs.page(tab_id)
            return ImageLabel() if page is None else await self._read(page)
        finally:
            await tabs.close(tab_id)
            await tabs.disconnect()

    async def _read(self, page: Page) -> ImageLabel:
        try:
            await page.wait_for_selector(_RESULTS_SELECTOR, timeout=self._settings.image_search_timeout * 600)
        except Exception:
            pass
        await asyncio.sleep(0.8)
        found = await page.evaluate(IMAGE_RESULTS_JS)
        text = found.get("text") or ""
        if _CAPTCHA_RE.search(text[:3000]):
            return ImageLabel(is_captcha=True)
        return ImageLabel(self._summarize(text, found.get("titles") or []))

    @staticmethod
    def _summarize(text: str, titles: list[str]) -> str:
        """Короткая подпись: догадка Яндекса, самое частое имя и заголовки страниц с этой картинкой."""
        parts = []
        guess = _GUESS_RE.search(text)
        if guess:
            parts.append(guess[1].strip(" .,;"))
        names = Counter(name for title in titles + ([guess[1]] if guess else [])
                        for name in dict.fromkeys(_NAME_RE.findall(title)) if not set(name.split()) & _NOT_NAMES)
        best, count = names.most_common(1)[0] if names else ("", 0)
        if count >= 2 and not any(best in part for part in parts):
            parts.append(f"чаще всего: {best}")
        if titles:
            parts.append("страницы: " + " | ".join(title[:60] for title in titles[:3]))
        return "; ".join(parts)[:220]
