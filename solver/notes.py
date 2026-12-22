"""Справочный текст: конспекты, PDF, тексты произведений и отрывки к вопросам."""
import asyncio
import logging
import re

from playwright.async_api import async_playwright

from .browser import _wait_page_by_target
from .config import REF_CRAWL_SECONDS, REF_MAX_CHARS, REF_PASSAGE_CHARS, REF_PASSAGES, SEARCH_ENGINES
from .text import _CAPTCHA_RE, _REF_STOP, _norm_ru, _stems


def _pdf_text(data: bytes) -> tuple[str, int]:
    """Текст PDF и число страниц. Колонтитулы (строки, повторяющиеся на многих страницах) выбрасываются."""
    import io
    from collections import Counter
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)   # иначе сыплет замечаниями о мелких огрехах файла
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("файл закрыт паролем")
    pages, size = [], 0
    for pg in reader.pages:
        try:
            t = pg.extract_text() or ""
        except Exception:
            t = ""   # одна битая страница не должна лишать всего конспекта
        pages.append([ln.strip() for ln in t.split("\n") if ln.strip()])
        size += len(t)
        if size > REF_MAX_CHARS * 1.2:   # больше всё равно не поместится
            break
    norm = lambda ln: re.sub(r"\d+", "#", ln)   # «Глава 2 · 15» и «Глава 2 · 16» — один колонтитул
    seen = Counter(n for p in pages for n in {norm(ln) for ln in p[:2] + p[-2:]})
    often = {n for n, c in seen.items() if c >= max(3, len(pages) * 0.3)}
    out = []
    for p in pages:
        last = len(p) - 2
        out.append("\n".join(ln for i, ln in enumerate(p) if not ((i < 2 or i >= last) and norm(ln) in often)))
    text = "\n".join(out).replace("\u00ad", "")
    return re.sub(r"(?<=[а-яёa-z])[-‐]\n(?=[а-яёa-z])", "", text), len(reader.pages)   # пере-\nнос → перенос


def _tab_name(title: str, url: str) -> str:
    """Название вкладки; у PDF без заголовка — имя файла."""
    from urllib.parse import unquote, urlparse
    if title and title.strip().lower() != "untitled":
        return title
    return unquote(urlparse(url).path.rsplit("/", 1)[-1]) or "Без названия"


# PDF, встроенный в страницу сайта через просмотрщик PDF.js (так делают учебные порталы): на странице
# нарисованы только ближайшие листы, поэтому текст берём у самого просмотрщика — сразу со всех страниц.
_PDFJS_TEXT_JS = r"""async (limit) => {
  const app = window.PDFViewerApplication; if (!app) return null;
  for (let i = 0; i < 20 && !app.pdfDocument; i++) await new Promise(r => setTimeout(r, 250));
  const doc = app.pdfDocument; if (!doc) return null;
  let out = '';
  for (let n = 1; n <= doc.numPages && out.length < limit; n++) {
    const c = await (await doc.getPage(n)).getTextContent();
    out += c.items.map(i => (i.str || '') + (i.hasEOL ? '\n' : '')).join('') + '\n';
  }
  return {pages: doc.numPages, text: out};
}"""


def _fix_math_chars(t: str) -> str:
    """«푎11» → «a11»: просмотрщик PDF теряет старший бит у математических букв, и они выглядят корейскими."""
    import unicodedata
    if len(re.findall(r"[\uac00-\ud3ff]", t)) > 20:
        return t   # настоящий корейский текст
    t = re.sub(r"[\ud400-\ud7ff]", lambda m: chr(ord(m[0]) + 0x10000), t)
    return re.sub(r"[\U0001d400-\U0001d7ff]", lambda m: unicodedata.normalize("NFKC", m[0]), t)


async def _read_embedded_pdf(page) -> str | None:
    for frame in page.frames:
        try:
            r = await asyncio.wait_for(frame.evaluate(_PDFJS_TEXT_JS, REF_MAX_CHARS), 40)
        except Exception:
            continue
        if r and len(r["text"].strip()) > 200:
            print(f"  📄 {await page.title()}: PDF на странице, прочитаны все страницы ({r['pages']}), символов {len(r['text'])}.")
            return _fix_math_chars(r["text"])
    return None


async def _read_pdf_tab(ctx, page) -> str | None:
    """Текст PDF, открытого во вкладке. None — это не PDF. Сам просмотрщик Chrome текста не отдаёт,
    поэтому берём файл: с диска (file://) или по ссылке, с куками этого же Chrome."""
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname
    url = page.url
    try:
        kind = await asyncio.wait_for(page.evaluate("() => document.contentType"), 3)
    except Exception:
        kind = ""
    path = urlparse(url).path
    if kind != "application/pdf" and not path.lower().endswith(".pdf"):
        return None
    name = unquote(path.rsplit("/", 1)[-1]) or "PDF"
    try:
        if url.startswith("file:"):
            p = urlparse(url)
            local = url2pathname(p.path) if not p.netloc else f"\\\\{p.netloc}" + url2pathname(p.path)
            data = await asyncio.to_thread(lambda: open(local, "rb").read())
        else:
            resp = await ctx.request.get(url, timeout=60000)
            if not resp.ok:
                raise ValueError(f"сайт ответил {resp.status}")
            data = await resp.body()
        if b"%PDF" not in data[:1024]:
            if kind == "application/pdf":
                raise ValueError("сайт не отдал файл — скачайте PDF и откройте его в этом Chrome")
            return None   # адрес кончается на .pdf, но это обычная страница
        text, n = await asyncio.to_thread(_pdf_text, data)
        text = _fix_math_chars(text)
    except Exception as e:
        print(f"  ⚠️ {name}: не удалось прочитать PDF ({e}).")
        return ""
    if len(text) < 40 * min(n, 20):
        print(f"  ⚠️ {name}: в PDF почти нет текста (стр.: {n}) — похоже, это скан или фото. Такие я читать не умею.")
        return text
    print(f"  📄 {name}: страниц {n}, прочитано символов {len(text)}"
          + (" — файл очень большой, взято только начало." if len(text) > REF_MAX_CHARS else "."))
    return text


# ---------- Справочный текст (конспекты, текст произведения) ----------
class Reference:
    """Справочный текст, разбитый на отрывки; поиск отрывков по словам вопроса (TF-IDF по основам)."""

    def __init__(self):
        self.chunks: list[tuple[str, str, set]] = []   # (источник, текст, основы)
        self.df: dict[str, int] = {}
        self.sources: list[str] = []
        self.size = 0

    def add(self, title: str, text: str) -> bool:
        """Добавляет текст. False — если это тот же текст, что уже есть (другая редакция того же произведения)."""
        import html as _html
        text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", _html.unescape(text or "")).strip()
        if len(text) < 300 or self.size >= REF_MAX_CHARS:
            return False
        text = text[: REF_MAX_CHARS - self.size]
        sents = re.split(r"(?<=[.!?…])\s+|\n+", text)
        new, buf = [], ""
        for s in sents:
            if len(buf) + len(s) > REF_PASSAGE_CHARS and buf:
                new.append(buf)
                buf = buf[-120:]   # перекрытие: ответ не должен разрезаться между отрывками
            buf = (buf + " " + s).strip()
        if buf:
            new.append(buf)
        new = [c for c in new if not _REF_JUNK_RE.search(c)]   # служебное: лицензия, ссылки, навигация
        if not new:
            return False
        if self.chunks:   # тот же текст уже есть (вкладка-конспект + Викитека) — не дублируем
            sample = new[len(new) // 4: len(new) // 4 + 6]
            have = [st for _, _, st in self.chunks]
            dup = sum(any(_jacc(set(_stems(c)), h) > 0.5 for h in have) for c in sample)
            if sample and dup >= len(sample) * 0.5:
                return False
        self.size += len(text)
        self.sources.append(title)
        for c in new:
            self._chunk(title, c)
        return True

    def _chunk(self, title: str, text: str) -> None:
        st = set(_stems(text))
        if len(st) < 5:
            return
        self.chunks.append((title, text, st))
        for s in st:
            self.df[s] = self.df.get(s, 0) + 1

    def find(self, question: str, extra: str = "", k: int = REF_PASSAGES) -> list[str]:
        """Отрывки по вопросу. Слова самого вопроса весят вдвое больше слов вариантов;
        отрывок берётся, только если в нём есть РЕДКИЕ слова из вопроса (не только «Герасим»)."""
        import math
        qs, xs = set(_stems(question)), set(_stems(extra))
        if not (qs or xs) or not self.chunks:
            return []
        n = len(self.chunks)
        idf = {s: math.log((n + 1) / (self.df.get(s, 0) + 0.5)) for s in qs | xs}
        is_rare = lambda s: self.df.get(s, 0) and self.df[s] <= max(3, n * 0.08)
        rare = {s for s in qs if is_rare(s)}
        # редкое слово варианта тоже опора: «Как звали отца Дарёнки?» → «семья Григория Потопаева»
        rare |= {s for s in xs - qs if is_rare(s)}
        if not rare:   # «Действие происходит в:» — в вопросе нет опорных слов, ищем по вариантам («Москве»)
            rare = {s for s in xs - qs if is_rare(s) or self.df.get(s, 0) <= n * 0.2}
        scored = []
        for _, text, st in self.chunks:
            cq, cx = qs & st, (xs - qs) & st
            if not ((cq | cx) & rare) and len(cq) < 3:
                continue
            scored.append((2 * sum(idf[s] for s in cq) + sum(idf[s] for s in cx), text, st))
        scored.sort(key=lambda x: -x[0])
        best = scored[0][0] if scored else 0
        out, picked = [], []
        for sc, text, st in scored:
            if len(out) >= k or sc < max(6.0, best * 0.6):
                break
            if any(_jacc(st, p) > 0.5 for p in picked):   # почти тот же отрывок — пропускаем
                continue
            out.append(text)
            picked.append(st)
        return out


REF = Reference()


def _passage_relevant(p: str, q: dict) -> bool:
    """Отрывок про этот вопрос: в нём есть один из вариантов или хотя бы 2 ключевых слова вопроса.
    Иначе это случайное совпадение («набрал» про турок вместо «Кокованя набрал камней»)."""
    low = p.lower().replace("ё", "е")
    for o in q.get("options", []):
        ot = o.get("text", "").lower().replace("ё", "е").strip(" .…;,")
        if len(ot) >= 3 and re.search(rf"(?<!\w){re.escape(ot[:max(3, len(ot) - 2)])}", low):
            return True
    # сопоставление / порядок: варианты лежат в строках и элементах — отрывок со словарём, где есть
    # хотя бы два из них («Трубник — мастер…, Ярыжка — чернорабочий»), про этот вопрос
    parts = [r.get("label", "") for r in q.get("rows", [])] + [i.get("text", "") for i in q.get("items", [])]
    parts = [t.lower().replace("ё", "е").strip(" .…;,") for t in parts if t]
    if sum(bool(len(t) >= 3 and re.search(rf"(?<!\w){re.escape(t[:max(3, len(t) - 2)])}", low)) for t in parts) >= 2:
        return True
    key = {s for s in _stems(q.get("text", "")) if s not in _REF_STOP}
    return sum(s in low for s in key) >= 2


def _jacc(a: set, b: set) -> float:
    return len(a & b) / (len(a | b) or 1)


_REF_JUNK_RE = re.compile(r"общественное достояние|ГК РФ|VIAF|GND:|ЭнциклопедииВикипроекты|Викитека|"
                          r"Wikisource|Источник: http|cookie|Все права защищены|©", re.I)
# Вопросы на понимание и анализ текста: тема, идея, смысл, мотивы героя, средства выразительности.
# Прямого ответа в тексте нет — нужны размышления (и поиск готовых разборов).
_LIT_ANALYSIS_RE = re.compile(
    r"\bтем[аеуы]\b|иде[яиюей]\b|смысл|символ|означа|олицетвор|потому что|почему|зачем|по характеру|характер\w*|"
    r"в основе|главн\w* мысл|проблем|отношени\w* автор|автор\w* (использ|прибег|употреб)|жанр|композици|"
    r"средств\w* выразит|при[её]м|троп|эпитет|метафор|сравнени|антитез|гипербол|литот|ирони|сарказм|аллегори|"
    r"синоним|антоним|омоним|фразеолог|инверси|градаци|риторическ|\bявляются\b|использ\w*:?$", re.I)
_TROPE_RE = re.compile(r"эпитет|метафор|сравнени|антитез|гипербол|литот|ирони|аллегори|олицетвор|синоним|антоним|"
                       r"омоним|инверси|градаци|средств\w* выразит|при[её]м|троп", re.I)

_WORK_RE = re.compile(r"(сказк|\bсказ[ау]?\b|\bсказов|рассказ|повест|роман|произведени|стихотворени|поэм|басн|пьес|новелл|"
                      r"книг|балл?ад|былин|легенд|очерк|комеди|трагеди|драм)", re.I)


REF_WORK = ""   # название произведения из заголовка теста — по нему проверяется, тот ли текст скачан


def _is_the_work(text: str, work: str) -> bool:
    """Скачанный текст — это то произведение: его название встречается целиком (не одно слово из него)."""
    w = _norm_ru(work)
    if not w:
        return True
    t = _norm_ru(text[:400000])
    if w in t:
        return True
    words = w.split()   # «Серебряное копытце» ↔ «серебряного копытца»: по основам слов подряд
    if len(words) >= 2:
        pat = r"\b" + r"\w*\s+".join(re.escape(x[:max(3, len(x) - 2)]) for x in words) + r"\w*"
        return bool(re.search(pat, t))
    return False


_TOPIC_JUNK_RE = re.compile(
    r"\b(онлайн|пройти|бесплатно|ответами?|ответы|с ответами|результат\w*|тест\w*|викторин\w*|квиз\w*|"
    r"проверочн\w*|контрольн\w*|работ\w*|итогов\w*|по теме|по предмету|для|по|на|из|и|класс\w*|\d+|"
    # оценки и призывы из заголовков: «Сложный тест…», «Пройдите суперсложные тесты», «Проверь свои знания»
    r"(?:супер)?сложн\w*|легк\w*|прост\w*|интересн\w*|увлекательн\w*|лучш\w*|нов\w*|крут\w*|"
    r"пройд\w*|провер\w*|узна\w*|знани\w*|насколько|хорошо|свои|ли|как|вы|ты|уровн\w*|высок\w*|"
    r"вопрос\w*|сайт\w*|online|test\w*|quiz\w*|pad|"
    # учебная обёртка: «Зачёт по лекциям 3–5», «Итоговая работа, урок 7», «Экзамен, модуль 2»
    r"зач[её]т\w*|экзамен\w*|лекци\w*|урок\w*|заняти\w*|модул\w*|раздел\w*|глав[аы]|параграф\w*|"
    r"семинар\w*|курс\w*|промежуточн\w*|аттестаци\w*|срез\w*|самостоятельн\w*)\b", re.I)


# Слова, которые сами по себе темы не называют: «Большой», «Обо всём понемногу», «Разминка перед».
# Выбрасываем, только если кроме них ничего нет: «Большой взрыв» — тема, «Большой» — нет.
_TOPIC_EMPTY_RE = re.compile(
    r"больш\w*|маленьк\w*|мини|обо|вс[её]м?|всего|понемногу|разн\w*|общ\w*|смешанн\w*|перед|разминк\w*|"
    r"испытани\w*|задани\w*|коротк\w*|быстр\w*|вариант\w*|попытк\w*|част[ьи]|минут\w*|начать|внимательно|читай", re.I)


def test_topic(title: str) -> str:
    """Тема теста из заголовка вкладки: «Тест по химии: оксиды - Онлайн тест | Online Test Pad» → «химии оксиды»."""
    import html as _html
    t = _html.unescape(title or "")
    if re.search(r"learning (?:management )?system|\blms\b|moodle|система (?:дистанционного )?обучения|учебный портал", t, re.I):
        return ""   # «MOSAP Learning System» — название сайта, а не тема
    t = re.split(r"\s[-|—–]\s|\s\|\s", t)[0]                # без «- Онлайн тест | Сайт»
    t = re.sub(r"[«»\"'“”:;,.!?()]", " ", t)
    t = _TOPIC_JUNK_RE.sub(" ", t)
    words = [w for w in t.split() if len(w) >= 3 and re.search(r"[^\W\d_]", w)][:6]
    if all(_TOPIC_EMPTY_RE.fullmatch(w) for w in words):
        return ""   # в запросе такое название только мешает
    return " ".join(words)


def ref_query_from_title(title: str, description: str = "") -> str | None:
    """«Тест по сказке 'Городок в табакерке', Одоевский В. Ф. - Пройти онлайн тест | Online Test Pad»
    → «Одоевский Городок в табакерке читать полный текст»."""
    import html
    import html as _html
    t = _html.unescape(title or "")
    t = re.split(r"\s+[-–—|]\s+(Пройти|Online|Онлайн|онлайн|Тест\b|WebAsk|Яндекс)", t)[0]
    m = re.search(r"[«\"'“„]([^»\"'”“]{3,80})[»\"'”“]", t)
    if not m:
        return None
    work = m.group(1).strip()
    global REF_WORK
    REF_WORK = work
    # автор в любом виде: «Толстой Л. Н.», «Л.Н.Толстой», «Л. Н. Толстой», «А.С. Пушкина»
    author = (re.search(r"([А-ЯЁ][а-яё]{2,})\s+[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.)?", t)
              or re.search(r"(?<![А-Яа-яЁё])[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.\s*)?([А-ЯЁ][а-яё]{2,})", t))
    if not author and not _WORK_RE.search(t):
        return None   # «Тест "Кто ты из Винкс"» — ни жанра, ни автора: не произведение
    if not author and description:   # «Тест по сказу П.П. Бажова 'Серебряное копытце'…» — автор в описании страницы
        d = html.unescape(description)
        author = (re.search(r"(?<![А-Яа-яЁё])[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.\s*)?([А-ЯЁ][а-яё]{2,})", d)
                  or re.search(r"([А-ЯЁ][а-яё]{2,})\s+[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.)?", d))
    author = author.group(1) if author else ""
    author = re.sub(r"(ова|ева|ина|ого|его)$", lambda m: {"ова": "ов", "ева": "ев", "ина": "ин", "ого": "ой", "его": "ий"}[m.group(1)], author)
    return f"{author} {work} читать полный текст".strip()


_SOURCE_LINKS_JS = r"""
() => {
  const out = [];
  for (const a of document.querySelectorAll('#search a[href^="http"], #search-result a[href^="http"], #b_results a[href^="http"]')) {
    const h = a.href;
    if (/google\.|yandex\.|ya\.ru|bing\.|youtube|youtu\.be|vk\.com|ok\.ru|rutube|dzen\.ru|webcache|translate/.test(h)) continue;
    if (!(a.innerText || '').trim()) continue;
    if (!out.includes(h)) out.push(h);
    if (out.length >= 6) break;
  }
  return out;
}
"""

_MAIN_TEXT_JS = r"""
() => {
  let best = document.body, bestLen = 0;
  for (const el of document.querySelectorAll('article, main, [class*=text], [class*=content], [class*=entry], [id*=text], [id*=content], .book, .chapter, body')) {
    const len = (el.innerText || '').length;
    // самый «плотный» текстовый блок: много текста, мало ссылок
    const links = [...el.querySelectorAll('a')].reduce((s, a) => s + (a.innerText || '').length, 0);
    const score = len - 3 * links;
    if (score > bestLen) { best = el; bestLen = score; }
  }
  return (best.innerText || '').slice(0, 300000);
}
"""


# Сборка произведения, разбитого по страницам: оглавление → тома → части → главы (Викитека и др.),
# либо цепочка «Следующая глава →». Страницы скачиваются fetch'ем изнутри вкладки сайта, по 8 параллельно,
# порядок глав сохраняется. Возвращает весь текст.
_CRAWL_JS = r"""
async ([budgetMs, maxChars, maxDepth]) => {
  const t0 = Date.now(), origin = location.origin, start = location.href.split('#')[0];
  const seen = new Set([start]); let total = 0, pages = 0;
  let active = 0; const waiting = [];
  const limit = fn => new Promise(res => {
    const run = async () => { active++; try { res(await fn()); } catch (e) { res(''); }
                              finally { active--; if (waiting.length) waiting.shift()(); } };
    active < 8 ? run() : waiting.push(run);
  });
  const CH = /^(глава|часть|том|книга|эпилог|пролог|chapter|part|book|действие|явление|песнь|раздел|послесловие)\b|^[IVXLC]+\.?$|^\d{1,3}\.?$/i;
  const NEXT = /^(далее|дальше|следующ|вперёд|вперед|next)|[→»]$/i;
  const BAD = /[?&](action|oldid|diff|printable)=|\/(Обсуждение|Служебная|Special|Участник|Категория|Файл|Шаблон|Портал|Викитека|Wikisource|Talk|User|File)[:_]/i;
  const path = u => { try { return decodeURIComponent(new URL(u).pathname).replace(/\/$/, ''); } catch (e) { return ''; } };
  const links = (doc, base) => {
    const kids = [], bp = path(base); let next = null;
    // книга «/text/69/index.html» — главы в папке «/text/69/»; книга «/fiction/slug» — главы под «/fiction/slug/»
    const home = /\.[a-z]{2,5}$/i.test(bp) ? bp.replace(/\/[^\/]*$/, '') : bp;
    for (const a of doc.querySelectorAll('a[href]')) {
      let u; try { u = new URL(a.getAttribute('href'), base); } catch (e) { continue; }
      u.hash = ''; const h = u.href;
      if (u.origin !== origin || h === base || BAD.test(decodeURIComponent(h))) continue;
      const txt = (a.textContent || '').trim();
      if (!next && NEXT.test(txt) && txt.length < 40 && !seen.has(h)) next = h;
      if (seen.has(h)) continue;
      if (path(h).startsWith(bp + '/') || (CH.test(txt) && txt.length < 60 && path(h).startsWith(home + '/'))) {
        seen.add(h); kids.push(h);
      }
    }
    return {kids, next};
  };
  const mainText = doc => {
    const root = doc.querySelector('#mw-content-text .mw-parser-output, article, .chapter, .book, main, #content') || doc.body;
    if (!root) return '';
    root.querySelectorAll('script,style,nav,header,footer,.navbox,.mw-editsection,.ws-noexport,.reference,sup,form')
        .forEach(e => e.remove());
    return (root.textContent || '').replace(/[ \t\u00a0]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
  };
  const get = url => limit(async () => {
    if (Date.now() - t0 > budgetMs || total > maxChars) return '';
    const r = await fetch(url, {credentials: 'omit'}); return r.ok ? await r.text() : '';
  });
  const crawl = async (url, depth, html, chain) => {
    if (Date.now() - t0 > budgetMs || total > maxChars) return '';
    html = html || await get(url);
    if (!html) return '';
    pages++;
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const {kids, next} = depth < maxDepth ? links(doc, url) : {kids: [], next: null};
    let own = mainText(doc);
    if (own.length > 150000) { total += own.length; return own; }   // вся книга на одной странице
    if (kids.length >= 3 && own.length < 20000) own = '';   // оглавление — сам список глав не нужен
    total += own.length;
    if (kids.length >= 3) {
      const sub = await Promise.all(kids.slice(0, 800).map(k => crawl(k, depth + 1, null, 0)));
      return [own, ...sub].filter(Boolean).join('\n');
    }
    if (next && chain < 400 && own.length > 1500) {            // цепочка «следующая глава»
      seen.add(next);
      const rest = await crawl(next, depth, null, chain + 1);
      return [own, rest].filter(Boolean).join('\n');
    }
    return own;
  };
  const text = await crawl(start, 0, document.documentElement.outerHTML, 0);
  return {text: text.slice(0, maxChars), pages, seconds: Math.round((Date.now() - t0) / 1000)};
}
"""


async def page_description(ws_url: str, target_id: str) -> str:
    """meta description вкладки с тестом — там часто автор произведения («…по сказу П.П. Бажова…»)."""
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(ws_url)
            try:
                page = await _wait_page_by_target(browser, target_id, 5)
                if page is None:
                    return ""
                return await asyncio.wait_for(page.evaluate(
                    "() => { const m = document.querySelector('meta[name=description],meta[property=\"og:description\"]');"
                    " return (m && m.content || '') + ' ' + ((document.querySelector('h1') || {}).innerText || ''); }"), 5)
            finally:
                await browser.close()
    except Exception:
        return ""


async def fetch_reference(ws_url: str, query: str, keywords: list[str]) -> list[tuple[str, str]]:
    """Ищет текст по запросу в фоновых вкладках и читает 1–2 самых подходящих страницы."""
    from urllib.parse import quote_plus, unquote
    found: list[tuple[str, str]] = []
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(ws_url)
        try:
            cdp = await browser.new_browser_cdp_session()

            async def open_read(url: str, js: str, wait_sel: str | None = None, arg=None, limit: float = 10):
                tid = (await cdp.send("Target.createTarget", {"url": url, "background": True}))["targetId"]
                try:
                    page = await _wait_page_by_target(browser, tid, 12)
                    if page is None:
                        return None
                    if wait_sel:
                        try:
                            await page.wait_for_selector(wait_sel, timeout=6000)
                        except Exception:
                            pass
                    else:
                        await asyncio.sleep(1.0)
                    return await asyncio.wait_for(page.evaluate(js, arg) if arg is not None else page.evaluate(js), limit)
                finally:
                    try:
                        await cdp.send("Target.closeTarget", {"targetId": tid})
                    except Exception:
                        pass

            links: list[str] = []
            work = REF_WORK

            async def read_links(urls):
                urls = list(urls)[:4]
                i = 0
                while i < len(urls) and i < 5:
                    url = urls[i]
                    i += 1
                    try:
                        res = await open_read(url, _CRAWL_JS, arg=[REF_CRAWL_SECONDS * 1000, REF_MAX_CHARS, 4],
                                              limit=REF_CRAWL_SECONDS + 20)
                        text = (res or {}).get("text") or ""
                        if len(text) < 2000:
                            text = await open_read(url, _MAIN_TEXT_JS) or ""
                    except Exception:
                        try:
                            text = await open_read(url, _MAIN_TEXT_JS) or ""
                        except Exception as e:
                            print(f"  📖 {url[:80]}: не открылась ({type(e).__name__})")
                            continue
                    low = text.lower()
                    why = ("мало текста" if len(text) < 2000 else "капча" if _CAPTCHA_RE.search(text[:2000])
                           else "нет слов из названия" if kw and sum(k in low for k in kw) < max(1, len(kw) // 2) else "")
                    if why == "мало текста" and "wikisource.org/wiki/" in url and kw:
                        # страница неоднозначности: «Название (Автор)» — берём ссылку с фамилией автора
                        try:
                            alts = await open_read(url, "() => [...document.querySelectorAll('#mw-content-text a[href*=\"/wiki/\"]')]"
                                                        ".map(a => [a.href, (a.title || a.textContent || '')])") or []
                        except Exception:
                            alts = []
                        title = unquote(url.rsplit("/wiki/", 1)[-1]).replace("_", " ").lower()
                        alt = next((h for h, t in alts if t.lower().startswith(title + " (")
                                    and any(k in t.lower() for k in kw)), None)
                        if alt and alt not in urls:
                            print(f"  📖 Викитека: страница-развилка — перехожу на «{unquote(alt.rsplit('/wiki/', 1)[-1])[:60]}»")
                            urls.insert(urls.index(url) + 1, alt)
                            continue
                    if why:
                        print(f"  📖 {url[:80]}: {why} — пропускаю")
                        continue
                    if not _is_the_work(text, work):
                        print(f"  📖 {url[:80]}: это другое произведение (нет названия «{work}») — пропускаю")
                        continue
                    if (res or {}).get("pages", 0) > 1:
                        print(f"  📚 собрал по главам: {res['pages']} стр., {len(text)} символов за {res['seconds']} с")
                    found.append((url, text))
                    if sum(len(t) for _, t in found) > 40_000 or len(found) >= 2:
                        return

            kw = [k.lower()[:5] for k in keywords if len(k) >= 4]
            # Сначала Викитека: полные тексты классики, без капчи и рекламы
            try:
                ws_q = query.replace("читать полный текст", "").strip()
                links = await open_read(
                    "https://ru.wikisource.org/w/index.php?ns0=1&search=" + quote_plus(ws_q),
                    "() => [...document.querySelectorAll('.mw-search-result-heading a')].slice(0, 1).map(a => a.href)"
                    " .concat(document.querySelector('#firstHeading') && !/search/i.test(location.href) ? [location.href] : [])",
                    ".mw-search-results, #mw-content-text") or []
            except Exception:
                links = []
            if links:
                await read_links(links)
            base = query.replace("читать полный текст", "").strip()
            seen: set[str] = set(links)
            for q2 in (query, f"{base} текст онлайн"):
                for engine, url_tpl, selector in SEARCH_ENGINES:
                    if found:
                        break
                    try:
                        links = await open_read(url_tpl.format(q=quote_plus(q2)), _SOURCE_LINKS_JS, selector) or []
                    except Exception:
                        links = []
                    links = [u for u in links if u not in seen]
                    seen.update(links)
                    print(f"  🔎 {engine}: «{q2}» — ссылок: {len(links)}")
                    if links:
                        await read_links(links)
                if found:
                    break
        finally:
            await browser.close()
    return found
