"""Поиск в интернете и по картинкам в фоновых вкладках Chrome."""
import asyncio
import logging
import re

from playwright.async_api import async_playwright

from .browser import _wait_page_by_target
from .config import IMAGE_SEARCH_TIMEOUT, IMAGE_SEARCH_URL, SEARCH_ENGINES, SEARCH_RESULT_CHARS
from .text import _CAPTCHA_RE, _looks_relevant

SEARCH_STATE = {"total": 0, "since_answer": 0}


# Ссылки, которые при глубоком поиске НЕ открываем: сами поисковики, видео, соцсети и сайты с тестами
# (там чужие ответы — часто неверные, это не источник)
_DEEP_SKIP_RE = re.compile(
    r"google\.|yandex\.|(?:^|\.)ya\.ru|bing\.|microsoft\.|youtube\.|youtu\.be|rutube|vk\.com|ok\.ru|t\.me|"
    r"dzen\.ru|pinterest|instagram|facebook|twitter|x\.com|tiktok|"
    r"onlinetestpad|testograd|moretestov|webask|kahoot|quizizz|myquiz|udoba|uchitelya|infourok|"
    r"(?:^|[.-])tests?[.-]|quiz|vikto", re.I)

_LINKS_JS = """(sel) => {
  const box = document.querySelector(sel) || document.body, out = [], seen = new Set();
  for (const a of box.querySelectorAll('a[href^="http"]')) {
    if (!a.querySelector('h2,h3') && !a.closest('h2,h3')) continue;   // только заголовки результатов
    let u; try { u = new URL(a.href); } catch (e) { continue; }
    if (seen.has(u.host)) continue; seen.add(u.host); out.push(a.href);
    if (out.length >= 8) break;
  }
  return out;
}"""


async def search_in_background_tab(ws_url: str, query: str, good=None, deep=None) -> tuple[str, str]:
    """Ищет в пользовательском Chrome: открывает поисковик в ФОНОВОЙ вкладке, читает выдачу,
    закрывает вкладку. Вкладка с тестом не трогается. Возвращает (поисковик, текст).
    good(text) — есть ли в выдаче ответ; если нет — добавляется выдача следующего поисковика,
    а если ответа нет и там — deep(page_text) достаёт абзацы с 1–2 страниц из выдачи (глубокий поиск)."""
    from urllib.parse import quote_plus, urlparse

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(ws_url)
        cdp = None

        async def open_bg(url: str, selector: str | None, wait: float):
            target_id = (await cdp.send("Target.createTarget", {"url": url, "background": True}))["targetId"]
            page = await _wait_page_by_target(browser, target_id)
            if page is not None and selector:
                try:
                    await page.wait_for_selector(selector, timeout=int(wait * 1000))
                except Exception:
                    pass
            return target_id, page

        async def close_bg(target_id):
            try:
                await cdp.send("Target.closeTarget", {"targetId": target_id})
            except Exception:
                pass

        try:
            cdp = await browser.new_browser_cdp_session()
            results, links = [], []   # [(поисковик, текст)], ссылки из выдачи
            for engine, url_tpl, selector in SEARCH_ENGINES:
                target_id, page = await open_bg(url_tpl.format(q=quote_plus(query)), selector, 6)
                try:
                    if page is None:
                        continue
                    text = await page.evaluate(
                        "(sel) => { const el = document.querySelector(sel) || document.body;"
                        " return el ? el.innerText : ''; }",
                        selector,
                    )
                    text = " ".join((text or "").split())
                    if (
                        page.url.startswith("chrome-error://")      # сайт недоступен
                        or len(text) < 300
                        or _CAPTCHA_RE.search(text[:3000])
                        or not _looks_relevant(query, text)        # выдача «для ботов» не по теме
                    ):
                        logging.info("Поисковик %s не дал выдачу (капча/пусто) — пробую следующий.", engine)
                        continue
                    if deep is not None:
                        try:
                            links += [u for u in await page.evaluate(_LINKS_JS, selector)
                                      if not _DEEP_SKIP_RE.search(urlparse(u).netloc) and u not in links]
                        except Exception:
                            pass
                    results.append((engine, text))
                    if good is None or good(text) or len(results) >= 2:
                        break
                    # в выдаче нет ни одного варианта рядом со словами вопроса — смотрим ещё один поисковик
                    logging.info("В выдаче %s ответа не видно — добавляю выдачу следующего поисковика.", engine)
                finally:
                    await close_bg(target_id)
            if not results:
                return "", ""
            if len(results) == 1:
                engine, text = results[0][0], results[0][1][:SEARCH_RESULT_CHARS]
            else:
                half = SEARCH_RESULT_CHARS * 3 // 5
                engine = " + ".join(e for e, _ in results)
                text = "\n".join(f"[{e}] {t[:half]}" for e, t in results)
            # глубокий поиск: ответа нет ни в одной выдаче — читаем сами страницы (не больше двух)
            if deep is not None and good is not None and not any(good(t) for _, t in results) and links:
                found = []
                for u in links[:2]:
                    target_id, page = None, None
                    try:
                        target_id, page = await asyncio.wait_for(open_bg(u, "body", 4), 8)
                        if page is None:
                            continue
                        await asyncio.sleep(0.8)
                        body = await asyncio.wait_for(page.evaluate("() => document.body ? document.body.innerText : ''"), 4)
                        part = deep(body or "")
                        if part:
                            found.append(f"[Страница {urlparse(u).netloc}] {part}")
                    except Exception:
                        pass
                    finally:
                        if target_id:
                            await close_bg(target_id)
                hosts = ", ".join(urlparse(u).netloc for u in links[:2])
                if found:
                    logging.info("🔍 Глубокий поиск: в выдачах ответа нет — прочитал страницы (%s), нашёл абзацы по вопросу.", hosts)
                    text = text[:SEARCH_RESULT_CHARS // 2] + "\n" + "\n".join(found)
                    engine += " + страницы"
                else:
                    logging.info("🔍 Глубокий поиск: открыл %s — абзацев по вопросу нет.", hosts)
            return engine, text
        finally:
            await browser.close()  # только отключение от Chrome


_IMG_GUESS_RE = re.compile(
    r"(?:скорее всего|похоже|кажется|возможно|вероятно)[^\n]{0,25}?(?:на (?:изображении|картинке|фото\w*)|это)"
    r"\s*[:—–-]?\s*([^\n]{3,80})", re.I)
_NAME_RE = re.compile(r"\b[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2}\b")
_NAME_STOP = {"Яндекс", "Картинки", "Похожие", "Все", "Скачать", "Найти", "Сайты", "Ещё", "Другие", "Размер", "Фото"}


def _summarize_image_page(text: str, titles: list[str]) -> str:
    """Короткая подпись картинки по странице «поиск по картинке»: догадка + частое имя + заголовки."""
    parts = []
    m = _IMG_GUESS_RE.search(text)
    if m:
        parts.append(m.group(1).strip(" .,;"))
    counts: dict[str, int] = {}
    for t in titles + ([m.group(1)] if m else []):
        for name in set(_NAME_RE.findall(t)):
            if not set(name.split()) & _NAME_STOP:
                counts[name] = counts.get(name, 0) + 1
    best = sorted(counts.items(), key=lambda kv: -kv[1])
    if best and best[0][1] >= 2 and not any(best[0][0] in p for p in parts):
        parts.append(f"чаще всего: {best[0][0]}")
    if titles:
        parts.append("страницы: " + " | ".join(t[:60] for t in titles[:3]))
    return "; ".join(parts)[:220]


async def image_search(browser, img_url: str) -> tuple[str | None, bool]:
    """Поиск по картинке в фоновой вкладке Chrome. Возвращает (подпись или None, была_ли_капча)."""
    from urllib.parse import quote
    cdp = await browser.new_browser_cdp_session()
    tid = (await cdp.send("Target.createTarget", {"url": IMAGE_SEARCH_URL.format(url=quote(img_url, safe="")),
                                                  "background": True}))["targetId"]
    try:
        page = await _wait_page_by_target(browser, tid)
        if page is None:
            return None, False
        try:
            await page.wait_for_selector('[class*="CbirSites"],[class*="CbirTags"],[class*="cbir"],[class*="Cbir"]',
                                         timeout=IMAGE_SEARCH_TIMEOUT * 600)
        except Exception:
            pass
        await asyncio.sleep(0.8)
        data = await page.evaluate("""() => {
            const titles = [...document.querySelectorAll(
              '[class*="CbirSites"] [class*="Title"], [class*="CbirSites"] a, [class*="CbirObjectResponse"] [class*="Title"], [class*="cbir-sites"] a')]
              .map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim()).filter(t => t.length > 8);
            return {text: document.body ? document.body.innerText : '', titles: [...new Set(titles)].slice(0, 8)};
        }""")
        text = data.get("text") or ""
        if _CAPTCHA_RE.search(text[:3000]):
            return None, True
        summary = _summarize_image_page(text, data.get("titles") or [])
        return (summary or None), False
    finally:
        try:
            await cdp.send("Target.closeTarget", {"targetId": tid})
        except Exception:
            pass
        try:
            await cdp.detach()
        except Exception:
            pass
