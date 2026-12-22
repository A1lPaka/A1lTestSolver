import asyncio
import base64
import json
import logging
import os
import re
import sys
import time
import urllib.request

from playwright.async_api import async_playwright
from pydantic import BaseModel, ConfigDict, Field
# Нужен browser-use 0.x (проверено на 0.13.14). В 1.0 убраны BrowserProfile и ChatOllama:
#   pip install "browser-use<1"
from browser_use import ActionResult, Agent, Browser, BrowserProfile, ChatOllama, Tools
from browser_use.browser.events import SwitchTabEvent
from browser_use.llm.messages import ContentPartImageParam, ContentPartTextParam, ImageURL, UserMessage
from browser_use.dom.serializer.serializer import DOMTreeSerializer
from browser_use.dom.views import NodeType, SimplifiedNode


def _is_single_visible_char(dom_node) -> bool:
    text = (dom_node.node_value or "").strip()
    return len(text) == 1 and bool(dom_node.snapshot_node) and bool(dom_node.is_visible)


def _patch_single_char_text() -> None:
    """browser-use выбрасывает из списка элементов текст длиной в 1 символ (len > 1,
    в двух местах: при построении дерева и при выводе). Из-за этого варианты ответа
    «8», «9», «А», «Б» приходят модели без надписей, и она кликает наугад.
    Возвращаем такой текст, всё остальное — как в оригинале."""
    original = DOMTreeSerializer.serialize_tree
    if getattr(original, "_single_char_patch", False):
        return

    original_create = DOMTreeSerializer._create_simplified_tree

    def _create_simplified_tree(self, node, depth=0):
        if node.node_type == NodeType.TEXT_NODE and _is_single_visible_char(node):
            return SimplifiedNode(original_node=node, children=[])
        return original_create(self, node, depth)

    DOMTreeSerializer._create_simplified_tree = _create_simplified_tree

    def serialize_tree(node, include_attributes, depth=0):
        on = getattr(node, "original_node", None)
        if (
            on is not None
            and on.node_type == NodeType.TEXT_NODE
            and not getattr(node, "excluded_by_parent", False)
        ):
            if _is_single_visible_char(on) and not getattr(node, "ignored_by_paint_order", False):
                return depth * "\t" + on.node_value.strip()
        return original(node, include_attributes, depth)

    serialize_tree._single_char_patch = True
    DOMTreeSerializer.serialize_tree = staticmethod(serialize_tree)


_patch_single_char_text()

os.environ["ANONYMIZED_TELEMETRY"] = "false"
logging.basicConfig(level=logging.INFO)

# ---------- Настройки ----------
PORT = 9223
# Модель выбирается в start_agent.bat при запуске (переменная AGENT_MODEL); по умолчанию — эта
MODEL = os.environ.get("AGENT_MODEL", "").strip() or "gemma4:12b"
# Окно контекста (токены). Страница теста растёт с каждым вопросом: при 16k к концу теста
# список элементов перестаёт помещаться, и модель «не видит» текст вариантов.
# Если Ollama начнёт выгружать модель в ОЗУ (сильно медленнее) — уменьшите до 24576.
NUM_CTX = 32768
# Размышления: перед ответом модель «думает» (решает задачу по шагам), потом выдаёт действие.
# Точнее на задачах, но шаг дольше (примерно 15–60 сек вместо 5–10).
#   "auto" — скрипт решает сам на каждом шаге: думать на задачах, расчётах, логике и после
#            ошибки; не думать на навигации («Начать», ожидание), тестах-личностях и простых вопросах
#   True   — думать всегда (медленно)        False — никогда (быстро)
# Для gpt-oss выключить нельзя: ставьте "low" / "medium" / "high".
THINK = "auto"
if MODEL.startswith("gpt-oss") and THINK in ("auto", True, False):
    THINK = "medium"   # gpt-oss не умеет «без размышлений» — только уровень
# Размышления расходуют тот же лимит, что и ответ: при маленьком лимите модель думает,
# упирается в него и отдаёт обрезанный JSON. Поэтому на шагах с размышлениями лимит больше.
NUM_PREDICT_THINK = 8192      # токенов на шаге С размышлениями (размышления + ответ)
NUM_PREDICT = 1024            # на шагах без размышлений
LLM_TIMEOUT_THINK = 480       # сек на ответ модели на шаге С размышлениями
LLM_TIMEOUT = 90              # сек на шаге без размышлений
LOG_THINKING_CHARS = 600      # сколько последних символов размышлений показывать в логе (0 — не показывать)
MAX_MATERIALS_CHARS = 2500    # сколько конспекта вклеивать в задание целиком (остальное — отрывками к вопросам)
# Справочный текст: конспекты из вкладок + текст произведения, который скрипт сам находит по названию
# теста («Тест по сказке „Городок в табакерке“» → полный текст сказки). К каждому вопросу модель
# получает 2–3 самых подходящих отрывка — не нужно держать в голове всю книгу.
WHOLE_NOTES_CHARS = 16000     # конспекты короче этого модель получает ЦЕЛИКОМ (~8 страниц): ничего не теряется
REF_AUTO = True               # искать текст произведения / параграфа по названию теста
REF_MAX_CHARS = 4_000_000     # сколько текста хранить (≈ «Война и мир» целиком; модели идут только отрывки)
REF_CRAWL_SECONDS = 75        # сколько времени собирать роман по главам
REF_PASSAGES = 3              # отрывков на вопрос
REF_PASSAGE_CHARS = 500       # длина отрывка
# Данные для форм регистрации («Фамилия, Имя», «Школа, класс»). Пусто — модель впишет условные.
REG_NAME = ""
REG_SCHOOL = ""
MAX_STEPS = 500             # вопрос на знание = 2–3 шага (поиск + ответ): тест на 100 вопросов ≈ 250–300 шагов
REPORT_FILE = "report.txt"
LOG_DIR = "logs"              # полный лог каждого запуска: logs/run_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.log
# Журнал всех прогонов: дата, название и ССЫЛКА на тест, результат. Открывается в Excel.
HISTORY_FILE = "tests_history.csv"

# ---------- Механика тестов ----------
MAX_SHOWN_QUESTIONS = 5       # сколько неотвеченных вопросов показывать модели за шаг (тесты «всё на одной странице»)
AUTO_ADVANCE_WAIT = 1.5       # сек: после ответа ждём, не перелистнётся ли вопрос сам; если нет — жмём «Далее»
NEXT_QUESTION_WAIT = 8.0      # сек: сколько ждать, пока сайт дорисует следующий вопрос
# Финальную кнопку («Завершить» / «Отправить» / «Узнать результат») агент НЕ нажимает:
# останавливается, чтобы вы проверили ответы. True — нажимать самому.
PRESS_FINAL_BUTTON = False
# Скриншот страницы — только когда модель сама его попросит (необычная механика).
# Нужна модель с поддержкой картинок (gemma4 умеет; проверка: ollama show gemma4:12b → vision).
VISION_ON_DEMAND = True

# Режим «в образе» (agent_persona.py): на тесты-личности отвечает не наугад, а обдуманно.
# AGENT_PERSONA: пусто — режим выключен (обычные агенты); «standard» — своя личность модели, без преднастроек;
# любой другой текст — архетип, который пользователь ввёл в батнике («пират на пенсии», «кот», …).
PERSONA = os.environ.get("AGENT_PERSONA", "").strip()
_PERSONA_STD = PERSONA.lower() in ("standard", "стандарт", "1")
# Варианты-картинки без подписи (портреты, схемы): скрипт сам делает снимок вопроса с номерами
# вариантов и прикладывает его к шагу. Модель должна уметь читать картинки (gemma3/gemma4 умеют).
IMAGE_OPTIONS = True
# Поиск по картинке (Яндекс) для вариантов-картинок без подписи: каждая картинка подписывается
# тем, что нашёл Яндекс («Никита Хрущёв»). Только для вопросов на знание, с кэшем и лимитом.
IMAGE_SEARCH = True
IMAGE_SEARCH_URL = "https://yandex.ru/images/search?rpt=imageview&url={url}"
MAX_IMAGE_SEARCHES = 30       # картинок за тест
IMAGE_SEARCH_PARALLEL = 3     # сколько картинок искать одновременно
IMAGE_SEARCH_TIMEOUT = 15     # сек на одну картинку

_FINAL_INSTRUCTION = (
    "нажми её через click, затем вызови finish_test." if PRESS_FINAL_BUTTON
    else "НЕ нажимай её, вызови finish_test."
)

# ---------- Поиск в интернете (только когда модель не уверена) ----------
SEARCH_ENABLED = True
MAX_SEARCHES_PER_TEST = 200   # общий лимит на тест (по поиску на каждый вопрос на знание)
# Проверять поиском КАЖДЫЙ вопрос на знание (кроме расчётов и опросов), даже если модель «уверена».
# Gemma 12B часто уверенно ошибается в фактах — поиск + сверка вариантов с выдачей заметно поднимает
# процент правильных. Цена — ~4–6 сек на вопрос. False — проверять только «опасные» вопросы.
VERIFY_ALL_KNOWLEDGE = True
# Вопросы, где Gemma часто уверенно ошибается (ударения «тОрта / тортА», «как правильно пишется»),
# скрипт сначала проверяет поиском — даже если модель «уверена». Каждая проверка ~3–6 сек.
VERIFY_BY_SEARCH = True
SEARCH_RESULT_CHARS = 2200    # сколько текста выдачи отдаём модели
# Поиск идёт в ВАШЕМ Chrome в фоновой вкладке (без капчи, как у обычного пользователя).
# Порядок = приоритет: всегда сначала Яндекс. Если капча или пустая выдача — следующий.
SEARCH_ENGINES = [   # по порядку: если поисковик не дал выдачу (капча/пусто) — следующий
    ("Google", "https://www.google.com/search?hl=ru&q={q}", "#search"),
    ("Яндекс", "https://ya.ru/search/?text={q}", "#search-result"),
    ("Bing", "https://www.bing.com/search?setlang=ru&q={q}", "#b_results"),
]

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # в обход прокси


def _cdp_get(path: str, port: int = PORT):
    with _opener.open(f"http://127.0.0.1:{port}{path}", timeout=3) as resp:
        body = resp.read().decode("utf-8")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body


def get_tabs_info(port: int = PORT) -> tuple[str, list[dict]]:
    """WebSocket-адрес браузера и список обычных вкладок (с их targetId)."""
    ws_url = _cdp_get("/json/version", port)["webSocketDebuggerUrl"]
    pages = [
        t for t in _cdp_get("/json", port)
        if t.get("type") == "page"
        and not t.get("url", "").startswith(("devtools://", "chrome-extension://"))
    ]
    return ws_url, pages


def activate_tab(target_id: str, port: int = PORT) -> None:
    """Выводит вкладку на передний план по её targetId (без Playwright)."""
    _cdp_get(f"/json/activate/{target_id}", port)


_TEXT_JS = "() => (document.body ? document.body.innerText : '')"
# Текст страницы ВМЕСТЕ с веб-компонентами (shadow DOM): onlinetestpad рисует итог в <otp-test-result>,
# и обычный body.innerText его не содержит — видно только меню и подвал сайта.
_DEEP_TEXT_JS = """(limit) => {
  let t = document.body ? (document.body.innerText || '') : '';
  const walk = (root, depth) => {
    if (depth > 4) return;
    for (const e of root.querySelectorAll('*')) {
      if (!e.shadowRoot) continue;
      for (const c of e.shadowRoot.children)
        if (c.tagName !== 'STYLE' && c.tagName !== 'SCRIPT') t += '\\n' + (c.innerText || c.textContent || '');
      walk(e.shadowRoot, depth + 1);
    }
  };
  try { walk(document, 0); } catch (e) {}
  return t.slice(0, limit);
}"""
# То же, но весь текст веб-компонентов, включая скрытые вкладки («Показать мои ответы» с «Баллов: 1 из 1»):
# процент итога сайт может рисовать картинкой, а разбор по вопросам лежит в скрытой вкладке.
_DEEP_ALLTEXT_JS = """(limit) => {
  let t = '';
  const walk = (root, depth) => {
    if (depth > 4) return;
    for (const e of root.querySelectorAll('*')) {
      if (!e.shadowRoot) continue;
      const w = document.createTreeWalker(e.shadowRoot, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = w.nextNode())) {
        const p = n.parentElement;
        if (p && (p.tagName === 'STYLE' || p.tagName === 'SCRIPT')) continue;
        const s = n.textContent.trim();
        if (s) t += s + '\\n';
      }
      walk(e.shadowRoot, depth + 1);
    }
  };
  try { walk(document, 0); } catch (e) {}
  return t.slice(0, limit);
}"""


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


async def extract_materials(ws_url: str, target_ids: list[str]) -> str:
    """Читает текст вкладок (включая iframe), сопоставляя их по targetId, а не по порядку."""
    if not target_ids:
        return ""

    texts: dict[str, tuple[str, str]] = {}
    pdfs: set[str] = set()   # о пустых PDF предупреждение уже напечатано при чтении
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(ws_url)
        try:
            wanted = set(target_ids)
            for ctx in browser.contexts:
                for page in ctx.pages:
                    session = await ctx.new_cdp_session(page)
                    try:
                        info = await session.send("Target.getTargetInfo")
                    finally:
                        await session.detach()
                    tid = info["targetInfo"]["targetId"]
                    if tid not in wanted:
                        continue

                    pdf = await _read_pdf_tab(ctx, page)
                    if pdf is None:
                        pdf = await _read_embedded_pdf(page)   # без меню и подвала сайта
                    if pdf is not None:
                        texts[tid] = (_tab_name(await page.title(), page.url), pdf)
                        pdfs.add(tid)
                        continue
                    parts = []
                    for frame in page.frames:  # главный фрейм идёт первым
                        try:
                            t = (await frame.evaluate(_TEXT_JS)).strip()
                        except Exception:
                            continue
                        if t:
                            parts.append(t)
                    texts[tid] = (await page.title(), "\n".join(parts))
        finally:
            await browser.close()  # для connect_over_cdp это только отключение, Chrome не закрывается

    # Делим общий лимит поровну между найденными вкладками
    found = [tid for tid in target_ids if tid in texts]
    if not found:
        return ""
    for tid in found:
        if tid not in pdfs and len(texts[tid][1].strip()) < 300:
            print(f"  ⚠️ «{texts[tid][0]}»: текста во вкладке почти нет, как конспект она не поможет.")
    found = [tid for tid in found if texts[tid][1].strip()]
    if not found:
        return ""
    for tid in found:   # целиком — в справочный текст: к вопросам пойдут подходящие отрывки
        REF.add(texts[tid][0], texts[tid][1])
    total = sum(len(" ".join(texts[tid][1].split())) for tid in found)
    DRIVER.notes_whole = total <= WHOLE_NOTES_CHARS
    if DRIVER.notes_whole:
        print(f"  📒 Конспект короткий ({total} симв.) — модель получит его целиком.")
    per_tab = WHOLE_NOTES_CHARS if DRIVER.notes_whole else MAX_MATERIALS_CHARS // len(found)
    blocks = []
    for tid in found:
        title, text = texts[tid]
        text = " ".join(text.split())  # схлопываем пробелы/переносы — экономия токенов
        if len(text) > per_tab:
            cut = text.rfind(" ", 0, per_tab)
            text = text[: cut if cut > 0 else per_tab] + " …"
        blocks.append(f"--- МАТЕРИАЛ ({title}) ---\n{text}")
    return "\n\n".join(blocks)


def ask_tabs(pages: list[dict]) -> tuple[int, list[int]] | None:
    """Интерактивный выбор вкладки с тестом и вкладок с материалами."""
    n = len(pages)
    raw = input("\nВведите номер вкладки с тестом (1, 2, 3...) и нажмите Enter: ").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= n):
        print("Неверный номер вкладки. Завершение работы.")
        return None
    test_idx = int(raw)

    extra: list[int] = []
    print("\nДобавьте номера вкладок с конспектами/глоссариями (или нажмите Enter для старта):")
    while True:
        raw = input(f"Номер вкладки с материалом #{len(extra) + 1} (или Enter для старта): ").strip()
        if not raw:
            break
        if not (raw.isdigit() and 1 <= int(raw) <= n):
            print(f"Введите число от 1 до {n}.")
        elif int(raw) == test_idx:
            print("Это вкладка с тестом — её нельзя добавить как материал.")
        elif int(raw) in extra:
            print("Эта вкладка уже добавлена.")
        else:
            extra.append(int(raw))
    return test_idx, extra


def build_task(test_page: dict, materials: str) -> str:
    final_rule = (
        "нажми её через click (index и text), затем вызови finish_test." if PRESS_FINAL_BUTTON
        else "НЕ нажимай её, а вызови finish_test (у него нет параметров)."
    )
    rules = (
        f"Ты решаешь тест на текущей вкладке «{test_page.get('title', '')}». Вкладки не переключай.\n"
        "Каждый шаг в конце ты получаешь блок «ВОПРОСЫ НА СТРАНИЦЕ»: скрипт сам находит вопросы, "
        "их тип и варианты (В1, В2, ...).\n"
        "Правила:\n"
        "1. Отвечай действием answer(question=N, values=[...]), где N — номер из блока:\n"
        "   • один ответ: values=['точный текст варианта'];\n"
        "   • несколько ответов: values=['вариант 1', 'вариант 2'] — сразу ВСЕ верные;\n"
        "   • ввод ответа: values=['42'] — только сам ответ (число, слово, фраза), без пояснений; "
        "несколько полей — значения по порядку полей;\n"
        "   • выбор из списка: values=['текст пункта'];\n"
        "   • сопоставление: values=['левое → правое', ...] — пары для ВСЕХ строк;\n"
        "   • порядок: values=[ВСЕ элементы в правильном порядке].\n"
        "   Копируй текст вариантов ТОЧНО, с теми же заглавными буквами (звОнит и звонИт — разные варианты).\n"
        "2. Кнопки «Далее» / «Ответить» нажимает скрипт сам после ответа. Сам нажимай их, только если скрипт "
        "написал, что не смог.\n"
        "3. Если в блоке несколько вопросов — за один шаг дай answer на каждый из них по порядку.\n"
        "4. В memory КОРОТКО для каждого вопроса: «ВN: ПРАВИЛО/ФАКТ: <на чём основан ответ>. ОТВЕТ: '<текст>'». "
        "Сначала вспомни правило или факт, потом выбирай. Пример: "
        "'В1: ФАКТ: вода кипит при 100 °C при нормальном давлении. ОТВЕТ: '100''.\n"
        "5. Тесты бывают любые — от высшей математики до «кто ты из Винкс»:\n"
        "   • задачи и вычисления — решай сам по шагам, расчёт коротко в memory; в поиске не ищи;\n"
        "   • вопросы на знание (факты, даты, термины, правила) — если не можешь уверенно назвать факт или "
        "правило, сначала web_search (суть вопроса + варианты), потом answer по результатам;\n"
        + ("   • вопросы о тебе (тесты-личности, опросы, анкеты: «какой твой любимый…», «что ты выберешь…») — "
           + ("отвечай за СЕБЯ — своей собственной личностью, как если бы у тебя были вкусы и характер. "
              "Правильного ответа нет и поиск не нужен, но выбирай НЕ наугад: подумай, что тебе на самом деле ближе, "
              "и держи характер одинаковым во всех вопросах "
              if _PERSONA_STD else
              f"ты отвечаешь В ОБРАЗЕ персонажа: {PERSONA}. Правильного ответа нет и поиск не нужен, но выбирай "
              "НЕ наугад: подумай, что ответил бы именно этот персонаж, и держи характер одинаковым во всех вопросах ")
           + 
           "(ответы не обязаны быть одинаковыми — «Да» подряд выглядит как бот). В memory: "
           "«ВN: В ОБРАЗЕ: <короткая мысль, можно с юмором>. ОТВЕТ: '<текст>'».\n"
           if PERSONA else
           "   • вопросы о тебе (тесты-личности, опросы: «какой твой любимый…», «что ты выберешь…») — "
           "правильного ответа нет: выбери любой подходящий вариант сразу, без поиска.\n") +
        "6. Кнопку «Начать» и всё, чего нет в блоке вопросов, — через click: передавай index И text элемента "
        "из списка элементов. Если индекс не совпадёт с текстом, клик не выполнится. Если на странице "
        "необычное задание, которого нет в блоке, — "
        + ("screenshot, затем " if VISION_ON_DEMAND else "")
        + "click / input / select_dropdown / drag_and_drop по индексам.\n"
        + (f"   Форму регистрации (имя, фамилия, школа, класс) заполни так: имя — «{REG_NAME}»"
           + (f", школа/класс — «{REG_SCHOOL}»" if REG_SCHOOL else "") + ".\n" if REG_NAME else "")
        +
        "7. Когда скрипт написал, что все вопросы отвечены, и видна финальная кнопка (Завершить / Отправить / "
        "Узнать результат) — " + final_rule + " Если вопросов в блоке нет, но тест не закончен — wait.\n"
        "8. memory пиши по-русски и коротко: одна строка на вопрос, без рассуждений о работе скрипта "
        "и без фраз вроде «Следующий шаг — отправить ответ»."
    )
    if materials and DRIVER.notes_whole:
        return (f"{rules}\n\nНиже ВЕСЬ конспект. Если вопрос по его теме, отвечай ПО НЕМУ, даже если в жизни иначе: сначала "
                f"найди в нём нужное место (слова могут быть другими), даты и числа бери оттуда. web_search — только если "
                f"темы вопроса в конспекте действительно нет.\n{materials}")
    if materials:
        return f"{rules}\n\nИспользуй эти материалы для ответов:\n{materials}"
    return rules


def build_report(history, answers_log: list[dict] | None = None) -> tuple[str, str]:
    """(короткий отчёт по вопросам — в консоль, полный — в файл)."""
    names = {"single": "один", "multi": "несколько", "text": "ввод", "select": "список",
             "match": "сопост.", "order": "порядок", "match_drag": "сопост.", "pairs": "пары"}
    rows = []
    for i, e in enumerate(answers_log or [], start=1):
        flags = []
        if e["searched"]:
            flags.append("искал в интернете")
        if "сам" in e["nav"]:
            flags.append("автопереход")
        elif "нажал" in e["nav"]:
            flags.append("нажата «Далее»")
        q = e["question"].lstrip("…")
        q = _short(q)
        rows.append(f"{i:>2}. [{names.get(e['type'], e['type'])}] {q}\n    ОТВЕТ: {' | '.join(e['answer'])}"
                    + (f"   ({', '.join(flags)})" if flags else ""))
    steps = []
    if history is not None:
        steps = [
            f"Шаг {i}: {mem}"
            for i, thought in enumerate(history.model_thoughts(), start=1)
            if (mem := getattr(thought, "memory", None))
        ]
        final = history.final_result()
        if final:
            rows.append(f"Итог: {final}")
    short = "\n".join(rows) or "Ответов нет."
    full = short + ("\n\n===== ХОД РЕШЕНИЯ ПО ШАГАМ =====\n\n" + "\n\n".join(steps) if steps else "")
    return short, full


# Действия, которые агенту не нужны. Меньше действий — короче схема в промпте и меньше ошибок.
# ВАЖНО: Agent(exclude_actions=...) молча игнорируется, исключать нужно через Tools.
EXCLUDED_ACTIONS = [
    "search", "navigate", "go_back", "switch", "close",
    "extract", "evaluate", "save_as_pdf", "search_page", "find_elements",
    "read_file", "write_file", "replace_file", "upload_file",
] + ([] if VISION_ON_DEMAND else ["screenshot"])


class AnswerAction(BaseModel):
    question: int = Field(ge=1, description="Question number N from the block 'ВОПРОСЫ НА СТРАНИЦЕ' (В1 → 1)")
    values: list[str] = Field(
        min_length=1,
        description="One choice: ['exact option text']. Several: all correct options. Text input: ['answer']. "
                    "Matching: ['left → right', ...]. Order: all items in the correct order.",
    )


class DragAction(BaseModel):
    from_index: int = Field(ge=1, description="Index of the element to drag")
    from_text: str = Field(description="Exact visible text of the dragged element")
    to_index: int = Field(ge=1, description="Index of the place to drop it on")
    to_text: str = Field(description="Exact visible text of the drop place ('' if it is empty)")


class VerifiedClickAction(BaseModel):
    model_config = ConfigDict(title="ClickElementAction")
    index: int = Field(ge=1, description="Element index from browser_state")
    text: str = Field(description="Exact visible text of this element from browser_state, e.g. '6,15' or 'Далее'")


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace("ё", "е").split())


def _node_texts(node) -> list[str]:
    texts = {_norm(node.get_all_children_text())}
    try:
        texts.add(_norm(node.get_meaningful_text_for_llm()))
    except Exception:
        pass
    return [t for t in texts if t]


# Граница «слова» для чисел и дробей: «6,15» не совпадёт с «16,15», «8» — с «48», «5» — с «5/6»
_EDGE = r"[\w,./]"


def _text_matches(expected: str, node) -> bool:
    e = _norm(expected)
    if not e:
        return False
    for t in _node_texts(node):
        if t == e:
            return True
        # «Начать» ↔ «Начать Enter», «26» ↔ «26 см» — совпадение целым словом в любую сторону
        for a, b in ((e, t), (t, e)):
            if re.search(rf"(?<!{_EDGE}){re.escape(a)}(?!{_EDGE})", b):
                return True
    return False


class WebSearchAction(BaseModel):
    query: str = Field(description="Short search query: essence of the question + answer options")


SEARCH_STATE = {"total": 0, "since_answer": 0}

_CAPTCHA_RE = re.compile(r"captcha|unusual traffic|не робот|подозрительн\w+ трафик|are you a robot", re.I)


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


# ---------- Справочный текст (конспекты, текст произведения) ----------
_REF_STOP = {"котор", "когда", "чтобы", "такой", "этого", "этому", "этой", "только", "очень", "потом", "сказа",
             "говор", "тольк", "всего", "своей", "своих", "перед", "после", "между", "через", "более", "можно",
             "нужно", "какой", "какие", "каких", "каком", "какая", "почем", "зачем", "назов", "выбер", "укажи",
             "ответ", "вопро", "верны", "прави", "дейст", "проис", "произ", "автор", "герой", "героя", "геро",
             "главн", "текст", "повес", "расск", "сказк", "роман", "глава", "назва", "описа", "испол", "фразе",
             "предл", "слова", "являе", "какую", "какое", "каким", "каков", "чтобы", "этому", "почем"}


def _stems(text: str) -> list[str]:
    return [w[:5] for w in re.findall(r"[а-яёa-z]{4,}", text.lower().replace("ё", "е")) if w[:5] not in _REF_STOP]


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


def _norm_ru(s: str) -> str:
    return " ".join(re.sub(r"[^а-яёa-z0-9 ]", " ", (s or "").lower().replace("ё", "е")).split())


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


def _looks_relevant(query: str, text: str) -> bool:
    """Хотя бы одно значимое слово запроса (по основе из 5 букв) есть в выдаче."""
    low = text.lower()
    stems = {w[:5] for w in re.findall(r"\w{5,}", query.lower())}
    return not stems or any(s in low for s in stems)


async def _wait_page_by_target(browser, target_id: str, timeout: float = 8.0):
    """Находит playwright-страницу для вкладки с данным targetId (она появляется не мгновенно)."""
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        for ctx in browser.contexts:
            for page in list(ctx.pages):
                try:
                    s = await ctx.new_cdp_session(page)
                    try:
                        tid = (await s.send("Target.getTargetInfo"))["targetInfo"]["targetId"]
                    finally:
                        await s.detach()
                except Exception:
                    continue  # вкладка закрылась, пока мы её перебирали
                if tid == target_id:
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=max(1, deadline - time.perf_counter()) * 1000)
                    except Exception:
                        pass
                    return page
        await asyncio.sleep(0.2)
    return None


# ---------- Распознавание вопросов на странице (делает код, а не модель) ----------
# JS запускается в каждом фрейме вкладки с тестом. Находит вопросы, определяет их тип,
# помечает нужные элементы атрибутом data-qa и возвращает описание.
_ANALYZE_JS = r"""
(prefix) => {
  const NAV_RE = new RegExp('^(далее|дальше|вперед|вперёд|следующ|ответить|подтверд|продолж|принять|проверить$|next|continue'
    // «К следующим заданиям», «На вторую страницу», «Ещё задание», «Вторая таблица», «Вопросы дальше»
    + '|к следующ|на (следующ|втор|трет)\\S* (страниц|лист)|(ещё|еще|втор\\S*|трет\\S*) (задани|вопрос|таблиц|страниц|лист|част)|вопросы дальше)', 'i');
  const ANSWER_BTN_RE = /^(отправить|подтвердить|принять|сохранить) ответ$/i;
  const FINAL_RE = /^(заверш|закончить|отправ|узнать результат|показать результат|результат\w*\s*$|сдать|finish|submit)/i;
  // текст кнопки — короткий; длинный вариант ответа может начинаться так же («Результат был неопределённым»)
  const btnText = (re, t) => re.test(t) && t.split(/\s+/).length <= 3;
  const SKIP_RE = /^(начать|приступить|назад|пропустить|вернуться|start|back|skip)/i;
  const MULTI_RE = /несколько (вариант|ответ|правильн|верн)|все правильн|все верн|выберите все|отметьте все|укажите все|multiple|all that apply|правильные ответы|за исключением (двух|трёх|трех|нескольких)|(выделите|выберите|отметьте|укажите|найдите|зачеркните|подчеркните) (их|два|три|2|3|все|понятия|слова|термины|элементы|услуги|примеры)|выпадающие/i;
  const STATE_CLS = /(^|[\s_-])(active|selected|checked|chosen|picked|sel|marked|highlighted|highlight|hilite|correct|incorrect|wrong|right|success|error|danger|fail|failed)([\s_-]|$)/i;
  // классы, которые сайт вешает ПОСЛЕ ответа (верно / неверно / заблокирован) — не часть «вида» варианта
  const AFTER_CLS = /^(.{1,2}|disabled|inactive|dim|dimmed|muted|locked|answered|done|true|false|ok|bad|valid|invalid)$/i;
  const REG_RE = /поиск|search|e-?mail|почт|телефон|phone|парол|password|логин|login|^имя|фамил|^name$|^username|отчеств|город|школ|captcha|капч|коммент|comment|сообщени|message|отзыв|review|подписк|subscribe|промокод|coupon|написать/i;
  const UP_RE = /↑|▲|⬆|(^|[\s_-])up([\s_-]|$)|вверх|выше/i;
  const DOWN_RE = /↓|▼|⬇|(^|[\s_-])down([\s_-]|$)|вниз|ниже/i;
  // + поле «Выберите из списка» (WebAsk и др.): это выпадающий список, а не ввод текста
  const DD_SEL = '[role=combobox],[aria-haspopup=listbox],[class*="select__control"],.dropdown-toggle,.nice-select,.chosen-single,.select2-selection,.v-select,.el-select,'
    + 'input[placeholder*="ыберите"],input[placeholder*="Select" i],input[placeholder*="Choose" i]';
  const TXT_SEL = 'input:not([type]),input[type=text],input[type=number],input[type=tel],textarea,[contenteditable=""],[contenteditable=true],input[type=range],[role=slider]';
  const isSlider = el => el.matches('input[type=range],[role=slider]');
  const ZONE_SEL = '[class*=drop],[class*=slot],[class*=zone],[class*=basket],[class*=bucket],[data-drop],[data-droppable]'
    + (window.__qaSlotSel ? ',' + window.__qaSlotSel : '');   // места, найденные по виду (см. emptySlots)
  // Шапка/меню/подвал и «мусор» новостных сайтов: комментарии, реакции, репосты, карусели, реклама
  const SITE_UI = 'header,nav,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[role=search],[role=complementary],'
    + '[class*=comment],[id*=comment],[class*=reaction],[class*=share],[class*=social],[class*=swiper],[class*=slick],'
    + '[class*=carousel],[class*=advert],[id*=adfox],[class*=adfox],[class*=subscribe]';
  // Контейнер теста: если вопросы найдены внутри него — всё вне его не считается
  const QUIZ_RE = /(^|[\s_-])(quiz|quizz|test|tests|testing|question|questions|vopros|poll|survey|exam|viktorin|victorin|opros|answers?)([\s_-]|$)/i;
  const RATING_SEL = '[class*=rating],[class*=Rating],[class*=stars],[class*=vote],[class*=feedback]';
  // Оценка страницы («Оценить на 1 из 10», звёзды): много вариантов с одинаковым началом
  const looksLikeRating = texts => texts.length >= 5 && (texts.every(t => /оцен|rate|звезд|star/i.test(t)) || (() => {
    let p = texts[0];
    for (const t of texts) while (p && !t.startsWith(p)) p = p.slice(0, -1);
    return p.trim().length >= 6;
  })());

  const clean = s => (s == null ? '' : String(s)).replace(/\s+/g, ' ').trim();
  const cls = el => (el && el.getAttribute && el.getAttribute('class')) || '';
  const visible = el => {
    if (!el || el.nodeType !== 1 || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05;
  };
  const pointer = el => getComputedStyle(el).cursor === 'pointer';
  const textOf = el => {
    if (!el) return '';
    // формула или степень: обычный innerText теряет их («e⁻²ˣ» → «e 2 x», «10³» → «103»)
    const t = el.querySelector && el.querySelector('math,sup,sub') ? textExcept(el, []) : clean(el.innerText);
    if (t) return t;
    const img = el.querySelector && el.querySelector('img[alt]');
    return clean(el.getAttribute('aria-label')) || (img ? clean(img.alt) : '') || clean(el.getAttribute('title'));
  };
  const selCustom = el => el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-selected') === 'true'
    || el.getAttribute('aria-pressed') === 'true' || STATE_CLS.test(cls(el)) || !!el.querySelector('input:checked')
    || styleDiffers(el);
  // выделение без классов: фон/цвет/жирность отличаются от большинства соседей того же вида
  const styleDiffers = el => {
    const p = el.parentElement; if (!p || el.matches(':hover')) return false;
    const all = [...p.children].filter(k => k.tagName === el.tagName);
    // после ответа остальные варианты стали блеклыми (opacity), а выбранный — нет
    const op = k => parseFloat(getComputedStyle(k).opacity);
    if (all.length >= 2 && all.some(k => op(k) < 0.7) && op(el) >= 0.9) return true;
    if (all.length < 3) return false;
    const st = k => { const s = getComputedStyle(k); return s.backgroundColor + '|' + s.color + '|' + s.fontWeight + '|' + s.textDecorationLine; };
    const ss = all.map(st);
    if (ss[0] !== ss[1] && ss.every((s, i) => s === ss[i % 2])) return false;   // полосатые строки
    const counts = new Map(); ss.forEach(s => counts.set(s, (counts.get(s) || 0) + 1));
    const [top, n] = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
    return n > all.length / 2 && st(el) !== top;
  };
  const isReg = el => ['placeholder', 'aria-label', 'name', 'id', 'autocomplete']
    .some(a => { const v = el.getAttribute(a); return v && REG_RE.test(v.trim()); });

  document.querySelectorAll('[data-qa]').forEach(e => e.removeAttribute('data-qa'));
  document.querySelectorAll('[data-qa-g]').forEach(e => e.removeAttribute('data-qa-g'));
  let seq = 0;
  const tag = el => { let v = el.getAttribute('data-qa'); if (!v) { v = prefix + (seq++); el.setAttribute('data-qa', v); } return v; };
  const taken = new Set();
  const inTaken = el => { for (let a = el; a; a = a.parentElement) if (taken.has(a)) return true; return false; };
  const groups = [];
  // Служебные подписи у ссылок: «Автор: Алексенко С.О.  Источник: учебник», «Теги: …» — не варианты ответа
  const META_RE = /(автор|авторы|источник|тег|теги|тэги|категори\w*|рубрик\w*|опубликован\w*|дата|просмотр\w*|рейтинг|создан\w*|составител\w*|учител\w*|author|source|tags?|category)\s*[:：]\s*$/i;
  const META_SEL = '[class*=author],[class*=breadcrumb],[rel=author],[itemprop=author],[class*=byline],[class*=tags],[class*=source],[class*=meta-]';
  const labelBefore = el => {
    let s = '';
    for (let a = el; a && a !== document.body && s.length < 30; a = a.parentElement) {
      for (let p = a.previousSibling; p && s.length < 30; p = p.previousSibling)
        s = clean(p.textContent || '') + ' ' + s;
      if (clean(s)) break;
    }
    return clean(s).slice(-40);
  };
  const isMetaGroup = els => els.some(e => e.closest(META_SEL) || META_RE.test(labelBefore(e)));
  const addGroup = g => {
    if (g.custom && isMetaGroup(g.els)) return;
    g.gid = prefix + 'g' + groups.length;
    g.els.forEach(e => { taken.add(e); e.setAttribute('data-qa-g', g.gid); });
    groups.push(g);
  };
  // Формула MathML одной строкой: «∫_0^∞ x^2 e^(−2x) dx», «lim_(x→0) (1−cos 2x)/(x^2)»
  const mathText = m => {
    const tex = m.querySelector('annotation[encoding*="tex" i]');
    if (tex && clean(tex.textContent)) return clean(tex.textContent);
    const wrap = t => /^[\p{L}\p{N}∞.,]+$/u.test(t) && t.length <= 3 || /^\(.*\)$/.test(t) ? t : '(' + t + ')';
    const go = e => {
      const k = [...e.children], tag = e.localName;
      if (tag === 'annotation' || tag === 'annotation-xml') return '';
      if (!k.length) {
        const t = e.textContent.replace(/[\u2061-\u2064\u200b]/g, '').trim();
        return tag === 'mi' && t.length > 1 ? t + ' ' : t;   // cos 2x
      }
      const a = k.map(go), g = i => (a[i] || '').trim();
      const base = t => /^[\p{L}\p{N}∫∑∏().]+$/u.test(t) ? t : '(' + t + ')';
      switch (tag) {
        case 'mfrac': return wrap(g(0)) + '/' + wrap(g(1));
        case 'msup': return base(g(0)) + '^' + wrap(g(1)) + ' ';
        case 'msub': case 'munder': return g(0) + '_' + wrap(g(1)) + ' ';
        case 'mover': return g(0);
        case 'msubsup': case 'munderover': return g(0) + '_' + wrap(g(1)) + '^' + wrap(g(2)) + ' ';
        case 'msqrt': return '√(' + a.join('').trim() + ')';
        case 'mroot': return '(' + g(0) + ')^(1/' + g(1) + ')';
        case 'mtr': return a.map(x => x.trim()).join(', ');
        case 'mtable': return a.join('; ');
        default: return a.join('');
      }
    };
    return clean(go(m)).replace(/\s+([)\]^_,;/])/g, '$1');
  };
  const SUPS = {'0':'⁰','1':'¹','2':'²','3':'³','4':'⁴','5':'⁵','6':'⁶','7':'⁷','8':'⁸','9':'⁹','+':'⁺','-':'⁻','−':'⁻','n':'ⁿ'};
  const SUBS = {'0':'₀','1':'₁','2':'₂','3':'₃','4':'₄','5':'₅','6':'₆','7':'₇','8':'₈','9':'₉'};
  // Текст узла: формула — целиком и один раз, верхний / нижний индекс — знаком (\u0001 = без пробела перед ним)
  const nodeText = (n, seen) => {
    const p = n.parentElement;
    const kt = p.closest('.katex'), m = kt ? kt.querySelector('math') : p.closest('math');
    if (m) {
      if (seen.has(m)) return '';
      seen.add(m);
      return mathText(m);
    }
    const t = clean(n.nodeValue), e = t && p.closest('sup,sub');
    if (!e) return t;
    const map = e.localName === 'sup' ? SUPS : SUBS;
    return '\u0001' + ([...t].every(c => map[c]) ? [...t].map(c => map[c]).join('') : (e.localName === 'sup' ? '^' : '_') + (t.length > 1 ? '(' + t + ')' : t));
  };
  const glue = parts => clean(parts.join(' ').replace(/\s*\u0001/g, ''));
  // формулу KaTeX / MathJax рисуют отдельно, а её текст прячут — видимость смотрим у всей формулы
  const shown = p => visible(p.closest('.katex,mjx-container,math') || p);
  const textExcept = (root, ex) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const parts = [], seen = new Set(); let n;
    while ((n = w.nextNode())) {
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|OPTION|SELECT)$/.test(p.tagName)) continue;
      if (ex.some(e => e.contains(n))) continue;
      const t = nodeText(n, seen); if (t) parts.push(t);
    }
    return glue(parts);
  };
  const textBefore = (root, first) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const parts = [], seen = new Set(); let n;
    while ((n = w.nextNode())) {
      if (first.contains(n) || !(first.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_PRECEDING)) break;
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|OPTION|SELECT)$/.test(p.tagName)) continue;
      if (p.closest('[data-qa-g]') || !shown(p)) continue;
      const t = nodeText(n, seen); if (t) parts.push(t);
    }
    const s = glue(parts);
    return s.length > 350 ? '…' + s.slice(-350) : s;
  };
  // Текст сразу ПОСЛЕ поля-пропуска (до следующего поля): «с помощью ___ идентификации» — без него
  // модель не видит, к какому слову подбирать падеж
  const textAfterField = (root, el, next) => {
    if (!root || !el) return '';
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n, s = '';
    w.currentNode = el;
    while ((n = w.nextNode()) && s.length < 70) {
      if (el.contains(n)) continue;
      if (next && (next.contains(n) || (next.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING))) break;
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|OPTION|SELECT|BUTTON)$/.test(p.tagName) || p.closest('[data-qa-g]') && !p.closest('[data-qa-g]').contains(el)) break;
      if (!p.getClientRects().length) continue;   // скрытый текст (подсказка «Ответьте на вопрос…» с display:none)
      s += ' ' + n.nodeValue;
    }
    s = clean(s);
    return s.length > 60 ? s.slice(0, 60).replace(/\s+\S*$/, '') + '…' : s;
  };
  const lca = els => { let a = els[0]; while (a && !els.every(e => a.contains(e))) a = a.parentElement; return a || document.body; };
  // Объединяет элементы, которые стоят рядом (общий ближайший предок без чужих вопросов)
  const cluster = (items, getEl, maxLen) => {
    const out = [], left = new Set(items);
    for (const it of items) {
      if (!left.has(it)) continue;
      left.delete(it);
      const grp = [it];
      for (let a = getEl(it).parentElement; a && a !== document.body; a = a.parentElement) {
        if (a.querySelector('[data-qa-g]') || (a.innerText || '').length > maxLen) break;
        const inside = [...left].filter(o => a.contains(getEl(o)));
        if (inside.length) { inside.forEach(o => { left.delete(o); grp.push(o); }); break; }
      }
      out.push(grp);
    }
    return out;
  };
  // Подпись строки (поля ввода, списка, места для перетаскивания): текст вокруг без самого элемента
  const rowLabel = (el, siblings, ex) => {
    let row = el;
    while (row.parentElement && row.parentElement !== document.body
           && !siblings.some(s => s !== el && row.parentElement.contains(s))
           && (row.parentElement.innerText || '').length < 400) row = row.parentElement;
    const t = textExcept(row, ex);
    return t.length > 150 ? t.slice(0, 150) + '…' : t;
  };

  // 1. Обычные radio / checkbox
  const byName = new Map(), loose = [];
  for (const inp of document.querySelectorAll('input[type=radio],input[type=checkbox]')) {
    if (inp.disabled || inp.closest(SITE_UI)) continue;
    const lab = (inp.labels && inp.labels[0]) || inp.closest('label');
    const par = inp.parentElement;
    const parOk = par && par.querySelectorAll('input').length === 1 && visible(par);
    const el = lab && visible(lab) ? lab : parOk ? par : visible(inp) ? inp : null;
    if (!el) continue;
    let text = lab ? textOf(lab) : '';
    if (!text && parOk) text = textExcept(par, []);
    if (!text && inp.nextSibling) text = clean(inp.nextSibling.textContent);
    const aria = clean(inp.getAttribute('aria-label'));
    if (!text && (!aria || /^(вариант|ответ|option|answer|choice)?\s*(ответа\s*)?№?\s*\S{1,2}$/i.test(aria))) {
      // подпись пустая или «Вариант А»: сам текст — в соседних ячейках той же строки
      let row = inp;
      for (let k = 0; k < 4 && row.parentElement && row.parentElement.querySelectorAll('input').length === 1; k++) row = row.parentElement;
      const t = textExcept(row, []), mark = aria.split(' ').pop();
      text = mark && t.startsWith(mark + ' ') ? t.slice(mark.length).trim() : t;
    }
    if (!text && !aria) {
      const td = inp.closest('td,th'), tr = td && td.parentElement, tb = td && td.closest('table'), head = tb && tb.rows[0];
      if (tr && tr.querySelectorAll('input').length > 1 && head !== tr && head.cells[td.cellIndex] && !head.querySelector('input')) {
        const r = textExcept(tr.cells[0], []), c = textExcept(head.cells[td.cellIndex], []);
        if (r && c) text = r + ': ' + c;
      }
    }
    if (!text) text = aria;
    const o = {el, inp, text, multi: inp.type === 'checkbox'};
    if (inp.name) { const k = inp.type + '|' + inp.name; if (!byName.has(k)) byName.set(k, []); byName.get(k).push(o); }
    else loose.push(o);
  }
  for (const opts of byName.values()) {
    if (opts.length > 1) addGroup({kind: opts[0].multi ? 'multi' : 'single', opts, els: opts.map(o => o.el)});
    else loose.push(opts[0]);
  }
  for (const opts of cluster(loose, o => o.el, 3000))
    addGroup({kind: opts.every(o => !o.multi) ? 'single' : 'multi', opts, els: opts.map(o => o.el)});

  // 2. ARIA radio / checkbox
  const ariaBy = new Map(), ariaLoose = [];
  for (const el of document.querySelectorAll('[role=radio],[role=checkbox],[role=menuitemradio],[role=menuitemcheckbox],[role=switch]')) {
    if (!visible(el) || inTaken(el) || el.closest(SITE_UI)) continue;
    const o = {el, text: textOf(el), multi: /checkbox|switch/.test(el.getAttribute('role'))};
    const box = el.parentElement && el.parentElement.closest('[role=radiogroup],[role=group],[role=listbox]');
    if (box) { if (!ariaBy.has(box)) ariaBy.set(box, []); ariaBy.get(box).push(o); } else ariaLoose.push(o);
  }
  for (const opts of [...ariaBy.values(), ...cluster(ariaLoose, o => o.el, 3000)])
    addGroup({kind: opts.every(o => !o.multi) ? 'single' : 'multi', aria: true, opts, els: opts.map(o => o.el)});

  const dragLike = el => el.getAttribute('draggable') === 'true' || /grab|move/.test(getComputedStyle(el).cursor)
    || /(^|[\s_-])(sortable|draggable|drag|dnd)/i.test(cls(el)) || !!el.querySelector('[draggable=true],[class*=handle]');
  const arrow = (k, re) => [...k.querySelectorAll('button,[role=button],a,span,i,svg')].find(e =>
    re.test(clean(e.textContent) + ' ' + (e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '') + ' ' + cls(e)));
  // 3. Самодельные варианты-кнопки (div / li / button), как на WebAsk.
  // Ищем ДО полей ввода и списков, чтобы те не «склеивались» с соседними вопросами.
  const PH_RE = /^[\s\-—–.…]*(нажмите,? чтобы выбрать|выберите|не выбрано|select an?|choose an?)/i;
  // пары, которые скрипт уже соединил (или начал): у элементов появились номера и цвета — берём исходный текст
  for (const box of document.querySelectorAll('[data-qa-pairs]')) {
    let d = null; try { d = JSON.parse(box.getAttribute('data-qa-pairs')); } catch (e) {}
    if (!d || !visible(box) || ![...d.l, ...d.r].every(t => textExcept(box, []).includes(t))) { box.removeAttribute('data-qa-pairs'); continue; }
    addGroup({kind: 'pairs', box, saved: d, els: [box]});
  }
  const cands = [];
  for (const el of document.querySelectorAll('[role=button],[role=option],button,li,label,div,span,a,td,p')) {
    if (inTaken(el) || !visible(el) || el.closest(SITE_UI) || el.closest(RATING_SEL)) continue;
    if (el.matches(DD_SEL) || el.closest(DD_SEL) || dragLike(el)) continue;
    if (el.hasAttribute('data-qa-dd') || PH_RE.test(textOf(el)) && textOf(el).length <= 45) continue;   // это список, а не вариант
    if (el.tagName === 'A' && /^(https?:|\/)/i.test(el.getAttribute('href') || '')) continue;
    const role = el.getAttribute('role');
    const explicit = role === 'button' || role === 'option' || el.tagName === 'BUTTON' || el.hasAttribute('onclick');
    if (!explicit && !(pointer(el) && !(el.parentElement && pointer(el.parentElement)))) continue;
    if (el.querySelector('input,select,textarea,button,[role=button]')) continue;
    const t = textOf(el);
    // ▲ ▼ ✕ и прочие значки — не варианты; но знаки сравнения и действий — варианты («8 … 11»)
    if (!t || (!/[\p{L}\p{N}]/u.test(t) && !/^[<>=+\-−–×÷*\/≠≤≥±:]{1,3}$/.test(t))) continue;
    if (t.length > 200 || btnText(NAV_RE, t) || btnText(FINAL_RE, t) || btnText(SKIP_RE, t) || ANSWER_BTN_RE.test(t)) continue;
    cands.push(el);
  }
  const sig = el => el.tagName + '.' + cls(el).split(/\s+/).filter(c => c && !STATE_CLS.test(c) && !AFTER_CLS.test(c)).sort().join('.');
  let pool = cands;
  for (let lvl = 1; lvl <= 3 && pool.length; lvl++) {
    const buckets = new Map();
    for (const el of pool) {
      let a = el, path = sig(el);
      for (let i = 0; i < lvl && a; i++) { a = a.parentElement; if (a && i < lvl - 1) path = sig(a) + '>' + path; }
      if (!a) continue;
      if (!buckets.has(a)) buckets.set(a, new Map());
      const m = buckets.get(a); if (!m.has(path)) m.set(path, []); m.get(path).push(el);
    }
    const rest = new Set(pool);
    for (const m of buckets.values()) for (const els of m.values()) {
      if (els.length < 2 || els.length > 15 || els.some(inTaken)) continue;
      const opts = els.map(e => ({el: e, text: textOf(e)}));
      if (new Set(opts.map(o => o.text)).size < 2 || looksLikeRating(opts.map(o => o.text))) continue;
      addGroup({kind: 'single', custom: true, opts, els});
      els.forEach(e => rest.delete(e));
    }
    pool = [...rest];
  }

  // 3б. Варианты-строки без курсора-руки и без кнопок (onlinetestpad «выделите понятия»):
  // ≥3 одинаковых соседних элемента с коротким текстом под заданием «выделите / найдите / выберите…»
  const INLINE = /^(B|I|EM|STRONG|U|SUP|SUB|BR|SMALL|MARK|FONT|SPAN)$/;
  const ACTION_RE = /выдел|выбер|отмет|найди|укажи|зачеркн|подчеркн|кликн|нажми|щёлкн|щелкн|определи/i;
  const plainItem = el => visible(el) && !inTaken(el) && !el.closest(SITE_UI) && !el.closest(RATING_SEL)
    && ![...el.querySelectorAll('*')].some(k => !INLINE.test(k.tagName))
    && !el.querySelector('input,select,textarea,button,a,img') && /[\p{L}\p{N}]{2}/u.test(textOf(el))
    && textOf(el).length <= 200 && !NAV_RE.test(textOf(el)) && !FINAL_RE.test(textOf(el)) && !SKIP_RE.test(textOf(el));
  for (const par of document.querySelectorAll('div,ul,ol,td,section,form')) {
    const n = par.childElementCount;   // дешёвые проверки — первыми (страницы бывают огромные)
    if (n < 3 || n > 40 || inTaken(par) || !visible(par) || par.closest(SITE_UI)) continue;
    const kids = [...par.children].filter(k => visible(k));
    if (kids.length < 3 || kids.length > 15 || !kids.every(plainItem)) continue;
    if (new Set(kids.map(sig)).size !== 1 || new Set(kids.map(textOf)).size !== kids.length) continue;
    if (kids.some(k => textOf(k).length > 60 && /[.!?]$/.test(textOf(k))) && kids.length < 4) continue;
    let ctx = '';
    for (let a = par, i = 0; a && a !== document.body && i < 4 && !/[\p{L}]{3}/u.test(ctx); a = a.parentElement, i++)
      ctx = textBefore(a, par);
    if (!ACTION_RE.test(ctx)) continue;
    addGroup({kind: 'single', custom: true, plain: true, opts: kids.map(e => ({el: e, text: textOf(e)})), els: kids});
  }


  // 4. Выпадающие списки: обычный <select> и самодельные
  const lists = [];
  for (const s of document.querySelectorAll('select')) {
    if (s.disabled || inTaken(s) || s.closest(SITE_UI)) continue;
    let el = visible(s) ? s : null;
    if (!el) { const sib = s.nextElementSibling; if (sib && visible(sib) && /select|chosen|dropdown/i.test(cls(sib))) el = sib; }
    if (!el) continue;
    lists.push({el, sel: s}); taken.add(el);
  }
  for (const d of document.querySelectorAll(DD_SEL)) {
    if (d.tagName === 'SELECT' || !visible(d) || inTaken(d) || isReg(d) || d.closest(SITE_UI)) continue;
    if (d.parentElement && d.parentElement.closest(DD_SEL)) continue;
    lists.push({el: d, sel: null}); taken.add(d);
  }
  // самодельный список без «говорящих» классов: одиночная строка-кнопка «Нажмите, чтобы выбрать», «— выберите —»
  for (const d of document.querySelectorAll('div,span,button,[role=button]')) {
    if (inTaken(d) || !visible(d) || !pointer(d) || d.closest(SITE_UI) || (d.parentElement && pointer(d.parentElement))) continue;
    const t = textOf(d);
    if (!t || !d.hasAttribute('data-qa-dd') && (t.length > 45 || !PH_RE.test(t)) || /файл|file|язык|город|дат[ау]/i.test(t) || d.querySelector('input,select,textarea,button')) continue;
    lists.push({el: d, sel: null}); taken.add(d);
  }
  lists.forEach(l => taken.delete(l.el));
  for (const rows of cluster(lists, o => o.el, 1500)) {
    // «1. В какой стране…», «2. Какой элемент…» — это отдельные вопросы, у каждого свой список пунктов
    const own = rows.length > 1 && rows.every(o => !o.sel
      && /^\W*((вопрос|задание)\s*)?\d{1,3}\s*[.)]/i.test(rowLabel(o.el, rows.map(x => x.el), [o.el])));
    for (const part of own ? rows.map(o => [o]) : [rows]) addGroup({kind: 'select', rows: part, els: part.map(o => o.el)});
  }

  // 5. Поля ввода текста
  const fields = [];
  for (const el of document.querySelectorAll(TXT_SEL)) {
    if (!visible(el) || el.disabled || (el.readOnly && !isSlider(el)) || inTaken(el) || isReg(el) || el.closest(SITE_UI)) continue;
    if (el.closest(DD_SEL)) continue;
    if (el.parentElement && el.parentElement.closest('[contenteditable=""],[contenteditable=true]')) continue;
    if (/^\s*(https?:\/\/|<\w)/i.test(el.value || '')) continue;   // «Скопируйте ссылку / HTML-код» — не вопрос
    fields.push({el});
  }
  for (const fl of cluster(fields, o => o.el, 1500)) {
    const parts = [];
    fl.forEach((o, i) => {
      let mid = '';
      if (i) { const r = document.createRange(); r.setStartAfter(fl[i - 1].el); r.setEndBefore(o.el); mid = r.toString(); }
      if (!i || /(задание|вопрос|задача)\s*№?\s*\d{1,3}\s*[.:)]/i.test(mid)) parts.push([]);
      parts[parts.length - 1].push(o);
    });
    for (const p of parts) addGroup({kind: 'text', fields: p, els: p.map(o => o.el)});
  }

  // 6. Перетаскивание: порядок (сортировка) и сопоставление (перенос в «места»)
  const dlists = [];
  // курсор «перетащить» наследуется: номер и текст внутри карточки — не отдельные карточки
  const ownDrag = el => dragLike(el) && !(el.parentElement && el.getAttribute('draggable') !== 'true'
    && !/(^|[\s_-])(sortable|draggable|drag|dnd)/i.test(cls(el)) && !el.querySelector('[draggable=true],[class*=handle]')
    && getComputedStyle(el).cursor === getComputedStyle(el.parentElement).cursor);
  for (const box of document.querySelectorAll('ul,ol,div,tbody,section')) {
    if (!visible(box) || inTaken(box) || box.closest(SITE_UI)) continue;
    const kids = [...box.children].filter(visible);
    if (kids.length < 2 || kids.length > 20) continue;
    if (kids.some(k => k.querySelector('input,select,textarea'))) continue;
    if (kids.some(k => [...k.children].filter(ownDrag).length >= 2)) continue;
    if (dragLike(box) && !kids.some(ownDrag) && [...(box.parentElement || box).children].filter(dragLike).length >= 2) continue;
    const inst = Object.keys(box).some(k => k.startsWith('Sortable')) || /(^|[\s_-])(ui-sortable|sortable)/i.test(cls(box));
    const grip = k => [...k.querySelectorAll('*')].some(e => /grab|move/.test(getComputedStyle(e).cursor)
      || /(^|[\s_-])(move|arrows?|grip|drag|sort)/i.test(cls(e)));
    const grips = () => kids.every(k => textOf(k) && grip(k)) && /сортировк|порядк|последовательн|расположите/i.test(textBefore(document.body, box).slice(-400));
    if (!inst && !kids.every(dragLike) && !grips() && !kids.every(k => arrow(k, UP_RE) || arrow(k, DOWN_RE))) continue;
    if (kids.some(k => k.querySelector('a[href]') || textOf(k).length > 200)) continue;  // ленты ссылок/новостей
    dlists.push({box, kids}); taken.add(box);
  }
  // Пустые места без говорящих имён классов: одинаковые пустые рамки рядом с карточками
  const emptySlots = d => {
    const k0 = d.kids[0].getBoundingClientRect();
    for (let a = d.box.parentElement, i = 0; a && a !== document.body && i < 6; a = a.parentElement, i++) {
      const by = new Map();
      for (const e of a.querySelectorAll('div,span,td,li,p')) {
        if (d.box.contains(e) || e.contains(d.box) || !visible(e) || textOf(e) || e.closest('button,svg') || e.querySelector('img,svg,input,button')) continue;
        const r = e.getBoundingClientRect(), c = getComputedStyle(e);
        if (r.width < Math.max(20, k0.width * 0.4) || r.height < Math.max(14, k0.height * 0.5) || r.height > k0.height * 4) continue;
        if (/^(rgba\(0, 0, 0, 0\)|transparent)$/.test(c.backgroundColor) && parseFloat(c.borderTopWidth) < 1) continue;
        const key = Math.round(r.width / 4) + 'x' + Math.round(r.height / 4) + cls(e);
        (by.get(key) || by.set(key, []).get(key)).push(e);
      }
      const area = l => { const r = l[0].getBoundingClientRect(); return r.width * r.height; };
      const best = [...by.values()].filter(l => l.length >= 2).sort((x, y) => y.length - x.length || area(y) - area(x))[0];
      if (best) return best;
      if (a.querySelector('[data-qa-g]')) break;
    }
    return [];
  };
  const MATCH_TASK_RE = /сопостав|соответств|сгруппир|в пары|распредел|match/i, ORDER_TASK_RE = /порядк|последовательн|расположите|сортир/i;
  for (const d of dlists) {   // место, помеченное раньше, остаётся местом и после заполнения
    if (d.kids.every(k => k.hasAttribute('data-droppable'))) d.skip = true;
  }
  const CODE_RE = /^([A-ZА-ЯЁ]|\d{1,2})$/;
  // «A ⇔ ▢»: для каждого места — буква, стоящая с ним в одной строке (null, если есть не у всех)
  const rowCodes = (kids, zones) => {
    if (kids.length < zones.length || !kids.every(k => CODE_RE.test(textOf(k)))) return null;
    const got = zones.map(z => {
      const r = z.getBoundingClientRect(), mid = r.top + r.height / 2;
      return kids.find(k => { const c = k.getBoundingClientRect(); return !z.contains(k) && c.top < mid && c.bottom > mid; });
    });
    return got.every(Boolean) && new Set(got).size === zones.length ? got : null;
  };
  // Остальные карточки с буквами на этой панели, в том числе уже положенные на места
  const answerTiles = (labels, zones) => {
    const used = new Set(labels.map(textOf));
    for (let a = lca([...labels, ...zones]), i = 0; a && a !== document.body && i < 5; a = a.parentElement, i++) {
      const seen = new Set(), tiles = [...a.querySelectorAll('*')].filter(e => {
        const t = textOf(e);
        if (e.childElementCount || !visible(e) || !CODE_RE.test(t) || used.has(t) || seen.has(t)) return false;
        if (![e, e.parentElement, e.parentElement.parentElement].some(x => x && x !== a && dragLike(x))) return false;
        seen.add(t); return true;
      });
      if (tiles.length >= zones.length) return tiles;
    }
    return null;
  };
  for (const d of dlists) {
    if (d.skip) continue;
    let zones = [];
    for (let a = d.box.parentElement, i = 0; a && a !== document.body && i < 6; a = a.parentElement, i++) {
      zones = [...a.querySelectorAll(ZONE_SEL)].filter(z => visible(z) && !d.box.contains(z) && !z.contains(d.box));
      if (zones.length || a.querySelector('[data-qa-g]')) break;
    }
    zones = zones.filter(z => !zones.some(o => o !== z && z.contains(o)));
    if (!zones.length) {
      let near = '';
      for (let a = d.box.parentElement, i = 0; a && i < 6 && near.length < 1500; a = a.parentElement, i++) near = textOf(a);
      if (MATCH_TASK_RE.test(near) && !ORDER_TASK_RE.test(near)) {
        zones = emptySlots(d);
        zones.forEach(z => z.setAttribute('data-droppable', 'qa'));
        // страница может перерисовать места после каждого броска — запоминаем их класс, если он только у них
        const c0 = zones.length ? [...zones[0].classList].filter(c => zones.every(z => z.classList.contains(c))) : [];
        const sel = c0.map(c => '.' + CSS.escape(c)).join('');
        if (sel && [...document.querySelectorAll(sel)].filter(visible).length === zones.length) window.__qaSlotSel = sel;
      }
    }
    // карточки лежат в несколько рядов: ряды с общими местами — одно задание
    if (zones.length) for (const o of dlists) {
      if (o === d || o.skip || o.used || o.box.parentElement !== d.box.parentElement || zones.some(z => z.contains(o.box) || o.box.contains(z))) continue;
      d.kids = d.kids.concat(o.kids); o.skip = true; taken.delete(o.box);
    }
    d.used = true;
    taken.delete(d.box);
    const labels = zones.length >= 2 ? rowCodes(d.kids, zones) : null, tiles = labels && answerTiles(labels, zones);
    if (tiles) {
      for (const o of dlists) if (o !== d && !o.used && (zones.some(z => o.box.contains(z) || z.contains(o.box)) || tiles.some(t => o.box.contains(t)))) {
        o.skip = true; taken.delete(o.box);
      }
      addGroup({kind: 'match_drag', box: lca(tiles), items: tiles, zones, zlabels: labels.map(textOf), els: [...tiles, ...zones]});
      continue;
    }
    if (zones.length) for (const o of dlists) if (o !== d && !o.used && rowCodes(o.kids, zones)) { o.skip = true; taken.delete(o.box); }
    if (zones.length) addGroup({kind: 'match_drag', box: d.box, items: d.kids, zones, els: [d.box, ...zones]});
    else addGroup({kind: 'order', box: d.box, items: d.kids, els: [d.box]});
  }

  // Блок вопроса и его текст; вопросы — в порядке на странице
  const firstEl = g => g.els.reduce((x, y) => (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_PRECEDING) ? y : x);
  // Тест внутри обычной страницы (новости, блог): оставляем только вопросы из контейнера теста
  const isQuizBox = a => QUIZ_RE.test(cls(a) + ' ' + (a.id || '')) && !/testimonial/i.test(cls(a));
  const quizBoxes = [...document.querySelectorAll('[class],[id]')].filter(e => isQuizBox(e) && visible(e) && !e.closest(SITE_UI));
  const inQuiz = g => {
    for (let a = firstEl(g); a && a !== document.body; a = a.parentElement) if (isQuizBox(a)) return true;
    // вопрос рядом с элементом теста (например, <p class="question"> над вариантами)
    for (let a = lca(g.els), i = 0; a && a !== document.body && i < 3; a = a.parentElement, i++)
      if (quizBoxes.some(q => a.contains(q))) return true;
    return false;
  };
  if (quizBoxes.length && !groups.every(inQuiz)) {
    for (let i = groups.length - 1; i >= 0; i--) if (!inQuiz(groups[i])) {
      groups[i].els.forEach(e => { e.removeAttribute('data-qa-g'); taken.delete(e); });
      groups.splice(i, 1);
    }
  }
  groups.sort((a, b) => (firstEl(a).compareDocumentPosition(firstEl(b)) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);
  // Таблица (матрица): каждая строка нашлась отдельной группой «AB = CD: Следует | AB = CD: Противоречит…»
  // с одинаковыми столбцами — склеиваем строки в один вопрос, тогда и текст вопроса берётся над таблицей
  const rowKey = g => {
    if (g.kind !== 'single' || g.opts.length < 2) return null;
    let x = null; const cols = [];
    for (const o of g.opts) {
      const m = /^(.+?)\s*[:—|]\s+(.+)$/.exec(o.text || '');
      if (!m || (x !== null && x !== m[1].trim())) return null;
      x = m[1].trim(); cols.push(m[2].trim());
    }
    return cols.join('|');
  };
  for (let i = 0; i < groups.length; i++) {
    const k = rowKey(groups[i]); if (!k) continue;
    let j = i + 1; while (j < groups.length && rowKey(groups[j]) === k) j++;
    if (j - i < 2) continue;
    const g = groups[i];
    for (let t = i + 1; t < j; t++) {
      g.opts.push(...groups[t].opts); g.els.push(...groups[t].els);
      groups[t].els.forEach(e => e.setAttribute('data-qa-g', g.gid));
    }
    groups.splice(i + 1, j - i - 1);
  }
  // «Соедините пары: клик слева, затем клик справа» — два столбца кнопок подряд, между ними нет текста.
  // Одних столбцов мало (так верстают и варианты одного вопроса) — нужно ещё задание на соответствие.
  const PAIRS_RE = /соедин|сопостав|соотнес|соответств|(^|[^а-яё])пар[ыуа]?([^а-яё]|$)|кажд|клик\S* слева|match|pair|connect/i;
  for (let i = 0; i + 1 < groups.length; i++) {
    const g = groups[i], h = groups[i + 1];
    if (![g, h].every(x => x.kind === 'single' && x.custom && !x.plain && x.opts.length >= 2)) continue;
    if (Math.abs(g.opts.length - h.opts.length) > 4) continue;
    const box = lca([...g.els, ...h.els]);
    if (box === document.body || (box.innerText || '').length > 3000) continue;
    if (/[\p{L}\p{N}]/u.test(textExcept(box, [...g.els, ...h.els]).replace(/[^\p{L}\p{N}]/gu, ''))) continue;
    let ctx = '';
    for (let a = box.parentElement, k = 0; a && k < 6 && !/[\p{L}]{3}/u.test(ctx); a = a.parentElement, k++) ctx = textBefore(a, box);
    if (!PAIRS_RE.test(ctx.slice(-220))) continue;
    g.kind = 'pairs'; g.box = box; g.lt = g.opts; g.rt = h.opts;
    g.els = [...g.els, ...h.els];
    h.els.forEach(e => e.setAttribute('data-qa-g', g.gid));
    groups.splice(i + 1, 1);
  }
  const textBetween = (root, prev, el) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const parts = []; let n;
    while ((n = w.nextNode())) {
      if (prev && (prev.contains(n) || !(prev.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING))) continue;
      if (el.contains(n) || !(el.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_PRECEDING)) break;
      const t = clean(n.nodeValue); if (t) parts.push(t);
    }
    const s = clean(parts.join(' '));
    return s.length > 60 ? '…' + s.slice(-60) : s;
  };
  // Граница вопроса — до чужого вопроса; поля ввода рядом (служебные / «Другое») границей не считаются
  for (const g of groups) {
    g.foreign = groups.filter(x => x !== g && (x.kind !== 'text' || g.kind === 'text'))
      .map(x => `[data-qa-g="${x.gid}"]`).join(',');
    let b = lca(g.els);
    for (;;) {
      const p = b.parentElement;
      if (!p || p === document.body || p === document.documentElement) break;
      if (g.foreign && p.querySelector(g.foreign)) break;
      if ((p.innerText || '').length > 4000) break;
      b = p;
    }
    g.block = b;
  }
  const out = [];
  for (const g of groups) {
    const b = g.block, foreign = g.foreign;
    // Поле ввода внутри карточки вопроса с вариантами — служебное поле сайта или «Другое», не вопрос
    // (признак: поле в карточке вопроса, и между вариантами и полем нет текста нового вопроса)
    if (g.kind === 'text' && groups.some(x => {
      if (x.kind === 'text' || !x.block.contains(g.els[0])) return false;
      const f = g.els[0];
      const le = x.els.reduce((p, q) => (p.compareDocumentPosition(q) & Node.DOCUMENT_POSITION_FOLLOWING) ? q : p);
      if (!(le.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
      return !/[\p{L}\p{N}]{2}/u.test(textBetween(lca([le, f]), le, f));
    })) continue;
    const first = g.els.reduce((x, y) => (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_PRECEDING) ? y : x);
    // Текст вопроса — ближайший текст над вариантами: поднимаемся от вариантов, пока он не появится
    // (иначе в вопрос попадают шапка сайта и соседние карточки)
    let text = '';
    // текст без подписей сайта («Вопрос:», «Тип ответа: …», «Введите ответ:»); пусто — сам вопрос на картинке
    const bare = s => clean(s).replace(/(Тип (ответа|вопроса)\s*:|Отвеченный ранее вопрос|Вы можете изменить (ваш|свой) ответ).*$/i, '')
      .replace(/(введите|впишите|запишите|напишите)?\s*(ваш|свой|правильный)?\s*ответ\s*:?\s*$/i, '')
      .replace(/^.*?(вопрос|задание)\s*№?\s*\d+\s*(из|\/)\s*\d+(.{0,40}?(вопрос|задание)\s*:)?/i, '').replace(/^\s*(вопрос|задание)\s*(№?\s*\d+)?\s*[:.]?\s*$/i, '').trim();
    const Q_LABEL = /(вопрос|задание)\s*(№?\s*\d+\s*)?:/i;
    if (g.kind === 'order' || g.kind === 'match_drag') {
      // ближайший текст над списком; весь блок — запасной путь (туда попадают реклама и чат сбоку)
      for (let a = lca(g.els).parentElement, k = 0; g.kind === 'order' && a && a !== document.body && k < 6 && !/[\p{L}]{3}/u.test(text); a = a.parentElement, k++) {
        if (foreign && a.querySelector(foreign)) break;
        text = textBefore(a, first);
      }
      if (!/[\p{L}]{3}/u.test(text)) text = textExcept(b, [g.box]).slice(-400);
    } else {
      // таблица «строка: столбец» — текст вопроса над всей таблицей, без шапки со столбцами
      const gridCols = (g.kind === 'single' || g.kind === 'multi') && g.opts.length >= 4
        && g.opts.every(o => /^(.+?)\s*[:—|]\s+(.+)$/.test(o.text || ''))
        ? new Set(g.opts.map(o => /^(.+?)\s*[:—|]\s+(.+)$/.exec(o.text)[2].trim())) : null;
      const strip = s => { let r = s; if (gridCols) for (const c of gridCols) r = r.split(c).join(' '); return r; };
      for (let a = gridCols ? lca(g.els).parentElement : lca(g.els), anchor = gridCols ? lca(g.els) : first;
           a && a !== document.body; a = a.parentElement) {
        if (a !== lca(g.els) && foreign && a.querySelector(foreign)) break;
        // текст ДО первой строки/варианта целиком (подпись строки «Германия» — не текст вопроса)
        if (!gridCols && a === lca(g.els) && a !== first) while (anchor.parentElement && anchor.parentElement !== a) anchor = anchor.parentElement;
        text = textBefore(a, anchor);
        // заголовок столбца таблицы («СЕРВИС», «СИТУАЦИЯ») — ещё не текст вопроса, поднимаемся выше
        const header = g.kind === 'select' && text.length < 40 && text === text.toUpperCase();
        const label = !bare(text) && !Q_LABEL.test(text);
        if (/[\p{L}\p{N}]{2}/u.test(strip(text)) && !header && !label) break;
      }
    }
    if (!text) text = textBefore(document.body, first);
    if (g.custom && !text) continue;
    const q = {type: g.kind, text};
    const cnt = /(?:вопрос|задание|question)\s*№?\s*(\d{1,3})\s*(?:из|of|\/)\s*\d{1,3}/i.exec(document.body.innerText || '');
    q.counter = cnt ? cnt[1] : '';
    if (/^(single|multi|text|select|order)$/.test(g.kind) && b && !bare(text) && Q_LABEL.test(text)) {
      // картинка любого размера (матрица, формула) между подписью «Вопрос:» и вариантами
      const pics = [...b.querySelectorAll('img,svg,canvas,math,object,mjx-container,.katex,[style*="background-image"]')].filter(im => {
        if (!visible(im) || im.closest(SITE_UI) || g.els.some(e => e.contains(im) || im.contains(e))) return false;
        const r = im.getBoundingClientRect();
        return r.width >= 20 && r.height >= 14 && first.getBoundingClientRect().top - r.bottom < 900
          && (im.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING);
      });
      const box = pics.length ? lca([...pics, ...g.els]) : b;
      q.textimg = true;
      q.qimg = tag(box === document.body ? b : box);
      if (pics.length) q.picbox = tag(lca(pics));
      q.picsrc = pics.map(p => (p.currentSrc || p.src || p.outerHTML || '')).map(x => x.length + ':' + x.slice(-60)).join('|').slice(0, 300);
    }
    // картинка в самом вопросе (ребус, схема, график) над вариантами — модели нужен снимок
    if (b && !q.textimg) {
      // Картинка вопроса — по самой картинке, а не по словам в тексте («Правильно ли проградуирован
      // динамометр?» — без слова «рисунок»): крупная, над вариантами и рядом с ними, не логотип/аватар/реклама
      const VISUAL_RE = /ребус|зашифр|рисун|изображ|картин|схем|график|фото|диаграм|чертёж|чертеж|на карте|по карте|портрет|снимк|таблиц[аеуы] (ниже|выше)/i;
      const LOGO_RE = /logo|лого|avatar|icon|sprite|banner|counter|pixel|emoji|smile|flag-|social|share/i;
      const fr = first.getBoundingClientRect();
      const pic = [...b.querySelectorAll('img,svg,canvas,[style*="background-image"]')].find(im => {
        if (!visible(im) || g.els.some(e => e.contains(im)) || im.closest(SITE_UI)) return false;
        if (im.closest('header,nav,footer,[class*=header],[id*=header],[class*=logo],[class*=avatar],[class*=author]')) return false;
        const src = (im.getAttribute('src') || '') + ' ' + cls(im) + ' ' + (im.getAttribute('alt') || '');
        if (LOGO_RE.test(src)) return false;
        const r = im.getBoundingClientRect();
        if (!(im.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
        const big = r.width >= 100 && r.height >= 70, near = fr.top - r.bottom < 700;
        // «Найдите определитель матрицы:» — формула картинкой бывает совсем небольшой
        const formula = r.width >= 24 && r.height >= 16 && im.tagName === 'IMG'
          && /матриц|определител|уравнени|выражени|функци|интеграл|предел|производн|формул|вычисл|найдите|решите|:\s*$/i.test(text);
        return ((big || formula) && near) || (VISUAL_RE.test(text) && r.width >= 60 && r.height >= 40);
      });
      const box = pic ? lca([pic, ...g.els]) : null;   // снимок — картинка + варианты, без остальной страницы
      if (pic && box && box !== document.body && box.getBoundingClientRect().height < 3000) {
        q.qimg = tag(box);
        q.qvisual = VISUAL_RE.test(text);   // вопрос именно ПРО картинку (ребус, схема), а не иллюстрация
        const src = pic.tagName === 'IMG' ? (pic.currentSrc || pic.src || '') : '';
        if (/^https?:/i.test(src)) q.qimgsrc = src;
      }
    }
    if (g.kind === 'single' || g.kind === 'multi') {
      if (g.custom && MULTI_RE.test(text)) q.type = 'multi';
      q.custom = !!(g.custom || g.aria);
      // вариант без текста (картинка): «Картинка N», подсказка — title / имя файла картинки
      const imgOf = o => {
        let r = o.el;
        for (let k = 0; k < 3 && r; k++) {
          const im = r.querySelector && r.querySelector('img,svg,[style*="background-image"]');
          if (im) return im;
          const p = r.parentElement;
          if (!p || g.els.some(e => e !== o.el && p.contains(e))) break;
          r = p;
        }
        return null;
      };
      q.options = g.opts.map((o, i) => {
        let t = o.text, hint = '', img = '';
        if (!t) {
          const im = imgOf(o);
          t = (im ? 'Картинка ' : 'Вариант ') + (i + 1);
          if (im) {
            img = im.tagName === 'IMG' ? (im.currentSrc || im.src || '')
              : ((/url\(["']?(.*?)["']?\)/.exec(getComputedStyle(im).backgroundImage || '') || [])[1] || '');
            if (!/^https?:/i.test(img)) img = '';   // data:, blob: — по адресу не найти
          }
          if (im && im.tagName === 'IMG') {
            const f = (im.getAttribute('src') || '').split(/[?#]/)[0].split('/').pop().replace(/\.\w+$/, '');
            hint = clean(im.getAttribute('title')) || (/[a-zа-я]{4}/i.test(f) && !/^[0-9a-f_-]{12,}$/i.test(f) ? f : '');
          }
        }
        return {id: tag(o.el), iid: o.inp ? tag(o.inp) : '', text: t, hint, img,
                sel: o.inp ? o.inp.checked : selCustom(o.el)};
      });
      if (g.opts.some(o => !o.text)) { q.images = true; q.blk = tag(lca(g.els)); }
      q.answered = q.options.some(o => o.sel);
    } else if (g.kind === 'pairs') {
      q.box = tag(g.box);
      q.tag = g.saved ? g.saved.tag : g.lt[0].el.tagName;
      q.left = g.saved ? g.saved.l : g.lt.map(o => o.text);
      q.right = g.saved ? g.saved.r : g.rt.map(o => o.text);
      q.answered = !!(g.saved && g.saved.done);
    } else if (g.kind === 'text') {
      const els = g.fields.map(f => f.el);
      q.fields = g.fields.map(f => isSlider(f.el) ? ({
        id: tag(f.el), slider: true, value: '',
        min: +(f.el.min || f.el.getAttribute('aria-valuemin') || 0), max: +(f.el.max || f.el.getAttribute('aria-valuemax') || 100),
        step: +(f.el.step || f.el.getAttribute('aria-valuestep') || 1) || 1,
        label: (clean(f.el.getAttribute('aria-label')) || (f.el.labels && f.el.labels[0] ? textOf(f.el.labels[0]) : '')
               || (els.length > 1 ? rowLabel(f.el, els, [f.el]) : '')).slice(0, 80),
      }) : ({
        id: tag(f.el),
        label: clean(f.el.getAttribute('placeholder')) || clean(f.el.getAttribute('aria-label'))
               || (f.el.labels && f.el.labels[0] ? textOf(f.el.labels[0]) : '')
               || (els.length > 1 ? (textBetween(b, els[els.indexOf(f.el) - 1], f.el) || rowLabel(f.el, els, [f.el])) : ''),
        value: f.el.isContentEditable ? clean(f.el.innerText) : (f.el.value || ''),
        after: textAfterField(b, f.el, els[els.indexOf(f.el) + 1]),
      }));
      q.answered = q.fields.every(f => f.value.trim());
    } else if (g.kind === 'select') {
      const els = g.rows.map(r => r.el);
      q.rows = g.rows.map(r => {
        const row = {id: tag(r.el), sid: r.sel ? tag(r.sel) : '', label: els.length > 1 ? rowLabel(r.el, els, [r.el, r.sel].filter(Boolean)) : ''};
        if (r.sel) {
          row.options = [...r.sel.options].map((o, i) => ({i, text: clean(o.text),
            ph: i === 0 && (o.value === '' || !/[\p{L}\p{N}]/u.test(clean(o.text)) || /выбер|^-+|choose|select/i.test(clean(o.text)))}));
          const cur = row.options[r.sel.selectedIndex];
          row.value = cur ? cur.text : '';
          row.chosen = !!cur && !cur.ph;
        } else { row.options = []; row.value = textOf(r.el); row.chosen = r.el.hasAttribute('data-qa-dd'); }   // метку ставит скрипт после выбора
        return row;
      });
      q.type = q.rows.length > 1 ? 'match' : 'select';
      q.answered = q.rows.every(r => r.chosen);
      // варианты — одни номера/буквы («1», «2», «А»): ищем рядом расшифровку «1) текст», «2. текст»
      const codes = [...new Set(q.rows.flatMap(r => (r.options || []).filter(o => !o.ph).map(o => o.text)))];
      if (codes.length >= 2 && codes.every(c => /^([0-9]{1,2}|[А-ЯЁA-Z])$/i.test(c))) {
        const legend = {};
        for (let a = lca(els), i = 0; a && a !== document.body && i < 7; a = a.parentElement, i++) {
          // «1) текст», «1. текст», «1<tab>текст» одной строкой
          for (const line of (a.innerText || '').split(/\n+/)) {
            const m = /^\s*([0-9]{1,2}|[А-ЯЁA-Z])\s*[).:\-—–\t]\s*(\S.{2,})$/i.exec(line);
            if (m && codes.includes(m[1]) && !legend[m[1]] && /[\p{L}]{3}/u.test(m[2])) legend[m[1]] = clean(m[2]).slice(0, 220);
          }
          // номер и текст в соседних ячейках (onlinetestpad): ячейка «1», рядом — текст
          for (const c of a.querySelectorAll('td,th,div,span,b,strong,p,li')) {
            if (c.closest('select') || c.childElementCount > 1) continue;
            const code = clean(c.textContent).replace(/[).]$/, '');
            if (!codes.includes(code) || legend[code] || !/^([0-9]{1,2}|[А-ЯЁA-Z])$/i.test(code)) continue;
            const p = c.parentElement;
            const sib = c.nextElementSibling || (p && p !== a && p.childElementCount === 1 ? p.nextElementSibling : null);
            const txt = sib ? clean(sib.innerText) : '';
            if (/[\p{L}]{3}/u.test(txt) && !sib.querySelector('select,input')) legend[code] = txt.slice(0, 220);
          }
          if (Object.keys(legend).length >= Math.ceil(codes.length / 2)) break;
        }
        if (Object.keys(legend).length) q.legend = legend;
      }
    } else {
      q.container = tag(g.box);
      // номер места в своём элементе («1» + «M13») меняется при перестановке — это не часть текста
      const posEl = g.items.map((k, i) => [...k.querySelectorAll('*')].find(e => !e.childElementCount && clean(e.textContent).replace(/[.)]$/, '') === String(i + 1)
        && !clean(textBefore(k, e)) && textExcept(k, [e])));
      const numbered = g.kind === 'order' && posEl.every(Boolean);
      q.items = g.items.map((k, i) => {
        const up = arrow(k, UP_RE), down = arrow(k, DOWN_RE);
        const t = textExcept(k, [up, down, numbered ? posEl[i] : null].filter(Boolean))
          .replace(/^[✥☰≡⋮⠿↕⇅\s]+|[✥☰≡⋮⠿↕⇅\s]+$/g, '') || textOf(k);   // значок-ручка — не текст
        return {id: tag(k), text: t, up: up ? tag(up) : '', down: down ? tag(down) : ''};
      });
      if (g.kind === 'match_drag') {
        q.zones = g.zones.map((z, i) => {
          if (g.zlabels) return {id: tag(z), text: g.zlabels[i]};
          let t = textExcept(z, [...z.querySelectorAll('*')].filter(dragLike));
          if (!t) t = rowLabel(z, g.zones, [z]);
          return {id: tag(z), text: t};
        });
        q.zroot = tag(lca([g.box, ...g.zones]));
        // «A ⇔ ▢», карточки «E», «F»: вместо букв — их расшифровка из списков на странице
        const code = t => (clean(t).match(/^([A-ZА-ЯЁ]|\d{1,2})(?![\p{L}\d])[^\p{L}\d]*$/u) || [])[1] || '';
        const ic = q.items.map(x => code(x.text)), zc = q.zones.map(x => code(x.text)), need = new Set([...ic, ...zc].filter(Boolean));
        if (ic.every(Boolean)) {
          const root = lca([g.box, ...g.zones]), legend = {}; let firstLeg = null;
          for (let a = root.parentElement, i = 0; a && i < 7 && Object.keys(legend).length < need.size; a = a.parentElement, i++)
            for (const c of a.querySelectorAll('td,th,div,span,b,strong,p,li,label')) {
              if (root.contains(c) || c.childElementCount > 1 || !visible(c)) continue;
              const k = clean(c.textContent).replace(/\s*[).:]$/, '');
              if (!need.has(k) || legend[k]) continue;
              for (let p = c, j = 0; p && p !== a && j < 3; p = p.parentElement, j++) {
                const sib = p.nextElementSibling, t = sib ? clean(sib.innerText) : '';
                if (!t) continue;
                if (/[\p{L}\d]{2}/u.test(t) && t.length < 400) { legend[k] = t; firstLeg = firstLeg || c; }
                break;
              }
            }
          if (ic.every(k => legend[k]) && zc.every(k => !k || legend[k])) {
            q.items.forEach((x, i) => { x.code = x.text; x.text = legend[ic[i]]; });
            q.zones.forEach((x, i) => { if (zc[i]) { x.code = zc[i]; x.text = legend[zc[i]]; } });
            let head = '';
            for (let a = firstLeg.parentElement, i = 0; a && a !== document.body && i < 8 && !/[\p{L}]{3}/u.test(head); a = a.parentElement, i++)
              head = clean(textBefore(a, firstLeg)).replace(/\s*Тип (ответа|вопроса)\s*:\s*(\S+\s*){0,3}$/i, '');   // подпись сайта — не вопрос
            q.text = 'Сопоставьте: ' + clean(head).replace(/^Вопрос\s*:\s*/i, '').slice(-300);
          } else if (zc.every(Boolean)) {
            // хотя бы часть текстов — формулы картинками: оставляем буквы и показываем модели снимок
            q.text = 'Сопоставьте буквы (что они значат — на снимке)' + ([...need].filter(k => legend[k]).map(k => ' ' + k + ' — ' + legend[k]).join(';')).slice(0, 700);
            q.qimg = tag(b); q.codesimg = true;
          }
        }
        if (g.zones.length && q.zones.every(z => !z.text)) {
          // слова тащат в пропуски внутри текста: нумеруем их и показываем модели текст с номерами
          q.zones.forEach((z, i) => { z.text = 'Пропуск ' + (i + 1); });
          q.gaps = true;
          const w = document.createTreeWalker(b, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT), parts = [], done = new Set(); let n;
          while ((n = w.nextNode())) {
            const zi = g.zones.findIndex(z => z.contains(n));
            if (zi >= 0) { if (!done.has(zi)) { done.add(zi); parts.push('[Пропуск ' + (zi + 1) + ']'); } continue; }
            if (n.nodeType !== 3 || g.box.contains(n) || !shown(n.parentElement) || n.parentElement.closest('button,script,style,option')) continue;
            const t = clean(n.nodeValue); if (t) parts.push(t);
          }
          q.text = clean(parts.join(' ')).slice(-900);
        }
      }
      q.answered = false;
    }
    out.push(q);
  }

  // Кнопки «Далее» и финальные
  const inConsent = el => {
    for (let a = el, i = 0; a && i < 8; i++, a = a.parentElement) {
      const s = (a.id || '') + ' ' + (typeof a.className === 'string' ? a.className : '');
      if (/cookie|consent|gdpr|\bcmp\b|privacy|fc-dialog/i.test(s)) return true;
      if (i > 0) {
        if (a.querySelector('input[type=radio],input[type=checkbox],select,textarea')) break;   // дошли до самого теста
        const pos = getComputedStyle(a).position, tx = a.innerText || '';
        if ((pos === 'fixed' || pos === 'sticky') && tx.length < 800
            && /cookie|куки|персональн\S* данн|политик\S* конфиденциальн/i.test(tx)) return true;
      }
    }
    return false;
  };
  const navs = [], finals = [];
  for (const el of document.querySelectorAll('button,[role=button],input[type=submit],input[type=button],a,div,span')) {
    if (inTaken(el) || !visible(el)) continue;
    const isBtn = /^(BUTTON|INPUT|A)$/.test(el.tagName) || el.getAttribute('role') === 'button';
    if (!isBtn && !(pointer(el) && !(el.parentElement && pointer(el.parentElement)))) continue;
    const t = clean(el.innerText || el.value);
    if (!t || t.length > 40) continue;
    if (inConsent(el)) continue;   // «Принять» в баннере cookie — не кнопка теста
    const kind = ANSWER_BTN_RE.test(t) ? 'nav' : FINAL_RE.test(t) ? 'final' : NAV_RE.test(t) ? 'nav' : null;
    if (!kind || [...navs, ...finals].some(x => x.el.contains(el) || el.contains(x.el))) continue;
    (kind === 'nav' ? navs : finals).push({el, text: t});
  }
  const btn = x => ({id: tag(x.el), text: x.text, disabled: !!x.el.disabled || x.el.getAttribute('aria-disabled') === 'true'});
  const cm = /(?:вопрос|задание|question)\s*№?\s*(\d{1,3})\s*(?:из|of|\/)\s*\d{1,3}/i.exec(document.body.innerText || '');
  // «Отвеченный ранее вопрос» — сайт сам говорит, что ответ уже есть
  const old = /отвеченный ранее вопрос/i.test(document.body.innerText || '');
  return {questions: out, nav: navs.map(btn), final: finals.map(btn), counter: cm && !old ? cm[1] : ''};
}
"""

# Закрывает всплывающие окна (cookie, подписка, реклама, «Разрешить уведомления»), если они
# не часть теста. Возвращает тексты нажатых кнопок.
_CLOSE_POPUPS_JS = r"""
() => {
  const DECLINE = /^(отклонить|отказаться|только необходимые|только обязательные|нет,? спасибо|не сейчас|позже|не разрешать|закрыть|close|decline|reject|no,? thanks|not now|later|dismiss|×|✕|✖|x)$/i;
  const ACCEPT = /^(понятно|хорошо|ок|ok|принять|согласен|согласна|принимаю|accept|got it|i agree|agree|разрешить все cookie)$/i;
  const vis = el => { const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const W = innerWidth, H = innerHeight, done = [];
  const overlays = [...document.querySelectorAll('body *')].filter(el => {
    const s = getComputedStyle(el);
    if (s.position !== 'fixed' && s.position !== 'sticky' && !(s.position === 'absolute' && +s.zIndex >= 100)) return false;
    if (!vis(el) || el.closest('[data-qa-g]')) return false;
    const r = el.getBoundingClientRect(), t = (el.innerText || '');
    const big = r.width * r.height > W * H * 0.15;
    return big || /cookie|куки|файлы cookie|уведомлени|подпис|реклам|advert/i.test(t + ' ' + (el.className || ''));
  }).filter((el, _, all) => !all.some(o => o !== el && o.contains(el)));
  for (const ov of overlays) {
    // окно самого теста (вопрос, варианты, «Вы уверены?») не трогаем
    if (ov.querySelector('input[type=radio],input[type=checkbox],select,textarea,[role=radio],[role=option],[data-qa-g]')) continue;
    if (/вопрос|question|\d+\s*(из|\/)\s*\d+|заверш|результат/i.test(ov.innerText || '')) continue;
    const btns = [...ov.querySelectorAll('button,[role=button],a,span,div,i,svg')].filter(vis);
    const label = b => ((b.innerText || '').trim() || b.getAttribute('aria-label') || b.getAttribute('title') || '').trim();
    // «X» бывает и логотипом соцсети X (Twitter) в кнопках «поделиться» — такие и любые ссылки наружу не трогаем
    const SOCIAL = /share|social|twitter|x\.com|vk\.com|vkontakte|telegram|t\.me|facebook|whatsapp|ok\.ru|odnoklassniki|viber|pinterest|linkedin|поделит/i;
    const safe = b => {
      let e = b;
      for (let i = 0; e && i < 5; i++, e = e.parentElement) {
        const attrs = [e.getAttribute('class'), e.getAttribute('aria-label'), e.getAttribute('title'),
                       e.getAttribute('href'), e.getAttribute('data-network'), e.getAttribute('data-share')].join(' ');
        if (SOCIAL.test(attrs)) return false;
      }
      const a = b.closest('a[href]');
      if (a) {
        const h = a.getAttribute('href') || '';
        if (!/^(#|javascript:)/i.test(h)) return false;     // ссылка ведёт на страницу — это не «закрыть»
      }
      if (b.closest('[target=_blank]')) return false;
      return true;
    };
    // одиночная буква «x» — крестик, только если это кнопка в верхнем правом углу окна
    const corner = b => { const r = b.getBoundingClientRect(), o = ov.getBoundingClientRect();
      return r.top - o.top < 80 && o.right - r.right < 80 && r.width < 60 && r.height < 60; };
    const ok = b => safe(b) && (!/^x$/i.test(label(b)) || corner(b));
    const pick = btns.find(b => DECLINE.test(label(b)) && ok(b))
      || btns.find(b => /(^|[\s_-])(close|dismiss|modal-close|popup-close)([\s_-]|$)/i.test(b.getAttribute('class') || '') && safe(b))
      || btns.find(b => ACCEPT.test(label(b)) && safe(b));
    if (pick) { pick.click(); done.push(label(pick) || 'закрыть'); }
  }
  return done;
}
"""

# Прокрутка вниз: следующий вопрос на некоторых сайтах появляется, только когда до него долистали
_SCROLL_DOWN_JS = r"""
() => {
  // листаем прокручиваемые блоки ВНУТРИ фрейма теста; документ фрейма — только если таких нет
  let moved = 0;
  for (const el of document.querySelectorAll('div,section,main,form')) {
    const s = getComputedStyle(el);
    if (!/(auto|scroll)/.test(s.overflowY) || el.scrollHeight - el.clientHeight < 40) continue;
    const before = el.scrollTop; el.scrollTop = before + Math.round(el.clientHeight * 0.8);
    moved += el.scrollTop - before;
  }
  if (!moved) { const b = scrollY; window.scrollBy(0, Math.round(innerHeight * 0.8)); moved = scrollY - b; }
  return moved;
}
"""

# Индикатор прогресса «3 из 15», «Вопрос 3/15», «Чертёж 3/5» → [текущий, всего] (максимум по странице)
_PROGRESS_JS = r"""
() => {
  const t = document.body ? document.body.innerText : '';
  const re = /(вопрос|задани[ея]|чертёж|чертеж|шаг|страниц[аы]|question|step|page)?\s*(\d{1,3})\s*(из|of|\/)\s*(\d{1,3})(?!\d)/gi;
  let m, best = null;
  while ((m = re.exec(t))) {
    const before = t.slice(Math.max(0, m.index - 4), m.index);
    const a = +m[2], b = +m[4];
    if (b < 3 || b > 300 || a < 1 || a > b) continue;
    if (/(^|\s)на\s*$/i.test(before)) continue;           // «Оценить на 1 из 10»
    // «Результат: 4 из 6 баллов», «Правильных ответов: 4 из 6» — это итог, а не номер вопроса
    if (/^\s*(балл|очк|правильн|верн)/i.test(t.slice(m.index + m[0].length, m.index + m[0].length + 12))) continue;
    if (/(результат|балл\S*|верн\S*|ответов|набрали)\s*:?\s*$/i.test(t.slice(Math.max(0, m.index - 24), m.index))) continue;
    if (!m[1] && m[3] === '/' && !/\s\/\s/.test(m[0])) continue;  // «2/3» без слова — может быть дробь
    if (!best || b > best[1] || (b === best[1] && a > best[0])) best = [a, b];
  }
  return best;
}
"""

# Кнопки перехода с необычным текстом («Проверить пересечение», «К чертежу 2»), например в карточке
# разбора между частями теста. Без финальных, «начать заново», «поделиться» и т.п.
_CONTINUE_JS = r"""
() => {
  const BAD = /изменить|пропустить|предыдущ|skip|previous|change answer|^(далее|дальше|вперед|вперёд|ответить|next)|результат|итог|отправ|заверш|законч|finish|submit|заново|ещё раз|еще раз|повтор|restart|again|назад|back|поделит|скопир|ссылк|шаблон|оцен|войти|вход|регистр|подпис|скачать|печат|share|copy|login|сделано на|webask|cookie|меню|закрыть|начать|пройти тест/i;
  const SITE = 'header,nav,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[class*=share],[class*=social],[class*=comment]';
  const vis = el => { const r = el.getBoundingClientRect(); if (r.width < 20 || r.height < 12) return false;
    const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  document.querySelectorAll('[data-qa-c]').forEach(e => e.removeAttribute('data-qa-c'));
  const out = []; let i = 0;
  for (const el of document.querySelectorAll('button,[role=button],input[type=button],input[type=submit]')) {
    if (!vis(el) || el.disabled || el.closest(SITE) || el.closest('[data-qa-g]')) continue;
    const t = ((el.innerText || el.value || '') + '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 50 || !/[\p{L}]{3}/u.test(t) || BAD.test(t)) continue;
    if (out.some(o => o.el.contains(el) || el.contains(o.el))) continue;
    el.setAttribute('data-qa-c', 'c' + i); out.push({el, id: 'c' + (i++), text: t.replace(/\s*enter$/i, '')});
  }
  return out.map(o => ({id: o.id, text: o.text}));
}
"""

# Последний вариант вопроса ниже экрана — долистать до него (вдруг ниже есть ещё варианты)
_REVEAL_JS = r"""
(id) => {
  const e = document.querySelector('[data-qa="' + id + '"]');
  if (!e) return false;
  const r = e.getBoundingClientRect();
  if (r.bottom <= innerHeight && r.top >= 0) return false;
  e.scrollIntoView({block: 'nearest'});
  return true;
}
"""

# Номера-метки на вариантах для снимка (on=true) и их удаление (on=false)
_BADGES_JS = r"""
([ids, on]) => {
  document.querySelectorAll('.qa-badge').forEach(b => b.remove());
  if (!on) return 0;
  ids.forEach((id, i) => {
    const e = document.querySelector('[data-qa="' + id + '"]');
    if (!e) return;
    const r = e.getBoundingClientRect(), b = document.createElement('div');
    b.className = 'qa-badge'; b.textContent = String(i + 1);
    Object.assign(b.style, {position: 'absolute', left: (r.left + scrollX - 6) + 'px', top: (r.top + scrollY - 6) + 'px',
      background: '#d00', color: '#fff', font: 'bold 18px sans-serif', padding: '1px 7px', borderRadius: '12px',
      zIndex: 2147483647, pointerEvents: 'none'});
    document.body.appendChild(b);
  });
  return ids.length;
}
"""

# Фреймы рекламы и счётчиков — тестов там не бывает, разбирать их незачем (это самое медленное)
_AD_FRAME_RE = re.compile(
    r"doubleclick|googlesyndication|googleads|adservice|adfox|adriver|an\.yandex|yandex\.\w+/(ads|an|metrika)|"
    r"mc\.yandex|criteo|adnxs|smartadserver|tns-counter|top-fwz|rtb|/ads?/|/adv/|banner|recaptcha|"
    r"vk\.com/(widget|rtrg)|ok\.ru/(dk|widget)|facebook\.com/plugins|youtube\.com/embed|player\.", re.I)

_OPTION_STATE_JS = r"""
(ids) => {
  const st = k => { const s = getComputedStyle(k); return s.backgroundColor + '|' + s.color + '|' + s.fontWeight + '|' + s.textDecorationLine; };
  // выделение без классов: стиль отличается от большинства соседей (полосатые строки не в счёт)
  const differs = e => {
    const p = e.parentElement; if (!p || e.matches(':hover')) return false;
    const all = [...p.children].filter(k => k.tagName === e.tagName);
    const op = k => parseFloat(getComputedStyle(k).opacity);
    if (all.length >= 2 && all.some(k => op(k) < 0.7) && op(e) >= 0.9) return true;
    if (all.length < 3) return false;
    const ss = all.map(st);
    if (ss[0] !== ss[1] && ss.every((s, i) => s === ss[i % 2])) return false;
    const counts = new Map(); ss.forEach(s => counts.set(s, (counts.get(s) || 0) + 1));
    const [top, n] = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
    return n > all.length / 2 && st(e) !== top;
  };
  return ids.map(id => {
    const e = id && document.querySelector('[data-qa="' + id + '"]');
    if (!e) return null;
    if (e.matches('input[type=radio],input[type=checkbox]')) return e.checked;
    const c = e.getAttribute('class') || '';
    return e.getAttribute('aria-checked') === 'true' || e.getAttribute('aria-selected') === 'true'
      || e.getAttribute('aria-pressed') === 'true' || /(^|[\s_-])(active|selected|checked|chosen|picked|sel|marked|highlighted|highlight|hilite|correct|incorrect|wrong|right|success|error|danger|fail|failed)([\s_-]|$)/i.test(c)
      || !!e.querySelector('input:checked') || differs(e);
  });
}
"""

# Пары кликами. Страница перерисовывает кнопки после каждого клика и дописывает к ним номера («Лапласа1»),
# поэтому элемент каждый раз ищем заново по исходному тексту. mode: find — найти и пометить, mark — запомнить пары
_PAIRS_JS = r"""
([boxId, tagName, left, right, mode, side, i, newId]) => {
  const root = document.querySelector('[data-qa="' + boxId + '"]') || document.body;
  const norm = s => (s || '').replace(/[\s\u2061-\u2064]+/g, '');
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  const bare = e => { const c = e.cloneNode(true); return norm(c.textContent); };
  const flat = s => norm(s).replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ⁺⁻₀-₉]/g, c => ({'ⁿ':'n','⁺':'+','⁻':'−'}[c] || String('⁰¹²³⁴⁵⁶⁷⁸⁹'.indexOf(c) >= 0 ? '⁰¹²³⁴⁵⁶⁷⁸⁹'.indexOf(c) : '₀₁₂₃₄₅₆₇₈₉'.indexOf(c)))).replace(/[\^_()]/g, '');
  const all = [...root.querySelectorAll(tagName)].filter(vis);
  const find = (list, k, last) => {
    const want = flat(list[k]), others = [...left, ...right].map(flat).filter(t => t !== want);
    const fit = e => { const t = flat(bare(e)); if (t === want) return 2;
      return !others.includes(t) && t.includes(want) && t.length <= want.length + 4 ? 1 : 0; };
    const best = Math.max(0, ...all.map(fit)); if (!best) return null;
    const hits = all.filter(e => fit(e) === best);
    return last ? hits[hits.length - 1] : hits[0];
  };
  if (mode === 'find') {
    const e = side === 'l' ? find(left, i, false) : find(right, i, true);
    if (!e) return null;
    e.setAttribute('data-qa', newId);
    return newId;
  }
  if (mode === 'state') { const c = document.body.cloneNode(true);
    c.querySelectorAll('*').forEach(e => [...e.attributes].forEach(a => { if (a.name.startsWith('data-qa')) e.removeAttribute(a.name); }));
    return c.innerHTML; }
  const els = [...left.map((_, k) => find(left, k, false)), ...right.map((_, k) => find(right, k, true))].filter(Boolean);
  let a = els[0]; while (a && !els.every(e => a.contains(e))) a = a.parentElement;
  if (a && a !== document.body) a.setAttribute('data-qa-pairs', JSON.stringify({l: left, r: right, tag: tagName, done: mode === 'done'}));
  return true;
}
"""

# Перетаскивание в места: после каждого броска страница может нарисовать всё заново — ищем карточку по тексту,
# а место по номеру среди мест. Возвращает [id карточки, id места, карточка уже на месте?]
_DRAG_FIND_JS = r"""
([rootId, text, zi, total, prefix, ZSEL]) => {
  const root = document.querySelector('[data-qa="' + rootId + '"]'); if (!root) return null;
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  if (window.__qaSlotSel) ZSEL += ',' + window.__qaSlotSel;
  let zs = [...root.querySelectorAll(ZSEL)].filter(vis); zs = zs.filter(z => !zs.some(o => o !== z && z.contains(o)));
  if (zs.length !== total) {
    const by = {};
    for (const z of zs) { const r = z.getBoundingClientRect(), k = Math.round(r.width / 4) + 'x' + Math.round(r.height / 4); (by[k] = by[k] || []).push(z); }
    zs = Object.values(by).find(l => l.length === total) || [];
    if (!zs.length) return null;
  }
  const z = zs[zi], same = [...root.querySelectorAll('*')].filter(e => vis(e) && !zs.includes(e) && norm(e.innerText) === norm(text));
  const it = same[same.length - 1];
  if (!it) return norm(z.innerText).includes(norm(text)) ? ['', '', true] : null;
  it.setAttribute('data-qa', prefix + 'i'); z.setAttribute('data-qa', prefix + 'z');
  return [prefix + 'i', prefix + 'z', z.contains(it)];
}
"""
_ZONE_SEL = ("[class*=drop],[class*=slot],[class*=zone],[class*=basket],[class*=bucket],"
             "[data-drop],[data-droppable]")   # то же, что ZONE_SEL в разборе страницы

_READ_ORDER_JS = r"""
(id) => {
  const box = document.querySelector('[data-qa="' + id + '"]');
  if (!box) return null;
  return [...box.children].filter(k => k.getBoundingClientRect().height > 1 && !/sortable-(ghost|chosen|drag)/.test(k.className || ''))
    .map(k => k.getAttribute('data-qa') || '');
}
"""

_IN_ZONE_JS = r"""
([itemId, zoneId, itemText]) => {
  const z = document.querySelector('[data-qa="' + zoneId + '"]');
  const it = document.querySelector('[data-qa="' + itemId + '"]');
  if (!z) return false;
  if (it && z.contains(it)) return true;
  return (z.innerText || '').replace(/\s+/g, ' ').includes(itemText);
}
"""

_HTML5_DRAG_JS = r"""
([s, d, up]) => {
  const a = document.querySelector('[data-qa="' + s + '"]'), b = document.querySelector('[data-qa="' + d + '"]');
  if (!a || !b) return false;
  const dt = new DataTransfer();
  const r = b.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height * (up ? 0.25 : 0.75);
  const fire = (el, type) => el.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: dt, clientX: x, clientY: y}));
  fire(a, 'dragstart'); fire(b, 'dragenter'); fire(b, 'dragover'); fire(b, 'drop'); fire(a, 'dragend');
  return true;
}
"""

# Пункты открытого самодельного списка: mark — запомнить, что видно ДО открытия; list — новые пункты
_POPUP_JS = r"""
([mode, prefix]) => {
  const sel = '[role=option],[role=menuitem],[role=menuitemradio],.select2-results__option,[class*="option"],.dropdown-item,li';
  const out = [];
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  // что было видно ДО открытия списка: всё новое — его пункты, как бы они ни назывались
  if (mode === 'mark') { window.__qaSeen = new WeakSet(); for (const e of document.body.querySelectorAll('*')) if (seen(e)) window.__qaSeen.add(e); }
  if (mode === 'search') { const a = document.activeElement;
    const f = a && a.matches('input') && window.__qaSeen && !window.__qaSeen.has(a) ? a
      : [...document.querySelectorAll('input:not([type]),input[type=text],input[type=search]')].find(e => window.__qaSeen && !window.__qaSeen.has(e) && seen(e));
    if (!f) return []; f.setAttribute('data-qa', prefix + 'find'); return [{id: prefix + 'find', text: ''}]; }
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none') continue;
    if (mode === 'mark') { el.setAttribute('data-qa-pre', '1'); continue; }
    if (el.hasAttribute('data-qa-pre') || el.querySelector(sel)) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 200) continue;
    let id = el.getAttribute('data-qa');
    if (!id) { id = prefix + out.length; el.setAttribute('data-qa', id); }
    out.push({id, text: t});
  }
  if (mode === 'mark') return [];
  document.querySelectorAll('[data-qa-pre]').forEach(e => e.removeAttribute('data-qa-pre'));
  if (!out.length && window.__qaSeen) {
    const fresh = [...document.body.querySelectorAll('*')].filter(e => !window.__qaSeen.has(e) && seen(e)
      && getComputedStyle(e).cursor === 'pointer' && !/^(INPUT|SVG|PATH|IMG)$/i.test(e.tagName));
    for (const el of fresh) {
      if (fresh.some(x => x !== el && el.contains(x))) continue;
      const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!t || t.length > 200) continue;
      const id = prefix + 'n' + out.length; el.setAttribute('data-qa', id); out.push({id, text: t});
    }
  }
  return out;
}
"""

_ANY_VISIBLE_JS = r"""
(ids) => ids.some(id => { const e = document.querySelector('[data-qa="' + id + '"]');
  return !!e && e.getBoundingClientRect().height > 1 && getComputedStyle(e).visibility !== 'hidden'; })
"""

_TYPE_NAMES = {
    "single": "один ответ",
    "multi": "несколько ответов — перечисли ВСЕ верные",
    "text": "ввод ответа",
    "select": "выбор из списка",
    "grid": "таблица — в КАЖДОЙ строке выбери один столбец: values=['строка → столбец', ...] для ВСЕХ строк",
    "match": "сопоставление — values=['строка → вариант', ...] для ВСЕХ строк",
    "order": "порядок — перечисли ВСЕ элементы в правильном порядке",
    "pairs": "соедини пары — values=['левое → правое', ...] для ВСЕХ элементов слева",
    "match_drag": "сопоставление перетаскиванием — values=['элемент → место', ...]",
}

# Признаки задачи, где размышления реально помогают: расчёты, формулы, логика, грамматический разбор
_REASONING_RE = re.compile(
    r"\d\s*[-+×x*/:^=]\s*\d|[=<>≤≥√∫∑π^²³]|\b(sin|cos|tg|ctg|log|lg|ln|lim)\b"
    r"|вычисл|посчита|найд\w* (знач|корн|площ|объ[её]м|периметр|скорост|производн|сумм|разност|произвед|частн)"
    r"|реши|решени|уравнен|неравенств|производн|интеграл|предел|функци|корень|корн|дроб|процент|вероятност"
    r"|скорост|площад|объ[её]м|периметр|градус|степен|логарифм|матриц|вектор|последовательност|прогресси"
    r"|сколько (будет|всего|раз|получ)|во сколько|на сколько|чему равн|логик|закономерност|если .{0,60}то"
    r"|задач|определи\w* (тип|вид)|разбор|спряжени|склонени|синтаксич|морфолог",
    re.I,
)
# По-настоящему сложное: высшая математика, геометрия, уравнения, логика, вероятность.
# «Сколько будет 7 + 5» и «какое число после 14» сюда НЕ попадают.
_HARD_RE = re.compile(
    r"производн|интеграл|\bпредел(?!ите)\w*|\blim\b|логарифм|\b(log|lg|ln|sin|cos|tg|ctg|arc\w+)\b|уравнен|неравенств"
    r"|\bфункци[яиюей]\b|вероятност|прогресси|матриц|вектор|докаж|противореч"
    r"|закономерн|комбинатор|сочетани|перестанов"
    r"|\blog[₀-₉]+.*\blog[₀-₉]"
    r"|\b[xyz]\s*[=+\-*/^²³]|[=+\-*/]\s*[xyz]\b|[∫∑]",
    re.I,
)
# Школьные темы (дроби, проценты, геометрия): сами по себе не сложные — «площадь квадрата со стороной 9»
# решается сразу. Размышления — только если и само вычисление непростое (см. _calc_complexity).
_TOPIC_RE = re.compile(
    r"процент|\bкор(ень|ня|нем|не|ни)\b|√|степен|дроб|модул\w* числ|треугольн\w*|\bугол\b|\bугл[аыуом]\w*\b|окружн"
    r"|параллел|перпендикул|площад|объ[её]м|периметр|диагонал|радиус|диаметр|медиан|биссектр|трапец|ромб"
    r"|делител|кратн|\bНОД\b|\bНОК\b|[²³π]", re.I)
_OP = r"[-+×x*/:−÷·⋅]"
# Слова, сложные только рядом с числами: «скорость 60 км/ч» — задача, «скоростные способности» — нет
_HARD_SOFT_RE = re.compile(r"скорост|степен|достаточно|следует|логическ|если .{0,80}то", re.I)
LAST_ACTION = {"failed": False}   # последний answer / click не удался — следующий шаг с размышлениями


def _msg_text(m) -> str:
    c = getattr(m, "content", "")
    if isinstance(c, str):
        return c
    return " ".join(getattr(p, "text", "") or "" for p in (c or []))


_NEXT_STEP_RE = re.compile(r"\s*(следующ\w* шаг|далее нужно|теперь нужно)\s*[-—:–]?[^.\n]*\.?", re.I)


def _truncated_json(e: Exception) -> bool:
    s = str(e)
    return "EOF while parsing" in s or ("json_invalid" in s and "Invalid JSON" in s)


def _thinking_loops(text: str) -> bool:
    """Модель повторяет один и тот же кусок рассуждений по кругу."""
    t = " ".join(text[-6000:].split())
    if len(t) < 900:
        return False
    tail = t[-90:]
    return t.count(tail) >= 3


def _think_decision(messages) -> tuple[bool | str, str]:
    """(думать ли на этом шаге, почему)."""
    if THINK != "auto":
        return THINK, "задано в настройках"
    recent = " ".join(_msg_text(m) for m in messages[-3:])
    if LAST_ACTION["failed"]:
        return True, "прошлое действие не удалось"
    shown = DRIVER.shown if DRIVER.ready else []
    if not shown:
        return False, "вопросов на экране нет — навигация"
    real = [(n, q) for n, q in enumerate(shown, 1) if not DRIVER.is_opinion(n)]
    if not real:
        if PERSONA:
            return True, "тест-личность — обдумываю ответ в образе персонажа"
        return False, "тест-личность — правильного ответа нет"
    for n, q in real:
        if _matrix_facts(q["text"]) and not re.search(r"\bкак(?:им)?\b|способ|метод|помощ", q["text"], re.I):
            if len(real) == 1:
                return False, "определитель и миноры уже посчитал скрипт"
            continue
        if q.get("textimg") or q.get("codesimg") or q.get("pic_read"):
            return True, f"В{n} — условие на картинке: прочитать и решить по шагам"
    if ("Результаты поиска" not in recent and VERIFY_BY_SEARCH and SEARCH_ENABLED
            and SEARCH_STATE["since_answer"] == 0 and SEARCH_STATE["total"] < MAX_SEARCHES_PER_TEST
            and any(DRIVER.verify_query(n) for n, _ in real)):
        # скрипт всё равно заменит ответ поиском — размышлять до поиска бесполезно (лишние 5–50 сек)
        return False, "сначала поиск в интернете, размышления — после него"
    for n, q in real:
        if _NEG_Q_RE.search(q["text"]) and q["type"] in ("single", "multi"):
            # «В каком варианте ошибка / что лишнее / кроме…» — без размышлений модель пробегает глазами и
            # пишет «все верны»; с размышлениями проверяет каждый вариант по отдельности
            return True, f"В{n} — найти ошибку / лишнее: проверить каждый вариант"
    if "Результаты поиска" in recent:
        if any(_LIT_ANALYSIS_RE.search(q["text"]) for _, q in real):
            return True, "смысловой вопрос — сверяю найденное с вариантами"
        if any(q["type"] == "multi" for _, q in real):
            return True, "несколько верных — сверяю каждый вариант с найденным"
        return False, "ответ берётся из найденного в интернете"
    if all(DRIVER.in_notes(q) or (DRIVER.notes_whole and q["type"] in ("order", "match_drag")) for _, q in real):
        # найти место в конспекте модель может и сразу; думать — где надо сопоставить даты, посчитать, проверить варианты
        if any(q["type"] in ("order", "multi", "match_drag") or re.search(r"\d", _Q_NUM_RE.sub("", q["text"])) for _, q in real):
            return True, "собираю ответ по конспекту"
        return False, "ответ есть в конспекте"
    for n, q in real:
        why = _hard_reason(q)
        if why:
            return True, f"В{n} — {why}"
    for n, q in real:
        if _LIT_ANALYSIS_RE.search(q["text"]):
            return True, f"В{n} — анализ текста (смысл / приём)"
    calc = sum(1 for _, q in real if DRIVER._is_calc(q))
    if calc >= 2:
        # несколько задач за один ответ: без размышлений модель путается в арифметике (240/12 → «24»)
        return True, f"{calc} расчёта(ов) на шаге — считаю по шагам"
    if calc:
        return False, "простой расчёт — справится без размышлений"
    return False, "вопрос на знание — при сомнении сработает поиск"


def _calc_complexity(text: str) -> str | None:
    """Насколько тяжело само вычисление: None — в уме за один шаг."""
    t = _Q_NUM_RE.sub("", text)          # «13 У прямоугольника…» — номер вопроса не число задачи
    ops = len(re.findall(rf"[\d)]\s*{_OP}\s*(?=[\d(])", re.sub(r"\b\d+/\d+\b", "7", t)))  # дробь 3/8 — число, не деление
    if ops >= 3:
        return "многошаговый расчёт"
    if re.search(rf"\d{{2,}}(?:[.,]\d+)?\s*[×x*/:÷·⋅]\s*\d{{2,}}", t):
        return "громоздкий расчёт"                                 # 864 ÷ 24, 36 × 25
    if re.search(rf"\d{{4,}}\s*[-+−]\s*\d{{3,}}|\d{{3,}}\s*[-+−]\s*\d{{4,}}", t):
        return "громоздкий расчёт"                                 # 4800 − 2756
    fr = re.findall(r"\b\d+/(\d+)\b", t)
    if len(fr) >= 2 and len(set(fr)) > 1:
        return "дроби с разными знаменателями"
    if re.search(r"\d+[.,]\d+\s*[×x*/:÷·⋅]\s*\d+[.,]\d+", t):
        return "действия с десятичными дробями"
    return None


def _hard_reason(q: dict) -> str | None:
    """Почему вопрос сложный (нужны размышления) или None для простого."""
    text = q["text"]
    opts = " ".join(o["text"] for o in q.get("options", []))
    text = _Q_NUM_RE.sub("", text)
    if _is_cipher_task(text):
        return "шифр: расшифровать по правилу"
    if _MUSIC_RE.search(text) and not _music_facts(text):
        return "теория музыки: построить по правилу"
    if _LOGIC_RE.search(text):
        return "логическая формула: проверить по шагам"
    if _is_board_task(q):
        return "позиция на доске: проверить ходы по картинке"
    m = _HARD_RE.search(text + " " + opts)
    if m:
        return f"сложная задача («{m.group(0).strip()}»)"
    cx = _calc_complexity(text)
    if cx:
        return cx
    m = _TOPIC_RE.search(text)
    if m and len(re.findall(r"\d+(?:[.,/]\d+)?", text)) >= 3:
        return f"задача по теме «{m.group(0).strip()}» с несколькими данными"
    m = _HARD_SOFT_RE.search(text)
    if m and re.search(r"\d", text) and not re.fullmatch(r"\D*\d{1,2}\D*", text):
        return f"сложная задача («{m.group(0).strip()}»)"
    nums = re.findall(r"\d+(?:[.,]\d+)?", text)
    if re.search(r"(?:делител|кратн)\w*\s+чисел|\bНО[ДК]\b", text) and sum(len(x) > 1 for x in nums) >= 2:
        return "общий делитель / кратное — считаю по шагам"
    if len(nums) >= 2 and (len(re.findall(r"\d\s*%", text)) >= 2 or re.search(r"\bКПД\b", text)):
        return "задача на проценты / КПД"
    if (len(text) > 140 and len(nums) >= 2) or (len(text) > 60 and len(nums) >= 3):
        return "текстовая задача"
    return None


def _short(s: str, n: int = 90) -> str:
    s = (s or "").lstrip("…").strip()
    return s if len(s) <= n else s[:n] + "…"


_ACUTE = "\u0301"
_VOWELS = "аеёиоуыэюяaeiouy"


def _stress_pos(word: str) -> tuple[str, int] | None:
    """«квартАл» → ('квартал', 5): основа (ё→е, строчные) и позиция ударной гласной."""
    for i, ch in enumerate(word):
        if i and ch.isupper() and ch.lower() in _VOWELS:
            return word.lower().replace("ё", "е"), i
    return None


def _stress_from_text(text: str, options: list[str]) -> str | None:
    """Какой вариант ударения подтверждает текст выдачи (кварта́л, квартАл, свёкла)."""
    want = {}
    for o in options:
        sp = _stress_pos(o.strip())
        if sp:
            want.setdefault(sp[0], {})[sp[1]] = o
    if len(want) != 1:
        return None
    base, variants = next(iter(want.items()))
    votes = dict.fromkeys(variants, 0)
    for w in re.findall(r"[А-Яа-яЁё\u0301]+", text):
        plain = w.replace(_ACUTE, "")
        if plain.lower().replace("ё", "е") != base:
            continue
        pos = None
        if _ACUTE in w:
            pos = w.index(_ACUTE) - 1
        elif (sp := _stress_pos(plain)) and sum(c.isupper() for c in plain[1:]) == 1:
            pos = sp[1]
        elif "ё" in plain.lower():
            pos = plain.lower().index("ё")
        if pos in votes:
            votes[pos] += 1
    ranked = sorted(votes.items(), key=lambda kv: -kv[1])
    if ranked[0][1] >= 1 and (len(ranked) == 1 or ranked[0][1] >= 2 * ranked[1][1]):
        return variants[ranked[0][0]]
    return None


_OPINION_CORE_RE = re.compile(
    r"(?<!\w)(ты|тебе|тебя|тобой|твой|твоя|твоё|твое|твои|вы|вам|вас|ваш|ваша|ваше|ваши)(?!\w)"
    r"|любим|предпочита|нравится", re.I)
# «Как ты думаешь…», «знаете ли вы…» — так спрашивают и в школьных тестах на знание: это не про вкусы
_KNOW_PHRASE_RE = re.compile(
    r"как\s+(?:ты|вы)\s+(?:думаешь|думаете|считаешь|считаете|полагаешь|полагаете)"
    r"|(?:ты|вы)\s+(?:знаешь|знаете|помнишь|помните)|знаешь\s+ли\s+ты|знаете\s+ли\s+вы"
    r"|(?:ли|бы)\s+(?:ты|вы)\s+(?:узна|определ|назва|ответ|смог|сможе)", re.I)


class _OpinionMatcher:
    """Вопрос о самом отвечающем (вкусы, характер), а не на знание."""
    def search(self, text: str):
        return _OPINION_CORE_RE.search(_KNOW_PHRASE_RE.sub(" ", text or ""))


_OPINION_RE = _OpinionMatcher()
# Весь тест — опрос / тест-личность (по заголовку): правильных ответов нет ни в одном вопросе
_OPINION_TEST_RE = re.compile(
    r"тест\w*\s+на\s+(?:\w+\s+)?(?:взгляд|характер|личност|темперамент|тип\b|типаж|совместим|интроверт|экстраверт|"
    r"самооценк|стресс|тревожн|лидерств|профорие|профессию)|кто\s+ты|какой\s+ты|какая\s+ты|кем\s+ты|"
    r"тест[- ]личност|психологическ\w*\s+тест|\bопрос\b|анкет|"
    r"психотип|(?:тип|портрет|склад|черт)\w*\s+(?:твоей\s+|вашей\s+)?личност|соционик|акцентуац", re.I)
# форма регистрации / анкета участника: правильного ответа нет — искать в интернете нечего
_REG_FORM_RE = re.compile(r"регистрац|фамили\w*|\bимя\b|\bваш\s+(?:пол|возраст)|укажите\s+(?:\w+\s+)?(?:возраст|пол|класс)", re.I)
_STRESS_RE = re.compile(r"[а-яё][АЕЁИОУЫЭЮЯ]")   # «звОнит»: заглавная гласная внутри слова = ударение
_VERIFY_Q_RE = re.compile(r"ударени|как правильно|пишется|слитно|раздельно|написани|правописани", re.I)
# Год / дата / век — модель «уверенно» называет разные годы от прогона к прогону: проверяем поиском
_DATE_Q_RE = re.compile(
    r"в как\w* год|как\w* год[ау]?\b|с как\w* год|в как\w* век|как\w* век|когда\s+(был|была|было|были|произош|"
    r"начал|закончил|основан|создан|принят|написан|родил|умер|вышл|вышел|открыт|построен)|\bдат[аеуы]\b", re.I)
_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b|осталось[^.]{0,30}", re.I)
class _PairSplitter:
    """«левое → правое». Стрелка важнее знака «=»: в «∇²φ = 0 → Лапласа» он часть уравнения."""
    _arrow = re.compile(r"\s*(?:→|->|=>|⇒)\s*")
    _any = re.compile(r"\s*(?:→|->|=>|⇒|=)\s*")

    def _re(self, s: str):
        return self._arrow if self._arrow.search(s) else self._any

    def search(self, s: str):
        return self._any.search(s)

    def split(self, s: str, maxsplit: int = 0):
        return self._re(s).split(s, maxsplit=maxsplit)


_PAIR_RE = _PairSplitter()


def _clean(s: str) -> str:
    return " ".join((s or "").split()).strip(" '\"«»“”")


_META_TAIL_RE = re.compile(r"\s*(Автор|Источник|Теги|Категория)\s*:.*$", re.I)


def _clean_qtext(t: str) -> str:
    """Текст вопроса без шапки сайта (меню, таймер, «1 из 8») и подписей «Автор: … Источник: …»."""
    t = (t or "").strip()
    m = list(re.finditer(r"\b\d+\s*(?:из|/|of)\s*\d+\b", t))
    if m and re.search(r"\d\d:\d\d|Вход|Тесты|Меню|Главная", t[:m[-1].start()]):
        rest = t[m[-1].end():].strip()
        if len(rest) >= 8:
            t = rest
    # над вопросом прихватились вступление и соседние задания — оставляем с последнего «Задание N.»
    m = list(re.finditer(r"(?:^|(?<=[\s.!?…]))(?:Задание|Вопрос|Задача)\s*№?\s*\d{1,3}\s*[.:)]\s*(?=\S)", t))
    if m and m[-1].start() > 0 and len(t) - m[-1].end() >= 12:
        t = t[m[-1].start():]
    # служебные подписи сайта: «Тип ответа: Одиночный выбор • с выбором одного…», «Отвеченный ранее вопрос…»
    t1 = re.sub(r"\s*(?:Тип (?:ответа|вопроса)\s*:|Отвеченный ранее вопрос|Вы можете изменить (?:ваш|свой) ответ).*$", "", t, flags=re.S)
    # «Тест 2 Вопрос 1 из 10 ПРОПУЩЕНО: 0 Вопрос: …» — шапка до подписи не нужна
    t1 = re.sub(r"^(?:.*?\b\d+\s*(?:из|/)\s*\d+.{0,40}?)?Вопрос\s*:\s*", "", t1, flags=re.S).strip()
    if len(t1) >= 8:
        t = t1
    m0 = re.match(r"(\d{1,3})\s*[.)]\s", t)
    if m0:
        nx = list(re.finditer(rf"\s{int(m0[1]) + 1}\s*[.)]\s+(?=[А-ЯЁA-Z«])", t))
        if nx and len(t) - nx[-1].end() >= 12:
            t = t[nx[-1].start():].strip()
    t2 = _META_TAIL_RE.sub("", t).strip()
    return t2 if len(t2) >= 5 else t


# Кнопки, которые НЕ ведут к следующему вопросу: разбор, результат, повтор, соцсети
_NOT_CONTINUE_RE = re.compile(r"показать|посмотреть|ответы|результат|разбор|заново|ещё раз|еще раз|снова|"
                              r"повтор|поделит|изменить|пропустить|предыдущ|отправ|заверш|законч|сдать|finish|submit|скачать|печать|распечат|войти|регистр", re.I)
_RESULT_PAGE_RE = re.compile(r"результат\s*:?\s*\d{1,3}(?:[.,]\d{1,2})?\s*%|ваш результат|результат теста|результаты теста|результат онлайн теста|мой результат|"
                             r"вы набрали|набрано|баллов из|"
                             r"\d+\s*балл\w*\s*из|правильных ответов|верных ответов|вы ответили правильно|правильно ответили на|"
                             r"\d+\s*из\s*\d+\s*(?:правильн|верн)|(?:правильн|верн)\w*[^\d\n]{0,40}\d+\s*(?:из|/)\s*\d+|"
                             r"тест (не )?(пройден|сдан)|тест (завершен|завершён)|спасибо за (прохождение|участие|ответы)", re.I)


_HINT_ONLY_RE = re.compile(r"^\W*(выберите|отметьте|укажите)\s+(один|одно|несколько|все|\d+)\s+(вариант|ответ)\w*\W*$", re.I)
_NEED_RE = re.compile(r"(выберите|отметьте|укажите)\s+(\d+)\s+(вариант|ответ|правильн)", re.I)


def _drop_duplicate_drag(qs: list) -> list:
    """Сопоставление со списками (select) и тот же блок, распознанный ещё и как перетаскивание:
    сайт даёт оба способа (onlinetestpad). Списки надёжнее — перетаскивание убираем."""
    rows = [{_norm(r.get("label", "")) for r in q.get("rows", [])} for q in qs if q["type"] in ("match", "select", "grid")]
    if not rows:
        return qs
    out = []
    for q in qs:
        if q["type"] == "match_drag":
            zs = {_norm(z.get("text", "")) for z in q.get("zones", [])}
            if zs and any(len(zs & r) >= max(2, 0.6 * len(zs)) for r in rows):
                continue
        out.append(q)
    return out


_MOVE_BTN_RE = re.compile(r"\W*(вверх|вниз|выше|ниже|up|down|move up|move down|[↑↓▲▼⬆⬇])\W*", re.I)


def _drop_move_buttons(qs: list) -> list:
    """Кнопки «Вверх | Вниз» у строк списка «расставьте по порядку» — не отдельные вопросы.
    Настоящий вопрос с такими ответами («Куда направлена сила?») остаётся: у него свой текст."""
    order = {_norm(q["text"]) for q in qs if q["type"] == "order"}
    return [q for q in qs if not (q["type"] in ("single", "multi") and _norm(q["text"]) in order and q.get("options")
                                  and all(_MOVE_BTN_RE.fullmatch(o["text"]) or not o["text"].strip() for o in q["options"]))]


def _is_result_widget(q: dict) -> bool:
    """«Верных ответов: 20 из 20» + кнопки «Показать ответы | Пройти ещё раз» — это экран результата, не вопрос."""
    opts = [o["text"] for o in q.get("options", [])]
    if q.get("type") not in ("single", "multi") or not opts:
        return False
    nav_opts = all(_NOT_CONTINUE_RE.search(o) or re.search(r"пройти|начать|в начало|на главную|поделиться", o, re.I)
                   for o in opts)
    if nav_opts and (_RESULT_PAGE_RE.search(q["text"]) or _SCORE_RE.search(q["text"]) or len(opts) <= 3):
        return True
    return bool(_RESULT_PAGE_RE.search(q["text"])) and nav_opts


def _merge_hint_questions(qs: list) -> list:
    """WebAsk: «2 Легкоатлетический вид… Выберите 2 варианта» приходит как поле ввода (служебное поле
    карточки) + варианты с текстом «Выберите несколько вариантов». Склеиваем в один вопрос с вариантами."""
    out = []
    for q in qs:
        prev = out[-1] if out else None
        if (prev is not None and q["type"] in ("single", "multi") and prev["type"] == "text"
                and len(prev.get("fields", [])) == 1 and not prev["fields"][0].get("slider")
                and (_HINT_ONLY_RE.match(q["text"] or "")
                     or (len(_norm(prev["text"])) > 10 and _norm(q["text"]).startswith(_norm(prev["text"])[:60])))):
            q["text"] = prev["text"]   # поле — служебное поле карточки (поиск / «Другое»), вопрос — варианты
            out[-1] = q
            continue
        out.append(q)
    for q in out:
        m = _NEED_RE.search(q.get("text") or "")
        if m and q["type"] in ("single", "multi"):
            q["need"] = int(m.group(2))
            if q["need"] > 1:
                q["type"] = "multi"
    return out


# «Найди ошибку / лишнее / исключение»: правильный вариант — тот, которого в выдаче НЕТ (или он написан
# с ошибкой), поэтому подсчёт совпадений с выдачей тут вреден — он указывает на верно написанные слова.
_NEG_Q_RE = re.compile(r"ошибк|ошибоч|неверн|неправильн|лишн|поправк|исправ|не явля|не относ|не подход|не может|"
                       r"кроме|исключени|не употреб|не пишется|нарушен|недопустим|не соответств|не характерн", re.I)


# Номер вопроса с сайта: «3.», «17 вопрос», «Вопрос 3.», «Задание №3:» — не часть условия
_Q_NUM_RE = re.compile(r"^\W*(?:(?:вопрос|задани[ея]|задача)\s*(?:№\s*)?\d{1,3}(?!\d)\s*[.):]?\s*"
                       r"|\d{1,3}\s*[.)]?\s+(?:вопрос\b\s*)?)", re.I)

# Считается или выводится по правилу, а не ищется: логарифм числа, степень, код, свойства чисел, графы
_COMPUTE_RE = re.compile(
    r"\blog[₀-₉]*\s*\(?\d|\b(?:ln|lg)\s*\(?\d"
    r"|\b[abinxyz]\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?![⁺⁻\w])|\d\s*[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+"
    r"|\b(?:len|print|range|sum|max|min|sorted)\s*\("
    r"|\b(?:числ(?:о|а|у|ом|е|ам|ами|ах)?|чисел)\s+(?:явля\w+\s+)?(?:прост|ч[её]тн|неч[её]тн|дел[ия]тся|кратн)|\bделятся\s+на\s+\d"
    r"|(?:делител|кратн)\w*\s+(?:чисел|числа)\b|\bНО[ДК]\b"
    r"|\bграф\w*\s+(?:с|на|из)\s+\d+\s+вершин", re.I)


# Расшифровать / зашифровать слово, собрать анаграмму: ответ получается по правилу, в интернете его нет.
# «Кто придумал шифр Цезаря?», «Расшифруйте аббревиатуру ООН» — вопросы на знание, сюда не входят.
_CIPHER_TASK_RE = re.compile(
    r"(?=.*(?:(?:рас|за|де)шифр(?:уй|ова[тн])|закодирова|раскодир|декодир))"
    r"(?=.*(?:цезар|виженер|атбаш|сдвиг|сдвинут|ключ|алфавит|номер\w*\s+букв|шифр(?:ом|а|е)\b))"
    r"(?!.*(?:аббревиатур|сокращени))|анаграмм\w*.*[А-ЯЁA-Z]{4}|[А-ЯЁA-Z]{4}.*анаграмм", re.I | re.S)
_CAPS_WORD_RE = re.compile(r"(?<![А-ЯЁA-Zа-яёa-z])(?:[А-ЯЁ]{3,}|[A-Z]{3,})(?![А-ЯЁA-Zа-яёa-z])")


def _is_cipher_task(text: str) -> bool:
    return bool(_CIPHER_TASK_RE.search(text) and _CAPS_WORD_RE.search(text))


# Логическая формула, шестнадцатеричное число: вычисляется по шагам
# Построить гамму / аккорд / интервал: выводится по правилу, а поиск приносит общие статьи.
# «Кто ввёл понятие тональности?» сюда не входит — это знание.
_MUSIC_RE = re.compile(
    r"(?i)^(?!.*\b(?:кто|когда|в каком году)\b)(?=.*(?:"
    r"(?:параллельн|одноим[её]нн|тональност|гамм[аыеу]\b|трезвучи|септаккорд|аккорд)[^?]*(?:мажор|минор|бемол|диез|\bот\s+(?:до|ре|ми|фа|соль|ля|си)\b)"
    r"|(?:мажор|минор)[^?]*(?:параллельн|тональност|трезвучи|аккорд|ключев)"
    r"|(?:сколько|какой)\b[^?]*(?:полутон|знак\w* при ключе|ключев\w+ знак)))", re.S)
_FIFTHS = {"фа": -1, "до": 0, "соль": 1, "ре": 2, "ля": 3, "ми": 4, "си": 5}   # квинтовый круг


def _music_facts(text: str) -> str:
    """Точные сведения о тональности из вопроса и таблица интервалов: считает скрипт, а не модель."""
    if not _MUSIC_RE.search(text):
        return ""
    def name(k):   # номер на квинтовом круге → «ми-бемоль»
        alt, base = divmod(k + 1, 7)
        return [n for n, v in _FIFTHS.items() if v == base - 1][0] + {
            0: "", 1: "-диез", -1: "-бемоль", 2: "-дубль-диез", -2: "-дубль-бемоль"}.get(alt, "?")
    out = []
    for n, acc, mode in dict.fromkeys(re.findall(
            r"\b(до|ре|ми|фа|соль|ля|си)(?:[- ]?(бемоль|диез))?[- ]?(мажор|минор)", text.lower())):
        k = _FIFTHS[n] + {"бемоль": -7, "диез": 7}.get(acc, 0)
        major = mode == "мажор"
        sig = k if major else k - 3
        third = k + 4 if major else k - 3
        out.append(f"{name(k)} {mode}: знаков при ключе — {abs(sig)}{' диез.' if sig > 0 else ' бемол.' if sig < 0 else ''}; "
                   f"параллельная тональность — {name(k + 3) + ' минор' if major else name(k - 3) + ' мажор'}; "
                   f"одноимённая — {name(k)} {'минор' if major else 'мажор'}; тоническое трезвучие — "
                   f"{name(k)}, {name(third)}, {name(k + 1)}; доминантсептаккорд — "
                   f"{name(k + 1)}, {name(k + 5)}, {name(k + 2)}, {name(k - 1)}")
    if re.search(r"полутон|интервал", text, re.I):
        out.append("полутонов в интервалах: м. секунда 1, б. секунда 2, м. терция 3, б. терция 4, ч. кварта 5, тритон 6, "
                   "ч. квинта 7, м. секста 8, б. секста 9, м. септима 10, б. септима 11, октава 12")
    return "Скрипт рассчитал точно: " + ". ".join(out) + "." if out else ""


_LOGIC_RE = re.compile(r"[∧∨⊕↔]|¬\s*[A-Za-zА-Я(]|\b0x[0-9A-F]+\b|\b(?:XOR|NAND|NOR)\b")

# Позиция на доске (шахматы, шашки): решается по картинке, поиск по словам «в этой позиции» ничего не найдёт
_BOARD_RE = re.compile(r"\bход(?:а|ом)?\s+(?:белых|ч[её]рных)\b|\b(?:став\w+|да[её]т|объявля\w+)\s+(?:мат|шах)\b"
                       r"|\bмат\s+в\s+(?:\d|один|два|три)|\bв\s+(?:этой|данной|показанной)\s+позиции", re.I)


def _is_board_task(q: dict) -> bool:
    return bool((q.get("qimg") or q.get("qshot")) and _BOARD_RE.search(q["text"]))


def _shift_table(text: str) -> str:
    """Шифр сдвига (Цезаря): модели плохо отсчитывают буквы, скрипт — безошибочно. Возвращает зашифрованное
    слово, сдвинутое по алфавиту; что из этого ответ, решает модель."""
    if not (_is_cipher_task(text) and re.search(r"цезар|сдвиг|сдвинут", text, re.I)) or re.search(r"виженер", text, re.I):
        return ""
    word = _CAPS_WORD_RE.findall(text)[-1]
    ru = bool(re.match(r"[А-ЯЁ]", word))
    abc = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ" if ru else "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if ru and re.search(r"\b32\b|без\s+(?:буквы\s+)?[«\"]?ё", text, re.I) and "Ё" not in word:
        abc = abc.replace("Ё", "")
    move = lambda k: "".join(abc[(abc.index(c) + k) % len(abc)] for c in word)
    m = (re.search(r"(?:сдви\w+)\D{0,40}?(\d{1,2})\b", text, re.I)
         or re.search(r"\b(\d{1,2})\s+(?:букв|позици)\w*\s+(?:впер|наз|влев|вправ)", text, re.I))
    if m and 0 < int(m.group(1)) < len(abc):
        k = int(m.group(1))
        return (f"Скрипт сдвинул «{word}» по алфавиту: на {k} назад — {move(-k)}; на {k} вперёд — {move(k)}. "
                "Буквы посчитаны точно, не пересчитывай: если шифровали сдвигом вперёд, расшифровка — назад, и наоборот.")
    return (f"Скрипт сдвинул «{word}» по алфавиту назад (буквы посчитаны точно, найди осмысленное слово): "
            + "; ".join(f"{k} — {move(-k)}" for k in range(1, len(abc))))


def _numeric_options(q: dict) -> bool:
    """Все варианты — числа (с единицами): «26», «235 см», «5/8», «60 км/ч», «81 см²»."""
    opts = [o["text"].strip() for o in q.get("options", [])]
    return len(opts) >= 2 and all(
        re.fullmatch(r"[-−]?\d+(?:[.,/]\d+)?\s*(?:[^\W\d_]{1,6}\.?(?:/[^\W\d_]{1,3})?[²³]?|%|°)?", o) for o in opts)


def _option_evidence(text: str, q: dict, prior: str = "") -> str:
    """Насколько каждый вариант подтверждается выдачей поиска: точные совпадения варианта
    и совпадения его значимых слов рядом со словами вопроса. Возвращает подсказку или ''."""
    if _NEG_Q_RE.search(q["text"]) or _numeric_options(q):
        return ""   # числа в выдаче встречаются случайно («260» на странице про «2,6 × 10») — это не довод
    low = text.lower().replace("ё", "е")
    qst = set(_stems(q["text"]))
    opt_st = set(s for o in q["options"] for s in _stems(o["text"]))
    # ключевые слова вопроса — те, что не общие и не из вариантов («шпицрутены», «Анисимов»)
    key = [s for s in qst if s not in _REF_STOP and s not in opt_st]
    if not key:
        return ""
    # засчитываем вариант, только если он стоит в одном предложении с ключевым словом вопроса:
    # на страницах-словариках рядом перечислены ВСЕ термины («штрипки — тесёмки…», «шпицрутены — прутья…»)
    sents = [" " + " ".join(m.group(0).split()) + " " for m in re.finditer(r"[^.!?\n]{5,400}", low)]
    # одно общее слово («супергерой», «растение») встречается везде — при длинном вопросе нужны два
    need = 2 if len(key) >= 4 else 1
    sents = [s for s in sents if sum(k in s for k in key) >= need]
    def _has(ot: str, sent: str) -> bool:
        if len(ot) <= 3:   # «да», «нет», «8» — точное слово, а не кусок
            return bool(re.search(rf"(?<![\w]){re.escape(ot)}(?![\w])", sent))
        if re.fullmatch(r"[а-яa-z\-]+", ot):   # то же слово в другой форме, но не другое с тем же началом
            return bool(re.search(rf"(?<![\w]){re.escape(ot[:max(4, len(ot) - 2)])}\w{{0,3}}(?![\w])", sent))
        return ot in sent
    onorm = [o["text"].lower().replace("ё", "е").strip(" .…;,«»\"") for o in q["options"]]

    def _own(ot: str, sent: str) -> str:
        # «Видно» и «Не видно» / «На экране видно…»: длинный вариант, содержащий короткий, вырезаем,
        # чтобы «не видно» не засчитывалось за «видно»
        for o2 in onorm:
            if o2 != ot and ot in o2:
                sent = sent.replace(o2, " ")
        return sent
    sents = [s for s in sents if sum(bool(ot) and _has(ot, _own(ot, s)) for ot in onorm) < 2]
    scores = []
    for o in q["options"]:
        ot = o["text"].lower().replace("ё", "е").strip(" .…;,«»\"")
        if not ot or re.fullmatch(r"(картинка|вариант) \d+", ot):
            return ""
        st = [s for s in _stems(ot) if s not in qst]
        sc = 0.0
        for sent in sents:
            one_word = re.fullmatch(r"[а-яa-z\-]+", ot) is not None
            sent = _own(ot, sent)
            if _has(ot, sent):
                sc += 2
            elif st and not one_word:
                hit = sum(s in sent for s in st) / len(st)
                if hit >= 0.6:
                    sc += hit
        scores.append((sc, o["text"]))
    total = sum(s for s, _ in scores)
    if total < 2:
        return ""
    scores.sort(key=lambda x: -x[0])
    lines = ", ".join(f"«{_short(t, 50)}» — {s:.0f}" for s, t in scores)
    if q["type"] == "single" and scores[0][0] >= 3 and scores[0][0] >= 2 * max(scores[1][0], 0.5):
        if prior and _norm_ru(prior) != _norm_ru(scores[0][1]):
            if scores[0][0] < 6:
                return ""   # слабый перевес против уже выбранного ответа — только сбивает («Легион» → «Джин Грей»)
            return (f"по частоте слов в выдаче впереди «{scores[0][1]}» (баллы: {lines}), а ты до поиска выбрал "
                    f"«{prior}». Частота — слабый довод: в выдаче бывают чужие тесты и случайные совпадения. "
                    "Выбери то, что выдача говорит ПРЯМО (определение, цитата, явное «ответ: …»); "
                    "если прямо не сказано — оставь свой ответ, если уверен в правиле или факте.")
        return (f"в выдаче заметно чаще подтверждается вариант «{scores[0][1]}» (баллы: {lines}). "
                "Выбирай его, если только выдача явно не говорит обратное.")
    return ""   # без явного перевеса баллы только сбивают модель («судя по баллам скрипта — цыган»)


def _answer_in_results(text: str, q: dict) -> bool:
    """Есть ли в выдаче хоть один вариант в одном предложении со словами вопроса (как в _option_evidence)."""
    low = text.lower().replace("ё", "е")
    qst = set(_stems(q["text"]))
    opt_st = set(s for o in q["options"] for s in _stems(o["text"]))
    key = [s for s in qst if s not in _REF_STOP and s not in opt_st]
    if not key:
        return True
    need = 2 if len(key) >= 4 else 1
    for m in re.finditer(r"[^.!?\n]{5,400}", low):
        sent = " " + " ".join(m.group(0).split()) + " "
        if sum(k in sent for k in key) < need:
            continue
        for o in q["options"]:
            ot = o["text"].lower().replace("ё", "е").strip(" .…;,«»\"")
            st = [x for x in _stems(ot) if x not in qst]
            if (len(ot) > 3 and ot in sent) or (st and sum(x in sent for x in st) / len(st) >= 0.6):
                return True
    return False


def _relevant_paragraphs(text: str, q: dict, limit: int = 1000) -> str:
    """Абзацы страницы, где есть ≥2 ключевых слова вопроса; первыми — те, где есть и вариант ответа."""
    qst = set(_stems(q["text"]))
    opt_st = set(s for o in q.get("options", []) for s in _stems(o["text"]))
    key = [s for s in qst if s not in _REF_STOP and s not in opt_st]
    if not key:
        return ""
    need = 2 if len(key) >= 3 else 1
    opts = [o["text"].lower().replace("ё", "е").strip(" .…;,«»\"") for o in q.get("options", [])]
    cands = []
    for para in re.split(r"\n\s*\n|\n", text or ""):
        para = " ".join(para.split())
        if len(para) < 40:
            continue
        # длинный абзац — по предложениям, чтобы не тащить простыню
        chunks = [para] if len(para) <= 450 else [m.group(0).strip() for m in re.finditer(r"[^.!?]{20,450}[.!?]?", para)]
        for ch in chunks:
            low = ch.lower().replace("ё", "е")
            k = sum(x in low for x in key)
            if k < need:
                continue
            has_opt = any(o and len(o) > 2 and o[:max(4, len(o) - 2)] in low for o in opts)
            cands.append((has_opt, k, ch))
    cands.sort(key=lambda c: (not c[0], -c[1]))
    out, size = [], 0
    for _, _, ch in cands:
        if ch in out or size + len(ch) > limit:
            continue
        out.append(ch)
        size += len(ch)
        if len(out) >= 3:
            break
    return " … ".join(out)


def _q_words(q: dict) -> str:
    """Текст вопроса и всех его вариантов / строк — для поиска отрывков."""
    parts = [q.get("text", "")]
    parts += [o.get("text", "") for o in q.get("options", [])]
    parts += [r.get("label", "") for r in q.get("rows", [])]
    parts += [o.get("text", "") for r in q.get("rows", [])[:1] for o in r.get("options", [])]
    parts += list((q.get("legend") or {}).values()) + [i.get("text", "") for i in q.get("items", [])]
    parts += [f.get("label", "") for f in q.get("fields", [])]
    return " ".join(p for p in parts if p and not re.fullmatch(r"(Картинка|Вариант) \d+", p))


def _closest_options(values: list[str], texts: list[str], min_ratio: float) -> list[str] | None:
    """Ближайший вариант для каждого значения (difflib); None, если хоть одно не похоже ни на что."""
    import difflib
    out = []
    for v in values:
        nv = _norm(re.sub(r"(…|\.\.\.)\s*$", "", v))
        best, score = None, 0.0
        for t in texts:
            nt = _norm(t)
            r = difflib.SequenceMatcher(None, nv, nt[:len(nv) + 20] if len(nt) > len(nv) + 20 else nt).ratio()
            if r > score:
                best, score = t, r
        if best is None or score < min_ratio:
            return None
        out.append(best)
    return out


def _img_value(v: str, texts: list[str]) -> str:
    """Для вариантов-картинок: «3», «№3», «вариант 3», «изображение 3» → «Картинка 3»."""
    if texts and all(re.fullmatch(r"(Картинка|Вариант) \d+", t) for t in texts):
        m = re.fullmatch(r"\s*(?:картинка|вариант|изображение|фото|рисунок)?\s*№?\s*(\d+)\s*", v, re.I)
        if m and 1 <= int(m.group(1)) <= len(texts):
            return texts[int(m.group(1)) - 1]
    return v


def _detect_grid(q: dict) -> None:
    """Варианты вида «AB = CD: Следует», «AB = CD: Противоречит», «AC = BD: Следует»… —
    это таблица: в каждой строке выбрать один столбец. Превращаем в тип grid."""
    if q["type"] not in ("single", "multi") or len(q["options"]) < 4:
        return
    rows: dict[str, dict[str, int]] = {}
    for i, o in enumerate(q["options"]):
        m = re.match(r"^(.+?)\s*[:—|]\s+(.+)$", o["text"])
        if not m:
            return
        rows.setdefault(m.group(1).strip(), {})[m.group(2).strip()] = i
    cols = {c for r in rows.values() for c in r}
    if len(rows) < 2 or len(cols) < 2 or any(set(r) != cols for r in rows.values()):
        return
    q["type"] = "grid"
    q["grid"] = rows
    q["cols"] = list(next(iter(rows.values())))
    q["answered"] = all(any(q["options"][i]["sel"] for i in r.values()) for r in rows.values())


def _plain_latex(t: str) -> str:
    """LaTeX → обычная запись: \\begin{pmatrix} 2 & 3 \\\\ 4 & -5 \\end{pmatrix} → [[2, 3], [4, -5]]."""
    def matrix(m):
        rows = [r for r in re.split(r"\\\\", m[1]) if r.strip()]
        return "[" + ", ".join("[" + ", ".join(c.strip() for c in r.split("&")) + "]" for r in rows) + "]"
    t = re.sub(r"\\begin\{\w*matrix\}(.*?)\\end\{\w*matrix\}", matrix, t.replace("$", " "), flags=re.S)
    for a, b in (("\\cdot", "·"), ("\\times", "×"), ("\\ldots", "…"), ("\\dots", "…")):
        t = t.replace(a, b)
    t = re.sub(r"\\(?:text|mathrm|mathbf)\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"_\{(\w+)\}", r"_\1", t)
    return " ".join(t.split())


def _matrix_facts(text: str) -> str:
    """Определитель и миноры матриц из вопроса ([[2, 3], [4, -5]]), посчитанные точно: модель путает знаки."""
    from fractions import Fraction
    if not re.search(r"определител|минор|алгебраическ\w* дополнен|детерминант|\bdet\b", text, re.I):
        return ""

    def det(m):
        return m[0][0] if len(m) == 1 else sum((-1) ** j * m[0][j] * det([r[:j] + r[j + 1:] for r in m[1:]]) for j in range(len(m)))
    out = []
    for found in re.finditer(r"(?:\b([A-ZА-Я])\s*=\s*)?\[\s*(\[[^\[\]]+\](?:\s*,?\s*\[[^\[\]]+\])+)\s*\]", text):
        try:
            m = [[Fraction(x.strip().replace("−", "-").replace("–", "-").replace(" ", "")) for x in row.split(",")]
                 for row in re.findall(r"\[([^\[\]]+)\]", found[2])]
        except ValueError:
            continue   # в матрице буквы — считать нечего
        n = len(m)
        if not 2 <= n <= 4 or any(len(r) != n for r in m):
            continue
        fact = f"матрица {found[1] or ''}: определитель = {det(m)} (у транспонированной такой же)"
        if re.search(r"минор|дополнен", text, re.I):
            mn = {(i + 1, j + 1): det([r[:j] + r[j + 1:] for k, r in enumerate(m) if k != i]) for i in range(n) for j in range(n)}
            fact += "; миноры по убыванию: " + ", ".join(f"M{i}{j} = {v}" for (i, j), v in sorted(mn.items(), key=lambda x: -x[1]))
            # «сумма миноров M_13 + M_31»: считаем и само выражение
            for ex in re.finditer(r"M_?\d\d(?:\s*[-+−–]\s*M_?\d\d)+", text):
                parts = re.findall(r"([-+−–]?)\s*M_?(\d)(\d)", ex[0])
                if all((int(i), int(j)) in mn for _, i, j in parts):
                    fact += f"; {ex[0]} = " + str(sum((1 if sg in ("", "+") else -1) * mn[int(i), int(j)] for sg, i, j in parts))
            if re.search(r"дополнен", text, re.I):
                fact += "; алгебраические дополнения: " + ", ".join(f"A{i}{j} = {(-1) ** (i + j) * v}" for (i, j), v in mn.items())
        out.append(fact)
    return "; ".join(out)


def _enlarge(jpeg: bytes) -> bytes:
    """Снимок вдвое крупнее. Не вышло — возвращаем как был."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        out = io.BytesIO()
        im.resize((im.width * 2, im.height * 2), Image.LANCZOS).save(out, "JPEG", quality=88)
        return out.getvalue()
    except Exception:
        return jpeg


def _qkey(q: dict) -> str:
    """Ключ вопроса: текст (без таймера) + варианты. По нему отличаем вопросы друг от друга."""
    text = _norm(_TIME_RE.sub("", q.get("text", "")))
    t = q["type"]
    if q.get("textimg") or q.get("codesimg"):
        # слов в вопросе нет — разные вопросы отличает только номер на сайте или сама картинка
        text += "|#" + (q.get("counter") or q.get("picsrc") or "")
    if t in ("single", "multi", "grid"):
        parts = [o["text"] for o in q["options"]]
    elif t == "text":
        parts = [f["label"] for f in q["fields"]] + [str(len(q["fields"]))]
    elif t in ("select", "match"):
        parts = [r["label"] for r in q["rows"]] + [o["text"] for r in q["rows"][:1] for o in r["options"]]
    elif t == "order":
        parts = sorted(i["text"] for i in q["items"])
    elif t == "pairs":
        parts = q["left"] + q["right"]
    else:
        return t + "|" + (text + "|" if q.get("gaps") or q.get("codesimg") else "") + "|".join(sorted(z["text"] for z in q["zones"]))
    return t + "|" + text + "|" + "|".join(parts)


def _pick(want: str, texts: list[str], what: str = "вариант") -> tuple[int | None, str | None]:
    """Находит вариант по тексту. Сначала точно (с учётом регистра: «звОнит» ≠ «звонИт»),
    потом без учёта регистра, потом целым словом. При неоднозначности — ошибка, а не догадка."""
    w = _clean(want)
    if not w:
        return None, f"Пустой {what}."
    cl = [_clean(t) for t in texts]
    # «M_13», «M13» от модели и «M₁₃» на странице — одно и то же
    flat = lambda t: re.sub(r"[_{}\s]", "", t.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")))
    if w not in cl and (re.search(r"[₀-₉]", " ".join(cl)) or re.search(r"\w_\{?\w", w)):
        same = [i for i, t in enumerate(cl) if flat(t) == flat(w)]
        if len(same) == 1:
            return same[0], None
    # модель скопировала вариант, обрезанный в блоке вопросов («…прав и з…») — ищем по началу
    if re.search(r"(…|\.\.\.)\s*$", w) and len(w) > 25:
        head = _norm(re.sub(r"(…|\.\.\.)\s*$", "", w))
        hits = [i for i, t in enumerate(cl) if t and _norm(t).startswith(head)]
        if len(hits) == 1:
            return hits[0], None
    for cond in (
        lambda t: t == w,
        lambda t: t.replace("ё", "е").replace("Ё", "Е") == w.replace("ё", "е").replace("Ё", "Е"),
        lambda t: _norm(t) == _norm(w),
        lambda t: _same_answer(t, w),
    ):
        hits = [i for i, t in enumerate(cl) if t and cond(t)]
        if len(hits) == 1:
            return hits[0], None
        if len(hits) > 1 and len({cl[i] for i in hits}) == 1:
            return hits[0], None   # на сайте два одинаковых варианта — они равнозначны, берём первый
        if len(hits) > 1:
            return None, (f"«{w}» подходит сразу к нескольким: " + " | ".join(f"«{cl[i]}»" for i in hits)
                          + ". Напиши текст точно, с теми же заглавными буквами.")
    if what in ("элемент", "место", "строка") and len(w) >= 8:
        # опечатка в окончании («Найти производная»): берём похожий, только если он один и числа те же
        import difflib
        num = lambda t: re.findall(r"\d+", t)
        near = sorted(((difflib.SequenceMatcher(None, _norm(w), _norm(t)).ratio(), i)
                       for i, t in enumerate(cl) if t and num(t) == num(w)), reverse=True)
        if near and near[0][0] >= 0.88 and (len(near) == 1 or near[0][0] - near[1][0] >= 0.08):
            logging.info("🎯 «%s» — опечатка, беру «%s».", w, cl[near[0][1]])
            return near[0][1], None
    return None, f"{what.capitalize()} «{w}» не найден. Есть: " + " | ".join(f"«{t}»" for t in cl if t)


class QuizDriver:
    """Видит вопросы на вкладке с тестом и выполняет ответы через Playwright
    (тот же Chrome, отдельное подключение). Сам жмёт «Далее», ведёт список отвеченных."""

    def __init__(self):
        self.pw = self.browser = self.page = None
        self.gen = 0
        self.shown: list[dict] = []          # вопросы, показанные модели на этом шаге (В1, В2, ...)
        self.answered: dict[str, list[str]] = {}
        self.stale = False                    # страница сменилась внутри шага
        self.all_done = False
        self.log: list[dict] = []
        self._dd_cache: dict[str, list[str]] = {}
        self.leave_tries: dict[str, int] = {}   # сколько раз модель пыталась уйти, не ответив
        self.notes_whole = False              # конспект отдан модели целиком
        self._dd_search: set[str] = set()     # списки с поиском: видна только часть пунктов
        self._nav_pressed: dict[frozenset, int] = {}
        self._last_answer_ts = -1e9
        self.finish_refusals = 0
        self.done_counters: set[str] = set()  # номера вопросов сайта («3» из «Вопрос 3 из 10»), на которые ответили
        self.unseen_refusals = 0
        self.pic_text: dict[str, str] = {}    # вопрос на картинке → его текст, прочитанный моделью
        self.empty_seen = 0                   # сколько шагов подряд на странице нет ни вопросов, ни кнопок
        self._test_frame = None               # фрейм, где был последний ответ (сам тест)
        self._idle_sig = None                 # состояние страницы, на котором уже ждали впустую
        self._fails: dict[str, int] = {}      # неудачные ответы по вопросу
        self._hard_fails: dict[str, int] = {} # подряд не поставленные ответы (не опечатка в варианте)
        self.skipped: set[str] = set()
        self._skip_seen: dict[str, int] = {}
        self.click_hint: set[str] = set()     # вопросы, где answer не сработал — ставить через click        # вопросы, которые скрипт пропустил после 3 неудач
        self.score_seen = ""                  # результат, замеченный на экране до finish_test
        self.prior_answer: dict[str, str] = {}  # ключ вопроса → ответ модели ДО поиска
        self.verified: set[str] = set()          # вопросы, по которым уже был проверочный поиск
        self.pairs_seen: list[tuple[list, list]] = []   # пары, которые уже соединяли: исходные тексты
        self.topic = ""                       # тема теста из заголовка («химия оксиды») — для запросов
        self.opinion_test = False             # весь тест — опрос / тест-личность (по заголовку)
        self.literary = ""                    # тест по произведению («Городок в табакерке») — название
        self._continue_pressed: set[str] = set()
        self.max_progress: tuple[int, int] | None = None
        self.images: list[str] = []           # снимки вопросов с картинками для текущего шага
        self.img_cache: dict[str, str | None] = {}  # адрес картинки → подпись из поиска по картинке
        self.img_done: set[str] = set()       # вопросы, для которых поиск по картинкам уже был
        self.img_searches = 0
        self.img_fails = 0                    # подряд без результата (капча) — после 2 поиск выключается
        self.stress_hint: dict[str, str] = {}  # ключ вопроса → вариант с ударением по поисковой выдаче

    # --- подключение ---
    async def attach(self, ws_url: str, target_id: str) -> None:
        self.pw = await async_playwright().start()
        self.browser = await self.pw.chromium.connect_over_cdp(ws_url)
        self.page = await _wait_page_by_target(self.browser, target_id)
        if self.page is None:
            raise RuntimeError("Playwright не нашёл вкладку с тестом")

        async def on_dialog(d):  # alert / confirm / prompt сайта: без ответа страница «зависает»
            logging.info("Окно сайта (%s): «%s» — нажимаю OK.", d.type, d.message[:100])
            try:
                await d.accept()
            except Exception:
                pass
        self.page.on("dialog", on_dialog)

    async def close(self) -> None:
        try:
            if self.browser:
                await self.browser.close()  # только отключение, Chrome остаётся
        finally:
            if self.pw:
                await self.pw.stop()
            self.pw = self.browser = self.page = None

    @property
    def ready(self) -> bool:
        return self.page is not None and not self.page.is_closed()

    # --- чтение страницы ---
    def _frames(self) -> list:
        """Фреймы, где может быть тест: без рекламы, счётчиков и отсоединённых."""
        return [f for f in self.page.frames
                if not f.is_detached() and (f is self.page.main_frame or not _AD_FRAME_RE.search(f.url or ""))]

    async def _eval_frames(self, frames: list, js: str, arg=None, timeout: float = 4):
        """Выполняет js во всех фреймах ПАРАЛЛЕЛЬНО (раньше — по очереди, до 4–6 с на каждый)."""
        async def one(f, i):
            try:
                return await asyncio.wait_for(f.evaluate(js, arg(i) if callable(arg) else arg), timeout)
            except Exception:
                return None
        return await asyncio.gather(*(one(f, i) for i, f in enumerate(frames)))

    async def _each_frame(self, js: str):
        return await self._eval_frames(self._frames(), js)

    async def _scroll_test(self) -> None:
        """Прокрутка внутри теста. Если тест во фрейме (WebAsk на сайте) — только во фрейме,
        внешнюю страницу не трогаем, иначе она «уезжает» вниз."""
        frame = self._test_frame
        if frame is None or frame.is_detached():
            return
        try:
            await asyncio.wait_for(frame.evaluate(_SCROLL_DOWN_JS), 3)
        except Exception:
            pass

    async def close_popups(self) -> list[str]:
        """Закрывает всплывающие окна (cookie, подписки, реклама), мешающие кликам."""
        closed = [t for r in await self._each_frame(_CLOSE_POPUPS_JS) for t in (r or [])]
        if closed:
            logging.info("🪟 Закрыл всплывающее окно: %s", ", ".join(f"«{t}»" for t in closed))
            await asyncio.sleep(0.4)
        return closed

    async def _label_images(self, n: int, q: dict) -> None:
        """Подписывает варианты-картинки результатами поиска по картинке (умно: только когда нужно)."""
        todo = [o for o in q["options"] if o.get("img") and not o.get("hint")]
        if (not IMAGE_SEARCH or not todo or self.img_fails >= 2 or _OPINION_RE.search(q["text"])
                or self.browser is None):
            return
        need = [o["img"] for o in todo if o["img"] not in self.img_cache]
        if need and q["key"] not in self.img_done and self.img_searches + len(need) <= MAX_IMAGE_SEARCHES:
            self.img_done.add(q["key"])
            logging.info("🔍 В%d: ищу по картинкам в Яндексе (%d шт.)…", n, len(need))
            sem = asyncio.Semaphore(IMAGE_SEARCH_PARALLEL)

            async def one(url):
                async with sem:
                    if self.img_fails >= 2:
                        return
                    self.img_searches += 1
                    try:
                        label, captcha = await asyncio.wait_for(image_search(self.browser, url), IMAGE_SEARCH_TIMEOUT)
                    except Exception:
                        label, captcha = None, False
                    self.img_cache[url] = label
                    self.img_fails = 0 if label else self.img_fails + 1
                    if captcha:
                        logging.info("🔍 Яндекс показал капчу — пройдите её один раз на yandex.ru/images.")

            await asyncio.gather(*(one(u) for u in dict.fromkeys(need)))
            if self.img_fails >= 2:
                logging.info("🔍 Поиск по картинке не даёт результатов — дальше отвечаю по снимку.")
        found = 0
        for o in todo:
            label = self.img_cache.get(o["img"])
            if label:
                o["hint"] = "Яндекс: " + label
                found += 1
        if found:
            logging.info("🔍 В%d: подписал %d из %d картинок.", n, found, len(todo))

    async def _reveal(self, qs: list[dict]) -> bool:
        moved = False
        for q in qs:
            parts = q.get("options") or q.get("fields") or q.get("rows") or q.get("items") or []
            if not parts:
                continue
            try:
                moved |= bool(await asyncio.wait_for(q["frame"].evaluate(_REVEAL_JS, parts[-1]["id"]), 3))
            except Exception:
                pass
        if moved:
            logging.info("↕️  Долистал до последнего варианта — проверяю, нет ли ещё вариантов ниже.")
        return moved

    async def _read_picture(self, n: int, q: dict) -> None:
        """Вопрос целиком на картинке: модель сначала просто переписывает его текстом. Дальше это обычный вопрос —
        работают размышления (со снимком они зацикливаются), конспект и поиск. Не вышло — останется снимок."""
        text = ""
        shot = await self._snapshot(q, q.get("picbox") or q["qimg"], badges=False)
        if shot:
            try:
                import ollama
                r = await asyncio.wait_for(ollama.AsyncClient().chat(
                    model=MODEL, think=False, keep_alive="2m",
                    options={"num_ctx": NUM_CTX, "num_predict": 500, "temperature": 0},
                    messages=[{"role": "user", "images": [shot], "content":
                               "Перепиши дословно весь текст с картинки. Матрицу пиши по строкам: [[a, b], [c, d]]; минус перед "
                               "числом — это его знак, в каждой строке матрицы одинаковое количество чисел. Индексы пиши так: M_12. "
                               "Не решай и ничего не добавляй от себя."}]), 45)
                text = _plain_latex(r.message.content or "")[:900]
            except Exception as e:
                logging.info("Картинку вопроса прочитать не удалось: %s", str(e)[:100])
        self.pic_text[q["key"]] = text if len(text) >= 8 else ""
        if self.pic_text[q["key"]]:
            q["text"], q["textimg"], q["pic_read"] = text, False, True
            q.pop("qimg", None)
            logging.info("🔠 В%d: вопрос на картинке, прочитано: %s", n, text)

    async def _snapshot(self, q, blk: str | None = None, badges: bool = True) -> str | None:
        """Снимок вопроса (JPEG base64) для модели; badges — красные номера на вариантах."""
        frame = q["frame"]
        ids = [o["id"] for o in q.get("options", [])] if badges else []
        try:
            await frame.evaluate(_BADGES_JS, [ids, bool(ids)])
            loc = frame.locator(f'[data-qa="{blk or q["blk"]}"]').first
            box = await loc.bounding_box()
            if not box or box["height"] > 3000:
                return None
            math = q.get("textimg") or q.get("codesimg") or box["height"] < 400
            data = await loc.screenshot(type="jpeg", quality=90 if math else 60, scale="css", timeout=6000)
            if math and box["width"] < 1000 and box["height"] < 700:
                data = await asyncio.to_thread(_enlarge, data)   # мелкие индексы и минусы иначе не разобрать
            return base64.b64encode(data).decode()
        except Exception as e:
            logging.info("Снимок вопроса не получился: %s", str(e).splitlines()[0][:100])
            return None
        finally:
            try:
                await frame.evaluate(_BADGES_JS, [[], False])
            except Exception:
                pass

    async def press_continue(self) -> str | None:
        """Все вопросы отвечены, «Далее» нет, но тест идёт дальше через кнопку с необычным
        текстом («Проверить пересечение»). Жмёт последнюю ещё не нажатую такую кнопку во фрейме теста."""
        frame = self._test_frame
        if frame is None or frame.is_detached():
            return None
        try:
            cands = await asyncio.wait_for(frame.evaluate(_CONTINUE_JS), 4)
        except Exception:
            return None
        cands = [c for c in cands if c["text"].lower() not in self._continue_pressed
                 and not _NOT_CONTINUE_RE.search(c["text"])]
        if not cands:
            return None
        c = cands[-1]
        self._continue_pressed.add(c["text"].lower())
        try:
            await frame.locator(f'[data-qa-c="{c["id"]}"]').first.click(timeout=3000)
        except Exception:
            try:
                await frame.locator(f'[data-qa-c="{c["id"]}"]').first.evaluate("e => e.click()")
            except Exception:
                return None
        logging.info("➡️  Вопросов нет — нажимаю кнопку перехода «%s».", c["text"])
        self.stale = True
        self._idle_sig = None
        await asyncio.sleep(1.0)
        return c["text"]

    async def progress(self) -> tuple[int, int] | None:
        best = None
        for r in await self._each_frame(_PROGRESS_JS):
            if r and (best is None or r[1] > best[1] or (r[1] == best[1] and r[0] > best[0])):
                best = tuple(r)
        # запоминаем: на карточке разбора счётчика «Чертёж 1/5» может уже не быть
        if best and (self.max_progress is None or best[1] > self.max_progress[1]
                     or (best[1] == self.max_progress[1] and best[0] > self.max_progress[0])):
            self.max_progress = best
        return self.max_progress

    async def analyze(self) -> dict:
        """Разбор страницы. Когда фрейм с тестом известен — только он; если там пусто
        (тест перешёл в другой фрейм / закончился) — все фреймы, кроме рекламы, параллельно."""
        tf = self._test_frame
        if tf is not None and not tf.is_detached():
            snap = await self._analyze_frames([tf])
            if snap["questions"] or snap["nav"] or snap["final"]:
                return snap
        # фрейм теста запоминается после первого ответа (в answer), до него — смотрим все
        return await self._analyze_frames(self._frames())

    async def _analyze_frames(self, frames: list) -> dict:
        self.gen += 1
        snap = {"questions": [], "nav": [], "final": [], "counter": ""}
        gen = self.gen
        results = await self._eval_frames(frames, _ANALYZE_JS, lambda i: f"q{gen}f{i}_", timeout=6)
        for frame, res in zip(frames, results):
            if not res:
                continue
            # Поле ввода в карточке вопроса с вариантами (служебное поле сайта или «Другое») —
            # не отдельный вопрос: у них одинаковый текст вопроса.
            res["questions"] = _merge_hint_questions(res["questions"])
            res["questions"] = [q for q in res["questions"] if not _is_result_widget(q)]
            res["questions"] = _drop_move_buttons(_drop_duplicate_drag(res["questions"]))
            choice = {_norm(q["text"]) for q in res["questions"] if q["type"] != "text"}
            for q in res["questions"]:
                if q["type"] == "text" and _norm(q["text"]) in choice:
                    continue
                q["frame"] = frame
                q["text"] = "Вопрос на картинке" if q.get("textimg") else _clean_qtext(q["text"])
                for code, txt in (q.get("legend") or {}).items():   # расшифровка из той же строки таблицы
                    for r in q.get("rows", []):
                        r["label"] = re.sub(rf"\s*{re.escape(code)}\s*[).:\-—–]?\s*{re.escape(txt[:30])}.*$", "",
                                            r["label"]).strip() or r["label"]
                _detect_grid(q)
                if q["type"] == "pairs":
                    # «Лапласа¹», «∇²φ = 0¹»: номер дописал сайт после соединения — возвращаем исходный текст
                    for left, right in self.pairs_seen:
                        now, was = q["left"] + q["right"], left + right
                        if len(now) == len(was) and all(o in x and len(x) <= len(o) + 4 for x, o in zip(now, was)):
                            q["left"], q["right"] = left, right
                            break
                q["key"] = _qkey(q)
                if self.pic_text.get(q["key"]):
                    q["text"], q["textimg"], q["pic_read"] = self.pic_text[q["key"]], False, True
                    q.pop("qimg", None)
                snap["questions"].append(q)
            snap["counter"] = snap["counter"] or res.get("counter") or ""
            for kind in ("nav", "final"):
                snap[kind] += [dict(b, frame=frame) for b in res[kind]]
        return snap

    async def wait_for_question(self, timeout: float = NEXT_QUESTION_WAIT, force: bool = False) -> dict:
        """Сразу после ответа следующий вопрос может ещё дорисовываться (WebAsk) или появляться
        только при прокрутке — ждём и листаем вниз, чтобы модель не увидела пустую страницу
        и не завершила тест раньше времени."""
        snap = await self.analyze()
        if not force and time.perf_counter() - self._last_answer_ts > 60:
            return snap
        # страница та же, что и в прошлый раз, когда мы уже прождали впустую, — не ждём снова
        sig = (frozenset(q["key"] for q in snap["questions"]), tuple(b["text"] for b in snap["nav"]),
               self._last_answer_ts)
        if sig == self._idle_sig and not force:
            return snap
        start = time.perf_counter()
        deadline, scrolled = start + timeout, 0
        while time.perf_counter() < deadline and not any(not self.is_answered(q) for q in snap["questions"]):
            await asyncio.sleep(0.4)
            if time.perf_counter() - start > 2.5 * (scrolled + 1) and scrolled < 2:  # прокрутка вниз, не чаще
                scrolled += 1
                await self._scroll_test()
            snap = await self.analyze()
        if not any(not self.is_answered(q) for q in snap["questions"]):
            self._idle_sig = (frozenset(q["key"] for q in snap["questions"]),
                              tuple(b["text"] for b in snap["nav"]), self._last_answer_ts)
        return snap

    async def unanswered_left(self) -> int:
        """Сколько неотвеченных вопросов на странице (с ожиданием дорисовки)."""
        if not self.ready:
            return 0
        snap = await self.wait_for_question()
        return sum(not self.is_answered(q) for q in snap["questions"])

    async def finish_check(self) -> str | None:
        """Причина НЕ завершать тест или None. Ждёт и листает: вопросы могут появиться ниже."""
        if not self.ready:
            return None
        await self.close_popups()
        snap = await self.wait_for_question(timeout=8, force=True)
        left = sum(not self.is_answered(q) for q in snap["questions"])
        if not left and self._unseen(snap) and self.unseen_refusals < 3:
            self.unseen_refusals += 1
            return (f"на экране вопрос {self._unseen(snap)}, на него ещё не отвечали, а скрипт его не распознал. Сделай screenshot и "
                    "ответь через click / input / drag_and_drop, потом нажми «Ответить»")
        if not left and await self.press_continue():
            snap = await self.wait_for_question(timeout=8, force=True)
            left = sum(not self.is_answered(q) for q in snap["questions"])
        if left:
            return f"на странице есть неотвеченные вопросы ({left}) — ответь на них"
        await self._wait_counting()
        if await self._result_page():
            self.score_seen = await _read_score_once(self) or self.score_seen
        if snap["final"] or self.empty_seen >= 3 or await self._result_page():
            return None   # видна финальная кнопка или уже страница результата — счётчик («7 из 10» в разборе) не важен
        prog = await self.progress()
        if prog and prog[0] < prog[1] and self.finish_refusals < 2:
            self.finish_refusals += 1
            return (f"по счётчику на странице это вопрос {prog[0]} из {prog[1]}. Если есть кнопка перехода "
                    "дальше (Далее / Продолжить / Следующий) — нажми её через click, иначе wait")
        return None

    async def _wait_counting(self, limit: float = 20) -> None:
        """«Идёт подсчёт результатов… 9» — результат появится через несколько секунд: ждём его."""
        end = time.perf_counter() + limit
        while time.perf_counter() < end:
            try:
                t = await asyncio.wait_for(self.page.evaluate(_DEEP_TEXT_JS, 20000), 3)
            except Exception:
                return
            if not re.search(r"(?:ид[её]т|выполняется)\s+(?:подсч[её]т|обработк|проверк)\w*\s+(?:результат|ответ)", t, re.I):
                return
            await asyncio.sleep(1.5)

    async def _result_page(self) -> bool:
        """Страница результата («Ваш результат: 19 баллов», «Правильных ответов 7 из 10»)."""
        for frame in ([self._test_frame] if self._test_frame else []) + self._frames():
            try:
                if frame.is_detached():
                    continue
                t = await asyncio.wait_for(frame.evaluate(_DEEP_TEXT_JS, 6000), 3)
            except Exception:
                continue
            if _RESULT_PAGE_RE.search(t):
                return True
        return False

    def is_answered(self, q: dict) -> bool:
        if q["key"] in self.skipped:
            return True
        if self._hard_fails.get(q["key"]):
            return False   # последний ответ встал не целиком (часть галочек) — вопрос ещё не готов
        return q["key"] in self.answered or q.get("answered", False)

    async def _wait_images(self, limit: float = 3.0) -> bool:
        """Ждёт, пока догрузятся картинки на экране (не дольше limit). True — пришлось ждать.
        Без этого вопрос по рисунку выглядит обычным текстом, и модель отвечает вслепую."""
        js = """() => [...document.images].some(i => !i.complete && i.loading !== 'lazy' && i.getAttribute('src')
                 && i.getBoundingClientRect().top < innerHeight * 1.5 && getComputedStyle(i).display !== 'none')"""
        end, waited = time.perf_counter() + limit, False
        while time.perf_counter() < end:
            if not any(await self._each_frame(js)):
                break
            waited = True
            await asyncio.sleep(0.15)
        return waited

    async def observe(self) -> str | None:
        """Блок «ВОПРОСЫ НА СТРАНИЦЕ» для модели — добавляется к каждому шагу."""
        self.stale = False
        await self.close_popups()
        # «Справка: матрица переходов ▸» — данные для задачи бывают спрятаны под раскрывающейся строкой
        await self._each_frame("""() => { document.querySelectorAll('main details:not([open]),form details:not([open]),[class*=quiz] details:not([open]),[class*=test] details:not([open]),[class*=question] details:not([open])')
            .forEach(d => { if (!d.closest('header,nav,footer,aside')) d.open = true; }); return true; }""")
        snap = await self.wait_for_question()
        if snap["questions"] and await self._wait_images():
            snap = await self.analyze()   # картинка догрузилась — теперь она видна как часть вопроса
        qs = snap["questions"]
        todo = [q for q in qs if not self.is_answered(q)]

        # Всё на странице отвечено, а «Далее» не нажата (например, после «Ответить» появилась «Далее»).
        # Только если отвечал сам скрипт: иначе «отвечено» может оказаться ошибкой распознавания.
        navs = [b for b in snap["nav"] if not b["disabled"]]
        recent = time.perf_counter() - self._last_answer_ts < 90
        if not qs and navs and not self.answered:
            # тест ещё не начат, вопросов нет, а «Далее» есть (страница-вступление после «Пройти тест»):
            # жмём сами — слабые модели здесь путаются и кликают по чему попало
            state = frozenset({"intro:" + navs[0]["text"]})
            if self._nav_pressed.get(state, 0) < 2 and not _ANSWER_BTN_RE.search(navs[0]["text"]):
                logging.info("Вопросов ещё нет, есть «%s» — нажимаю её сам (вступление теста).", navs[0]["text"])
                await self._press_nav(snap, state)
                self.stale = False
                snap = await self.wait_for_question()
                qs = snap["questions"]
                todo = [q for q in qs if not self.is_answered(q)]
                navs = [b for b in snap["nav"] if not b["disabled"]]
        if not todo and navs and recent:
            # число ответов — чтобы одинаково «пустые» страницы разных вопросов не считались одной и той же
            state = frozenset(q["key"] for q in qs) | {"nav:" + navs[0]["text"], f"answered:{len(self.answered)}"}
            if self._nav_pressed.get(state, 0) < 1 and self._may_press(snap, navs[0]["text"]):
                logging.info("Все вопросы на странице отвечены — нажимаю «%s».", navs[0]["text"])
                await self._press_nav(snap, state)
                self.stale = False
                snap = await self.wait_for_question()
                qs = snap["questions"]
                todo = [q for q in qs if not self.is_answered(q)]
        stuck = [q for q in qs if q["key"] in self.skipped and not q.get("answered")]
        if not todo and stuck and self._skip_seen.get(stuck[0]["key"], 0) >= 1:
            # пропуск не помог: сайт без ответа дальше не пускает — возвращаем вопрос, ответ через click
            for q in stuck:
                self.skipped.discard(q["key"])
                self._hard_fails[q["key"]] = 0
                self.click_hint.add(q["key"])
            logging.info("↩️  Пропущенный вопрос всё ещё на экране (без ответа дальше не пустит) — возвращаю его.")
            todo = [q for q in qs if not self.is_answered(q)]
        for q in stuck:
            self._skip_seen[q["key"]] = self._skip_seen.get(q["key"], 0) + 1
        await self.progress()
        if not todo and self.answered and not self._unseen(snap):
            if await self.press_continue():
                self.stale = False
                snap = await self.wait_for_question(force=True)
                qs = snap["questions"]
                todo = [q for q in qs if not self.is_answered(q)]

        # Долистать до последнего варианта каждого вопроса: варианты ниже экрана могут подгружаться
        if todo and await self._reveal(todo[:self._show_count(todo)]):
            await asyncio.sleep(0.7)
            snap = await self.analyze()
            qs = snap["questions"]
            todo = [q for q in qs if not self.is_answered(q)]
        self.shown = todo[:self._show_count(todo)]
        self.images = []
        for n, q in enumerate(self.shown, 1):
            if q.get("textimg") and q["key"] not in self.pic_text:
                await self._read_picture(n, q)
        # отрывки из справочного текста (конспект / текст произведения) к каждому вопросу
        budget = 3500
        for q in self.shown:
            q["passages"] = []
            # вопрос на смысл без цитаты («Почему Герасим ушёл?», «Тема произведения») — отрывки по словам
            # приходят случайные и сбивают; там работают размышления + поиск готового разбора
            analysis = self.literary and _LIT_ANALYSIS_RE.search(q["text"]) and not re.search(r"[«\"“][^»\"”]{15,}[»\"”]", q["text"])
            if REF.chunks and budget > 0 and not analysis and not _OPINION_RE.search(q["text"]):
                for p in [p for p in REF.find(q["text"], _q_words(q)) if _passage_relevant(p, q)]:
                    if budget - len(p) < 0:
                        break
                    q["passages"].append(p)
                    budget -= len(p)
                # отрывки с ключевыми словами вопроса — ответ в них; только с вариантом — поиск всё равно нужен
                key = {s for s in _stems(q["text"]) if s not in _REF_STOP}
                # ответ в отрывке: ≥2 слова вопроса, или слово вопроса + ≥2 варианта («Проводники: медь, графит…»)
                opts = [o["text"].lower().replace("ё", "е").strip(" .…;,") for o in q.get("options", [])]
                qlow = q["text"].lower().replace("ё", "е")
                def _opt_in(o, low):
                    if len(o) >= 3 and o[:max(3, len(o) - 2)] in low:
                        return True
                    # многословный вариант: хоть одно его слово (не из вопроса) есть в отрывке
                    ws = [w for w in re.findall(r"[а-яa-z0-9]{4,}", o) if w[:5] not in qlow]
                    return any(w[:max(4, len(w) - 2)] in low for w in ws)
                def _strong(p):
                    low = p.lower().replace("ё", "е")
                    k = sum(s in low for s in key)
                    v = sum(_opt_in(o, low) for o in opts)
                    if opts and not v:
                        return False   # отрывок про тему вопроса, но ни одного варианта в нём нет — ответа там нет
                    return k >= 2 or (k >= 1 and v >= 2)
                q["ref_strong"] = any(_strong(p) for p in q["passages"])
        if IMAGE_OPTIONS:
            for n, q in enumerate(self.shown, 1):
                if q.get("images") and len(self.images) < 2:
                    await self._label_images(n, q)
                    shot = await self._snapshot(q)
                    if shot:
                        self.images.append(shot)
                        logging.info("🖼️  В%d: варианты — картинки, прикладываю снимок с номерами.", n)
                elif q.get("qimg") and len(self.images) < 2:
                    src_url = q.get("qimgsrc")
                    # поиск по картинке — только когда вопрос про неё (ребус, схема, портрет);
                    # иллюстрации («пловец», «лыжник») дают в Яндексе шум и сбивают модель
                    if (IMAGE_SEARCH and src_url and q.get("qvisual") and self.img_fails < 2 and self.browser is not None
                            and self.img_searches < MAX_IMAGE_SEARCHES):
                        if src_url not in self.img_cache:
                            logging.info("🔍 В%d: ищу картинку из вопроса в Яндексе…", n)
                            self.img_searches += 1
                            try:
                                label, _ = await asyncio.wait_for(image_search(self.browser, src_url), IMAGE_SEARCH_TIMEOUT)
                            except Exception:
                                label = None
                            self.img_cache[src_url] = label
                        if self.img_cache.get(src_url):
                            q["qhint"] = self.img_cache[src_url]
                    shot = await self._snapshot(q, q["qimg"], badges=False)
                    if shot:
                        self.images.append(shot)
                        q["qshot"] = True
                        logging.info("🖼️  В%d: в вопросе картинка — прикладываю снимок вопроса.", n)
        self.all_done = bool(self.answered) and not todo and not [b for b in snap["nav"] if not b["disabled"]]
        lines = ["=== ВОПРОСЫ НА СТРАНИЦЕ (их нашёл скрипт; отвечай действием answer) ==="]
        if not todo and self.answered:   # вопросы кончились — возможно, на экране итог: запоминаем его сразу
            self.score_seen = await _read_score_once(self) or self.score_seen
        empty = bool(self.answered) and not qs and not snap["final"] and not [b for b in snap["nav"] if not b["disabled"]]
        self.empty_seen = self.empty_seen + 1 if empty else 0
        if self.empty_seen == 3:
            logging.info("Вопросов и кнопок нет уже 3 шага подряд — считаю тест законченным.")
        if not todo and self.answered and (self.empty_seen >= 3 or await self._result_page()):
            lines.append("На экране РЕЗУЛЬТАТ теста — тест завершён. Ничего не нажимай (особенно «Пройти ещё раз» / "
                         "«Показать ответы»), сразу вызови finish_test.")
            return "\n".join(lines)
        if not todo and self.answered and self._unseen(snap):
            lines.append(f"На экране вопрос {self._unseen(snap)} необычного вида: скрипт его не распознал, ответа ещё НЕТ. Сделай "
                         "screenshot и ответь через click / input / drag_and_drop по индексам, потом нажми «Ответить». "
                         "НЕ нажимай «Пропустить» и не вызывай finish_test.")
            self.all_done = False
            return "\n".join(lines)
        elif not todo and self.answered:
            lines.append("Новых вопросов пока нет (скрипт подождал и прокрутил страницу). Тест уже идёт — "
                         "НЕ нажимай «Начать» / «Пройти тест». Если на странице разбор ответов и есть кнопка "
                         "перехода дальше (Далее / Продолжить / Следующий вопрос) — нажми её через click, иначе — wait.")
        elif not qs and not snap["final"]:
            lines.append("Вопросов не найдено. Если это стартовая страница — нажми «Начать» через click. "
                         "Если вопрос есть, но его нет здесь (необычная механика) — click / input / "
                         "select_dropdown / drag_and_drop по индексам" + ("; если не понимаешь страницу — screenshot." if VISION_ON_DEMAND else "."))
        for n, q in enumerate(self.shown, start=1):
            lines.append(await self._describe(n, q))
            if q["key"] in self.click_hint and q["type"] == "order":
                lines.append("   ⚠️ Порядок через answer не встал. Ещё раз передай ВСЕ элементы, скопировав их текст точно; "
                             "если снова не выйдет — двигай элементы по одному (кнопки вверх/вниз через click или drag_and_drop).")
            elif q["key"] in self.click_hint and q["type"] == "text":
                lines.append("   ⚠️ Прошлый ответ поле не приняло. Дай другой через answer: только цифры, без пробелов и "
                             "запятых (для вопроса с вариантами — номера верных подряд, например 124).")
            elif q["key"] in self.click_hint:
                lines.append(f"   ⚠️ Через answer этот ответ не встал. Поставь его через click: найди вариант в списке "
                             "элементов и передай его index и text (точный текст варианта).")
        if len(todo) > len(self.shown):
            lines.append(f"…и ещё неотвеченных вопросов ниже: {len(todo) - len(self.shown)} (покажу после ответа на этот блок).")
        done = len(qs) - len(todo)
        if done:
            lines.append(f"Уже отвечено на странице: {done} (их не трогай).")
        nav_on = [b for b in snap["nav"] if not b["disabled"]]
        if snap["nav"]:
            if todo:
                lines.append(f"Кнопка «{snap['nav'][0]['text']}» есть — её нажмёт скрипт сам после ответа.")
            elif nav_on:
                lines.append(f"Вопросов без ответа на экране нет — кнопку «{nav_on[0]['text']}» нажми сам через click "
                             "(index и text из списка элементов).")
        if snap["final"]:
            names = ", ".join(f"«{b['text']}»" for b in snap["final"][:2])
            if todo:
                lines.append(f"Финальная кнопка {names}: сначала ответь на все вопросы.")
            elif nav_on:
                lines.append(f"Финальная кнопка {names} пока не нужна: тест идёт дальше, сначала «{nav_on[0]['text']}».")
            else:
                lines.append(f"Все вопросы отвечены, видна финальная кнопка {names} — " + _FINAL_INSTRUCTION)
        return "\n".join(lines)

    async def _describe(self, n: int, q: dict) -> str:
        t = q["type"]
        qt = q['text'] if len(q['text']) <= 400 else "…" + q['text'][-400:]
        cut = lambda s: s if len(s) <= 150 else s[:150] + "…"
        tname = _TYPE_NAMES[t] if not q.get("need") else f"нужно выбрать РОВНО {q['need']} варианта(ов)"
        head = f"В{n} [{tname}] «{qt or '(текст вопроса не найден — смотри страницу)'}»"
        if t in ("single", "multi") and _NEG_Q_RE.search(q["text"]):
            head += ("\n   Ищешь ОШИБКУ / ЛИШНЕЕ / ИСКЛЮЧЕНИЕ: проверь каждый вариант по отдельности и выбери тот, что "
                     "не подходит. В memory — одна короткая строка: «верно: …; ошибка/лишнее: …». "
                     "Не отвечай «все верны» — такой вариант есть.")
        if q.get("textimg"):
            head += ("\n   Сам вопрос — НА КАРТИНКЕ (снимок приложен). Сначала перепиши с неё задание и все числа по строкам "
                     "(не потеряй минусы), потом реши по шагам и сверь с вариантами. В интернете не ищи."
                     if q.get("qshot") else "\n   Сам вопрос — на картинке, а снимок не получился: вызови screenshot и прочитай его.")
        elif q.get("qshot"):
            head += ("\n   В вопросе картинка (ребус / схема / рисунок) — она на приложенном снимке. "
                     "Сначала опиши в memory, что на ней, потом отвечай." if q.get("qvisual") else
                     "\n   В вопросе есть картинка (на приложенном снимке). Если вопрос про неё (прибор, схема, "
                     "график) — опиши её в memory и отвечай по ней; если это просто иллюстрация — отвечай по сути вопроса.")
        music = _music_facts(q["text"])
        if music:
            head += "\n   🎵 " + music
        matrix = _matrix_facts(q["text"])
        if matrix:
            head += "\n   🧮 Посчитано скриптом точно (не пересчитывай, бери отсюда): " + matrix
        table = _shift_table(q["text"])
        if table:
            head += "\n   🔤 " + table
        if q.get("passages") and not self.literary:
            head += ("\n   📒 Отрывки из конспекта (скрипт подобрал их по словам вопроса — могут быть и НЕ про то). "
                     "Если ответ прямо виден в отрывке — отвечай ПО КОНСПЕКТУ, даже если в интернете или в твоей памяти "
                     "сказано иначе: тест составлен по нему (те же определения, формулировки, даты). "
                     "Если отрывки не про этот вопрос — отвечай как обычно:\n"
                     + "\n".join(f"      «{p}»" for p in q["passages"]))
        elif q.get("passages"):
            head += ("\n   📖 Отрывки из текста (скрипт подобрал их по словам вопроса — могут быть и НЕ про то). "
                     "Если ответ прямо виден в отрывке — отвечай по нему. Если отрывки не про это или вопрос на смысл "
                     "(тема, идея, почему, приём) — отвечай по своему знанию произведения и школьному разбору, "
                     "НЕ выбирай вариант только потому, что его слов нет в отрывках:\n"
                     + "\n".join(f"      «{p}»" for p in q["passages"]))
        if q.get("qhint"):
            head += (f"\n   Поиск по этой картинке в Яндексе: {q['qhint']}\n   "
                     "(для ребуса это часто прямо подсказывает слово; сверь с вариантами. "
                     "Если зашифровано понятие, а варианты — определения, выбери определение этого понятия.)")
        if t == "grid":
            body = ("строки: " + " | ".join(f"«{r}»" for r in q["grid"])
                    + "\n   столбцы: " + " | ".join(f"«{c}»" for c in q["cols"]))
        elif t in ("single", "multi") and q.get("images"):
            body = ("варианты — картинки без подписи, см. приложенный снимок: красные номера 1, 2, 3… стоят у вариантов. "
                    "Ответ — values=['Картинка N']:\n   "
                    + "\n   ".join(f"«{o['text']}»" + (f" — {o['hint']}" if o["hint"].startswith("Яндекс") else f" (файл: {o['hint']})")
                                     if o.get("hint") else f"«{o['text']}»" for o in q["options"]))
        elif t in ("single", "multi"):
            body = "варианты: " + " | ".join(f"«{cut(o['text'])}»" for o in q["options"])
        elif t == "text" and any(f.get("slider") for f in q["fields"]):
            body = ("ползунок — values=[число] для каждого ползунка по порядку: "
                    + " | ".join(f"{i}) «{f['label'] or 'ползунок'}» от {f['min']:g} до {f['max']:g}, шаг {f['step']:g}"
                                 for i, f in enumerate(q["fields"], 1)))
        elif t == "text":
            def _ctx(f):  # пропуск в контексте: «…с помощью ___ идентификации…»
                lab, aft = (f.get("label") or (q["text"] if len(q["fields"]) == 1 else ""))[-70:], f.get("after") or ""
                return f"«{lab} ___ {aft}»" if aft and not re.fullmatch(r"[\W\d]*", aft) else f"«{lab or '…'}»"
            blanks = any((f.get("after") or "").strip() and re.search(r"[а-яёa-z]{2}", f.get("after") or "", re.I)
                         for f in q["fields"])
            if len(q["fields"]) == 1:
                f = q["fields"][0]
                body = ("пропуск в тексте: " + _ctx(f)) if blanks else (
                    "поле для ответа" + (f" ({f['label']})" if f["label"] else ""))
                body += " — values=['ответ']"
            else:
                body = (f"полей: {len(q['fields'])} — values по порядку полей: "
                        + " | ".join(f"{i}) {_ctx(f)}" for i, f in enumerate(q["fields"], 1)))
                gaps = list(re.finditer(r"\.{3,}|…|_{2,}", q["text"]))
                if len(gaps) == len(q["fields"]):
                    k = iter(range(1, len(gaps) + 1))
                    numbered = re.sub(r"\.{3,}|…|_{2,}", lambda m: f"[{next(k)}]", q["text"])
                    body = (f"полей: {len(q['fields'])} — пропуски в тексте пронумерованы, values — слово для "
                            f"[1], [2], … по порядку: «{numbered.strip(' *')}»")
                    blanks = True
            if blanks:
                body += ("\n   Это пропуски в тексте: впиши слово в такой форме (род, число, падеж), чтобы оно "
                         "грамматически подходило к словам ДО и ПОСЛЕ пропуска.")
        elif t in ("select", "match"):
            opts = [o["text"] for o in q["rows"][0]["options"] if not o.get("ph")]
            if not opts:
                opts = await self._peek_dropdown(q, q["rows"][0])
            def _lbl(s):  # расшифровка номеров из той же строки таблицы — не часть подписи строки
                for code, txt in (q.get("legend") or {}).items():
                    s = re.sub(rf"\s*{re.escape(code)}\s*[).:\-—–]\s*{re.escape(txt[:40])}.*$", "", s)
                return s.strip()
            body = ("строки: " + " | ".join(f"«{_lbl(r['label'])}»" for r in q["rows"]) + "\n   " if t == "match" else "")
            legend = q.get("legend") or {}
            if legend and opts:
                body += "варианты (номер — что он значит; в ответе пиши номер):\n   " + "\n   ".join(
                    f"«{o}» — {legend[o]}" if o in legend else f"«{o}»" for o in opts)
            else:
                body += "варианты: " + (" | ".join(f"«{o}»" for o in opts) if opts else "(откроются при выборе — напиши текст варианта)")
                if q["key"] in self._dd_search:
                    body += ("\n   (это НЕ все варианты: список с поиском, показано начало. Знаешь ответ — напиши его, "
                             "даже если здесь его нет: скрипт найдёт сам)")
            order_like = re.search(r"последовательн|по порядку|в порядке|хронологи|очерёдност|очередност|порядок", q["text"], re.I)
            if not legend and opts and order_like and all(re.fullmatch(r"[0-9]{1,2}", o) for o in opts):
                body += ("\n   (номер = место в последовательности: 1 — первое, 2 — второе…; каждому событию "
                         "строки поставь его место)")
            elif not legend and opts and all(re.fullmatch(r"[0-9]{1,2}|[А-ЯЁA-Z]", o, re.I) for o in opts):
                body += ("\n   (что значат номера, скрипт не нашёл — посмотри на странице: screenshot; "
                         "НЕ расставляй номера по порядку наугад)")
        elif t == "order":
            body = "элементы (сейчас): " + " | ".join(f"«{i['text']}»" for i in q["items"])
        elif t == "pairs":
            body = ("слева: " + " | ".join(f"«{x}»" for x in q["left"])
                    + "\n   справа: " + " | ".join(f"«{x}»" for x in q["right"]))
        else:
            body = ("элементы: " + " | ".join(f"«{i['text']}»" for i in q["items"])
                    + "\n   места: " + " | ".join(f"«{z['text']}»" for z in q["zones"]))
        return f"{head}\n   {body}"

    def is_opinion(self, n: int) -> bool:
        """Вопрос о самом проходящем (тесты-личности, опросы): «Какой твой любимый цвет?»."""
        return 1 <= n <= len(self.shown) and (self.opinion_test or bool(_OPINION_RE.search(self.shown[n - 1]["text"])))

    def in_notes(self, q: dict) -> bool:
        """Вопрос по теме конспекта, который модель получила целиком. Посторонние вопросы (тест на эрудицию
        с чужим конспектом) сюда не попадают — для них поиск в интернете остаётся обязательным."""
        if not self.notes_whole:
            return False
        key = {st for st in _stems(_Q_NUM_RE.sub("", q["text"])) if st not in _REF_STOP}
        hit = sum(1 for st in key if REF.df.get(st))
        return bool(key) and hit >= min(2, len(key)) and hit >= len(key) * 0.5

    def verify_query(self, n: int) -> str | None:
        """Запрос для обязательной проверки (ударение / написание) или None."""
        if not (1 <= n <= len(self.shown)):
            return None
        q = self.shown[n - 1]
        if q.get("textimg"):
            return None   # искать нечего: слов вопроса скрипт не знает, их видит только модель на снимке
        opts = [o["text"] for o in q.get("options", [])]
        if q["type"] == "single" and sum(bool(_STRESS_RE.search(o)) for o in opts) >= 2:
            word = min((o for o in opts if _STRESS_RE.search(o)), key=len)
            return f"ударение в слове {word.lower()}"
        if _VERIFY_Q_RE.search(q["text"]):
            return self.query_for(n)
        if _OPINION_RE.search(q["text"]) or self.opinion_test:
            return None   # опрос — искать нечего
        labels = " ".join([q["text"]] + [r if isinstance(r, str) else r.get("label", "") for r in q.get("rows", [])]
                          + [f if isinstance(f, str) else f.get("label", "") for f in q.get("fields", [])])
        if _REG_FORM_RE.search(labels):
            return None   # форма регистрации — искать нечего
        trope = _TROPE_RE.search(q["text"] + " " + " ".join(o["text"] for o in q.get("options", [])))
        if self.literary and _LIT_ANALYSIS_RE.search(q["text"]) and not trope:
            return self.query_for(n)   # «тема», «почему ушёл», «что символизирует» — в тексте прямо не сказано
        if self.in_notes(q):
            return None   # весь конспект уже у модели; если темы там нет, она вызовет поиск сама
        if q.get("passages") and q.get("ref_strong"):
            return None   # деталь сюжета — ответ в отрывках из текста
        # любой вопрос на знание (кроме расчётов): модель часто «уверенно» ошибается — сверяем с интернетом
        if VERIFY_ALL_KNOWLEDGE and q["type"] in ("single", "multi", "text", "select", "match", "pairs") and not self._is_calc(q):
            return self.query_for(n)
        # варианты-картинки: модель выбирает по памяти и легко путает (Хрущёв ↔ Брежнев) — сначала поиск
        if q.get("images") or _DATE_Q_RE.search(q["text"]):
            return self.query_for(n)
        # тест по произведению, а текста нет: детали сюжета модель выдумывает — сначала поиск
        if self.literary and q["type"] in ("single", "multi", "text"):
            return self.query_for(n)
        return None

    def _show_count(self, todo: list) -> int:
        """Сколько вопросов показать модели за шаг. Вопрос на знание — строго по одному: иначе модель
        отвечает на всю пачку по памяти, а поиском проверяется только первый. Пачкой — только то,
        что не ищется (опрос / тест-личность, задачи на расчёт)."""
        n = 0
        for q in todo[:MAX_SHOWN_QUESTIONS]:
            if not (self.opinion_test or _OPINION_RE.search(q["text"]) or self._is_calc(q)):
                break
            n += 1
        return max(n, 1)

    @staticmethod
    def _is_calc(q: dict) -> bool:
        """Задача на расчёт / логику — решается, а не ищется."""
        # номер вопроса с сайта («17 вопрос», «3.») — не число из условия
        text = _Q_NUM_RE.sub("", q["text"].lstrip("…"))
        if _is_cipher_task(text) or _is_board_task(q) or _LOGIC_RE.search(text) or _MUSIC_RE.search(text):
            return True
        # «Параллакс равен 0,05″. Найдите расстояние…» — число в условии и просят найти величину
        if (q["type"] == "text" and re.search(r"\d", text) and re.search(r"\b(?:найдите|рассчитайте|определите)\b", text, re.I)
                and not re.search(r"предложени|\bслов|текст|абзац|\bгод[ауе]?\b|\bвек", text, re.I)):
            return True
        if _COMPUTE_RE.search(text) and (re.search(r"\d", text) or _numeric_options(q)
                                         or re.search(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]", text)):
            return True
        # число в названии («Dota 2», «Windows 10», «Железный человек 3») — не данные задачи
        text = re.sub(r"\b([A-Z][a-zA-Z'’]+|[А-ЯЁ][а-яё]+(?:\s+[а-яё]+)?)\s+\d{1,2}\b(?!\s*[-+×x*/:=,.]?\s*\d)"
                      r"(?!\s*(?:к|м|мк|М)?(?:Ом|В|А|Вт|Дж|м|г|т|с|мин|ч|л|Н|Па|руб|см|мм|км|кг|раз|шт|°|%)(?![а-яё]))",
                      r"\1", text)
        # «сочетание бутонов», «вектор развития», «функция органа» — математические слова бывают и в обычном
        # тексте: задачей считаем, только если есть числа / формулы или ответы — числа
        if _hard_reason(q) and (re.search(r"[\d=+×÷^√∫∑²³]|\b[xyzXYZ]\b|\w\s*\)\s*'|\b(?:ln|lg|log|sin|cos|tg|ctg)\s*\w", text)
                                or _numeric_options(q)):
            return True
        if re.search(r"\d\s*[-+×x*/:−÷·⋅^=]\s*\d|вычисл|посчита|найдите значени|реши\w*\b|сколько будет", text, re.I):
            return True
        if _numeric_options(q) and re.search(r"\d", text):
            return True   # «Сколько см в 2 м 35 см?» → «235 см»: в условии числа, ответы — числа → считать, а не искать
        if re.search(r"умнож|раздел|подел|сложи|вычт|сократ|переведи|выразите|сколько\s+(стоя|стои|будет|получ|всего|раз)"
                     r"|во сколько раз|на сколько", text, re.I) and re.search(r"\d", text):
            return True
        if any(f.get("slider") for f in q.get("fields", [])):
            return True
        # текстовая задача: в условии величины с единицами и просят найти / определить / сколько
        if (len(re.findall(r"\d+(?:[.,]\d+)?\s*(?:к|м|мк|М)?(?:Ом|В|А|Вт|Дж|м|г|т|с|мин|ч|л|Н|Па|см|мм|км|кг|°|%)(?![а-яё])"
                           r"|\d+(?:[.,]\d+)?\s*(?:минут|час|секунд|метр|километр|грамм|литр|рубл)", text)) >= 2
                and re.search(r"найди|определи|рассчита|вычисли|чему равн|сколько|какова?\b|каков\b|какое количество|какая сила",
                              text, re.I)):
            return True
        return False

    def query_for(self, n: int) -> str | None:
        """Запрос для поиска по вопросу В{n}: текст вопроса + варианты."""
        if not (1 <= n <= len(self.shown)):
            return None
        q = self.shown[n - 1]
        opts = [o["text"] for o in q.get("options", [])][:5]
        if q["type"] == "pairs":
            opts = q["left"][:5]
        if q.get("images"):  # варианты «Картинка N» в запросе бесполезны — только суть вопроса
            opts = []
        text = _Q_NUM_RE.sub("", q["text"].lstrip("…").replace("*", " ")).strip()
        # служебные хвосты сайта («Выберите один из 6 вариантов ответа:») — шум для поисковика
        text = re.sub(r"\s*(?:Выберите\s+(?:один|несколько)\s+из\s+\d+\s+вариант\w*\s+ответ\w*|"
                      r"Можно\s+выбрать\s+несколько\s+вариантов|Варианты\s+ответов|Запишите\s+ответ|Введите\s+ответ)\s*:?\s*", " ", text, flags=re.I).strip()
        if q["type"] == "match" and q.get("rows") and len(_stems(text)) < 4:
            # заголовок сопоставления («Описание», «Герой романа») для поисковика пуст — суть в строках
            labels = [r.get("label", "") for r in q["rows"]]
            # короткие строки (имена, термины) — все сразу; длинные (описания) — только первая
            text = f"{text} " + (" ".join(labels) if all(len(l) <= 40 for l in labels) else labels[0][:120])
            if not opts:
                opts = [o.get("text", "") for o in q["rows"][0].get("options", [])][:5]
        legend = q.get("legend") or {}
        if legend:
            # варианты-номера («1», «2») поисковику пусты — их смысл («18 лет», «Лебезятников») в легенде
            opts = [legend.get(o, o) for o in opts]
        if len(text) > 180:
            text = text[-180:].split(" ", 1)[-1]   # не с середины слова («е нашей страны…»)
        if self.literary and self.literary.lower() not in text.lower():
            text = f"{self.literary} {text}"      # «Городок в табакерке» + вопрос — иначе ищет что попало
        elif (self.topic and not set(_stems(self.topic)) & set(_stems(text))
              and len([s for s in _stems(text) if s not in _REF_STOP]) < 7
              # имя собственное в середине вопроса («архиепископ Варлаам») — само по себе точный запрос
              and not re.search(r"(?<=[а-яёa-z,]\s)[А-ЯЁA-Z][а-яёa-z]{2,}", text)):
            # тема нужна коротким вопросам («Что это за фильм?»); длинный вопрос сам себя описывает
            text = f"{self.topic} {text}"         # «Химия оксиды» + «Какой из них амфотерный?»
        return re.sub(r"\s+", " ", text + " " + " ".join(opts)).strip()[:250] or None

    def key_of(self, n: int) -> str | None:
        m = self._map_number(n)   # модель часто пишет номер с сайта («13»), а не номер из блока («В1»)
        return self.shown[m - 1]["key"] if m is not None and 1 <= m <= len(self.shown) else None

    def remember_prior(self, n: int, values: list) -> None:
        if 1 <= n <= len(self.shown) and len(values) == 1:
            self.prior_answer[self.shown[n - 1]["key"]] = str(values[0])

    def deep_extract(self, query: str):
        """Для глубокого поиска: функция page_text → абзацы страницы про вопрос, по которому ищем (или '')."""
        q = self._search_target(query)
        return (lambda text: _relevant_paragraphs(text, q)) if q is not None else None

    def answer_check(self, query: str):
        """Проверка выдачи для вопроса, по которому ищем: функция text → есть ли там ответ. None — не проверять."""
        q = self._search_target(query)
        return (lambda text: _answer_in_results(text, q)) if q is not None else None

    def _search_target(self, query: str):
        """Вопрос на экране, к которому относится поисковый запрос (больше всего общих слов)."""
        qs = set(_stems(query))
        best, score = None, 0
        for q in self.shown:
            if q["type"] not in ("single", "multi") or not q.get("options") or self._is_calc(q):
                continue
            k = len(qs & set(_stems(q["text"])))
            if k > score:
                best, score = q, k
        return best if best is not None and score >= 2 else None

    def note_search(self, text: str) -> str:
        """По выдаче поиска определяет ударение в вопросах-ударениях. Возвращает подсказку для модели."""
        notes = []
        for n, q in enumerate(self.shown, 1):
            opts = [o["text"] for o in q.get("options", [])]
            if q["type"] != "single" or sum(bool(_STRESS_RE.search(o)) for o in opts) < 2:
                continue
            win = _stress_from_text(text, opts)
            if win:
                self.stress_hint[q["key"]] = win
                notes.append(f"Скрипт: по выдаче поиска для В{n} правильное ударение — «{win}».")
        for n, q in enumerate(self.shown, 1):
            if q["type"] in ("single", "multi") and not any(_STRESS_RE.search(o["text"]) for o in q["options"]):
                hint = _option_evidence(text, q, self.prior_answer.get(q["key"], ""))
                if hint:
                    notes.append(f"Скрипт: В{n} — {hint}")
        return "\n".join(notes)

    def _map_number(self, n: int, values: list[str] | None = None) -> int | None:
        """Модель часто пишет номер вопроса с сайта («10»), а не номер из блока (В1)."""
        if 1 <= n <= len(self.shown):
            return n
        for i, q in enumerate(self.shown, 1):
            if re.match(rf"^\W*(вопрос\s*)?{n}\b", q["text"].lstrip("…"), re.I) or re.search(rf"·\s*{n}\.", q["text"]):
                return i
        if len(self.shown) != 1:
            return None
        # один вопрос в блоке, а номер чужой: это либо опечатка в номере, либо ответ НАПЕРЁД на вопрос,
        # которого ещё нет в блоке (модель видит всю страницу) — его нельзя вписать в текущий
        q = self.shown[0]
        if q["type"] in ("single", "multi") and q.get("options") and values:
            texts = [o["text"] for o in q["options"]]
            return 1 if all(_closest_options([v], texts, 0.75) for v in values) else None
        site = re.match(r"^\W*(?:вопрос\s*)?(\d{1,3})\b", q["text"].lstrip("…"), re.I)
        if site and n > int(site.group(1)):
            return None   # номер больше текущего — ответ на следующий вопрос
        return 1

    # --- действия ---
    async def _click(self, frame, qa_id: str) -> str | None:
        loc = frame.locator(f'[data-qa="{qa_id}"]').first
        try:
            await loc.click(timeout=3000)
        except Exception:
            if await self.close_popups():  # клик перехватило всплывающее окно
                try:
                    await loc.click(timeout=3000)
                    await asyncio.sleep(0.15)
                    return None
                except Exception:
                    pass
            try:
                await loc.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")
            except Exception as e:
                return f"не удалось кликнуть ({str(e).splitlines()[0][:120]})"
        try:  # убрать мышь: подсветка при наведении не должна сойти за выбор
            await self.page.mouse.move(2, 2)
        except Exception:
            pass
        await asyncio.sleep(0.15)
        return None

    async def _wait_change(self, keys: frozenset, timeout: float = 4.0) -> bool:
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            await asyncio.sleep(0.3)
            try:
                now = {q["key"] for q in (await self.analyze())["questions"]}
            except Exception:
                continue
            if not keys & now:
                return True
        return False

    async def answer(self, n: int, values: list[str]) -> ActionResult:
        if self.stale:
            return ActionResult(extracted_content=f"В{n} пропущен: страница уже сменилась, смотри новые вопросы.")
        m = self._map_number(n, values)
        if m is None:
            logging.info("Вопроса В%d нет в блоке (там В1–В%d).", n, len(self.shown))
            return ActionResult(error=f"Вопроса В{n} нет в блоке «ВОПРОСЫ НА СТРАНИЦЕ» (там В1–В{len(self.shown)}): "
                                      "question — это номер В из блока, а не номер вопроса на сайте.")
        if m != n:
            logging.info("Номер В%d → В%d (модель указала номер вопроса с сайта).", n, m)
            n = m
        key = self.shown[n - 1]["key"]
        if key in self.answered:
            return ActionResult(error=f"В{n} уже отвечен ({self.answered[key]}). Повторно не отвечаю.")
        # модель иногда сбивается в JSON и пишет «]}**14**» — убираем обломки скобок, сам ответ остаётся
        values = [re.sub(r"^[\]}][\]}{\[\"*\s]*|(?<=\*)\*+$|\*+$", "", v) if re.match(r"\s*[\]}]", v) else v for v in values]
        values = [_clean(v) for v in values if _clean(v)]
        if not values:
            return ActionResult(error="Пустой ответ: передай values=['...'].")
        hint = self.stress_hint.get(key)
        if hint and values != [hint]:
            logging.info("Ударение по выдаче поиска: «%s», модель выбрала «%s» — ставлю «%s».", hint, values[0], hint)
            values = [hint]

        snap = await self.analyze()
        q = next((x for x in snap["questions"] if x["key"] == key), None)
        if q is None:
            self.stale = True
            return ActionResult(extracted_content=f"В{n} пропущен: вопроса уже нет на странице (она сменилась).")

        handler = {
            "single": self._do_single, "multi": self._do_multi, "text": self._do_text,
            "select": self._do_rows, "match": self._do_rows, "grid": self._do_grid,
            "order": self._do_order, "match_drag": self._do_match_drag,
            "pairs": self._do_pairs,
        }[q["type"]]
        try:
            err = await handler(q, values)
        except Exception as e:
            err = f"ошибка выполнения: {str(e).splitlines()[0][:200]}"
        if err and "не найден" in err and q["type"] in ("single", "multi"):
            # вариант написан неточно: берём ближайший по тексту (при повторной ошибке — смелее)
            self._fails[key] = self._fails.get(key, 0) + 1
            fixed = _closest_options(values, [o["text"] for o in q["options"]], 0.75 if self._fails[key] < 2 else 0.5)
            if fixed and fixed != values:
                logging.info("🎯 В%d: варианта «%s» нет — беру ближайший: «%s».", n, " | ".join(values), " | ".join(fixed))
                values = fixed
                try:
                    err = await handler(q, values)
                except Exception as e:
                    err = f"ошибка выполнения: {str(e).splitlines()[0][:200]}"
        LAST_ACTION["failed"] = bool(err)
        if err:
            logging.info("Ответ на В%d не поставлен: %s", n, err)
            self._hard_fails[key] = self._hard_fails.get(key, 0) + 1
            if self._hard_fails[key] >= 3 and q["type"] in ("single", "multi") and q.get("options"):
                # третий раз мимо: ставим ближайший к ответу модели вариант (лучше, чем вечный повтор)
                fixed = _closest_options(values, [o["text"] for o in q["options"]], 0.0)
                if fixed:
                    try:
                        err2 = await handler(q, fixed)
                    except Exception as e:
                        err2 = str(e)[:100]
                    if not err2:
                        logging.info("🎯 В%d: 3 раза не удалось — поставил ближайший вариант «%s».", n, " | ".join(fixed))
                        err, values = "", fixed
            if err and self._hard_fails[key] >= 3:
                # тот же вопрос не получается в третий раз — дальше будет только бесконечный повтор
                self.skipped.add(key)
                self.stale = True
                logging.info("⏭️  В%d не удаётся ответить 3 раза подряд — пропускаю его и иду дальше.", n)
                return ActionResult(error=f"Ответ на В{n} поставить не удалось 3 раза — скрипт пропустил этот вопрос. "
                                          "Отвечай на остальные вопросы из блока.")
            return ActionResult(error=f"Ответ на В{n} НЕ поставлен: {err}")
        LAST_ACTION["failed"] = False
        self._hard_fails.pop(key, None)

        searched = SEARCH_STATE["since_answer"] > 0
        SEARCH_STATE["since_answer"] = 0
        self.answered[key] = values
        if q.get("counter"):
            self.done_counters.add(q["counter"])
        self._test_frame = q["frame"]
        self._last_answer_ts = time.perf_counter()
        entry = {"type": q["type"], "question": q["text"], "answer": values, "searched": searched, "nav": ""}
        self.log.append(entry)
        logging.info("✍️  В%d [%s] «%s» → %s", n, q["type"], _short(q["text"]), " | ".join(values))

        nav_msg = await self._after_answer(q, snap)
        entry["nav"] = nav_msg
        return ActionResult(
            extracted_content=f"В{n}: ответ поставлен ({' | '.join(values)}). {nav_msg}".strip(),
            long_term_memory=f"Ответил на «{_short(q['text'], 60)}»: {' | '.join(values)}",
        )

    async def _after_answer(self, q: dict, before: dict) -> str:
        """Автопереход или «Далее»: решает код, сравнивая вопросы до и после."""
        key = q["key"]
        others = {x["key"] for x in before["questions"]} - {key}

        qtext = _norm(q["text"])

        def advanced(s) -> bool:
            now = {x["key"] for x in s["questions"]}
            if q["type"] in ("order", "match_drag"):  # после перетаскивания вопрос «меняет вид» — не признак
                return False
            # ключ вопроса после ответа может измениться (выбранный пункт списка, текст в поле) —
            # если на странице тот же текст вопроса того же типа, вопрос никуда не делся
            if any(_norm(x["text"]) == qtext and x["type"] == q["type"] for x in s["questions"]):
                return False
            return key not in now and not (others & now)

        snap = await self.analyze()
        if advanced(snap):
            self.stale = True
            return "Вопрос сменился сам (автопереход)."
        if any(not self.is_answered(x) for x in snap["questions"]):
            return ""  # на странице есть ещё вопросы — сначала они
        await asyncio.sleep(AUTO_ADVANCE_WAIT)
        snap = await self.analyze()
        keys = frozenset(x["key"] for x in snap["questions"]) | {key}
        if advanced(snap):
            self.stale = True
            return "Вопрос сменился сам (автопереход)."
        navs = [b for b in snap["nav"] if not b["disabled"]]
        if navs:
            return await self._press_nav(snap, keys)
        if snap["final"]:
            return f"Все вопросы отвечены, видна финальная кнопка «{snap['final'][0]['text']}» — {_FINAL_INSTRUCTION}"
        return ("Кнопки «Далее» нет. Если вопрос не сменится — возможно, вопросы ниже: прокрути страницу (scroll), "
                "или нажми нужную кнопку через click.")

    def _unseen(self, snap: dict) -> str:
        """Номер вопроса на экране («Вопрос 3 из 10»), если на него ещё не отвечали, иначе ''."""
        c = "" if snap["questions"] else snap.get("counter") or ""
        return c if c and self.done_counters and c not in self.done_counters else ""

    def _may_press(self, snap: dict, text: str) -> bool:
        """Можно ли скрипту нажать «Далее»/«Ответить» самому. Нельзя, если вопрос на странице не распознан:
        сортировка и сопоставление часто оживают на полсекунды позже кнопок, и вопрос ушёл бы без ответа."""
        if snap["questions"]:
            return True
        return not _ANSWER_BTN_RE.search(text) and not self._unseen(snap)

    async def _press_nav(self, snap: dict, keys: frozenset) -> str:
        """Жмёт «Далее»/«Ответить». Если после «Ответить» вопрос закрылся, а новых вопросов нет
        и появилась «Далее» — жмёт и её (до 3 кнопок подряд)."""
        self._idle_sig = None
        pressed = []
        for _ in range(3):
            navs = [b for b in snap["nav"] if not b["disabled"]]
            if not navs:
                break
            b = navs[0]
            if pressed and not self._may_press(snap, b["text"]):
                return f"Скрипт нажал «{' → '.join(pressed)}» — открывается следующий вопрос."
            self._nav_pressed[keys] = self._nav_pressed.get(keys, 0) + 1
            err = await self._click(b["frame"], b["id"])
            if err:
                return f"Скрипт не смог нажать «{b['text']}» ({err}) — нажми её сам через click."
            pressed.append(b["text"])
            self.stale = True
            await self._wait_change(keys)
            snap = await self.analyze()
            if any(not self.is_answered(x) for x in snap["questions"]):
                return f"Скрипт нажал «{' → '.join(pressed)}» — открыт следующий вопрос."
            if keys & {x["key"] for x in snap["questions"]}:
                break  # вопрос остался на месте — повторно не жмём
            keys = frozenset(x["key"] for x in snap["questions"]) | {"nav:" + b["text"]}
        if snap["final"] and not any(not self.is_answered(x) for x in snap["questions"]):
            return (f"Скрипт нажал «{' → '.join(pressed)}». Все вопросы отвечены, видна финальная кнопка "
                    f"«{snap['final'][0]['text']}» — {_FINAL_INSTRUCTION}")
        return f"Скрипт нажал «{' → '.join(pressed)}», но новый вопрос не появился — посмотри на страницу."

    async def _states(self, frame, ids: list[str]) -> list:
        return await frame.evaluate(_OPTION_STATE_JS, ids)

    async def _do_single(self, q, values):
        if len(values) != 1:
            return "в этом вопросе один ответ — передай один вариант."
        texts = [o["text"] for o in q["options"]]
        i, err = _pick(_img_value(values[0], texts), texts)
        if err:
            return err
        o = q["options"][i]
        if o["sel"]:
            return None  # уже выбран — повторный клик мог бы снять выбор
        err = await self._click(q["frame"], o["id"])
        if err:
            return err
        if o["iid"]:
            st = (await self._states(q["frame"], [o["iid"]]))[0]
            if st is False:  # клик по подписи не сработал — кликаем прямо по radio
                await q["frame"].locator(f'[data-qa="{o["iid"]}"]').first.check(force=True, timeout=3000)
                if (await self._states(q["frame"], [o["iid"]]))[0] is False:
                    return f"вариант «{o['text']}» не отметился."
        return None

    async def _do_grid(self, q, values):
        rows = list(q["grid"])
        plan, done_rows = [], set()
        for v in values:
            v = v.strip("«»'\" ")
            parts = _PAIR_RE.split(v, maxsplit=1)
            if len(parts) != 2:
                m = re.match(r"^(.+?)\s*:\s*(.+)$", v)
                parts = [m.group(1), m.group(2)] if m else parts
            if len(parts) != 2:
                return f"«{v}»: пиши пары 'строка → столбец'."
            ri, err = _pick(parts[0].strip("«»'\" "), rows, "строка")
            if err:
                return err
            cols = list(q["grid"][rows[ri]])
            ci, err = _pick(parts[1].strip("«»'\" "), cols, "столбец")
            if err:
                return err
            plan.append(q["grid"][rows[ri]][cols[ci]])
            done_rows.add(ri)
        if len(done_rows) < len(rows):
            return f"нужен ответ для КАЖДОЙ строки ({len(rows)}), а дано для {len(done_rows)}."
        for i in plan:
            o = q["options"][i]
            if o["sel"]:
                continue
            err = await self._click(q["frame"], o["id"])
            if err:
                return f"«{o['text']}»: {err}"
            if o["iid"] and (await self._states(q["frame"], [o["iid"]]))[0] is False:
                await q["frame"].locator(f'[data-qa="{o["iid"]}"]').first.check(force=True, timeout=3000)
        return None

    async def _do_multi(self, q, values):
        texts = [o["text"] for o in q["options"]]
        want = set()
        for v in values:
            i, err = _pick(_img_value(v, texts), texts)
            if err:
                return err
            want.add(i)
        for i, o in enumerate(q["options"]):
            ids = [o["iid"] or o["id"]]
            cur = (await self._states(q["frame"], ids))[0]
            if bool(cur) == (i in want):
                continue
            if cur is False and i not in want and not o["iid"]:
                continue  # у самодельного варианта состояние неизвестно — лишний раз не кликаем
            err = await self._click(q["frame"], o["id"])
            if err:
                return f"«{o['text']}»: {err}"
        if any(o["iid"] for o in q["options"]):
            states = await self._states(q["frame"], [o["iid"] for o in q["options"]])
            wrong = [i for i, s in enumerate(states) if s is not None and bool(s) != (i in want)]
            for i in wrong:   # клик не попал (перекрыто, вне экрана) — ставим отметку напрямую
                loc = q["frame"].locator(f'[data-qa="{q["options"][i]["iid"]}"]').first
                try:
                    await loc.scroll_into_view_if_needed(timeout=2000)
                    await (loc.check if i in want else loc.uncheck)(force=True, timeout=3000)
                except Exception:
                    pass
            if wrong:
                states = await self._states(q["frame"], [o["iid"] for o in q["options"]])
                wrong = [q["options"][i]["text"] for i, s in enumerate(states) if s is not None and bool(s) != (i in want)]
            if wrong:
                return "не удалось выставить отметки у: " + ", ".join(f"«{w}»" for w in wrong)
        return None

    async def _do_text(self, q, values):
        fields = q["fields"]
        if len(values) != len(fields):
            if len(fields) == 1:
                values = [", ".join(values)]
            else:
                return f"полей {len(fields)}, а значений {len(values)} — дай значение для каждого поля по порядку."
        for f, v in zip(fields, values):
            loc = q["frame"].locator(f'[data-qa="{f["id"]}"]').first
            if f.get("slider"):
                err = await self._set_slider(loc, f, v)
                if err:
                    return err
                continue
            try:
                await loc.fill(v, timeout=3000)
            except Exception:
                v = v.replace(",", ".")  # input type=number не принимает запятую
                await loc.fill(v, timeout=3000)
            try:
                await loc.dispatch_event("change")
                await loc.evaluate("e => e.blur()")
            except Exception:
                pass
            try:
                got = await loc.input_value()
            except Exception:
                got = await loc.inner_text()
            if _clean(got) != _clean(v) and not _clean(got):
                # поле только для цифр молча стирает «1, 2, 4» — номера вариантов пишут туда подряд: «124»
                if re.fullmatch(r"\s*\d(?:\s*[,;. ]\s*\d)+\s*", v) and (len(re.findall(r"\d", v)) > 2 or re.search(r"[\s;]", v.strip())):
                    v = "".join(re.findall(r"\d", v))
                    await loc.fill(v, timeout=3000)
                    await loc.dispatch_event("change")
                    await loc.evaluate("e => e.blur()")
                    got = await loc.input_value()
                if not _clean(got):
                    return (f"поле не приняло «{v}» и осталось пустым: оно только для цифр. Дай одно число; если вопрос "
                            "с вариантами — номера верных вариантов по порядку подряд, без пробелов и запятых, например 124.")
            if _clean(got) != _clean(v):
                return f"в поле записалось «{got}» вместо «{v}»."
        return None

    async def _set_slider(self, loc, f, v) -> str | None:
        m = re.search(r"-?\d+(?:[.,]\d+)?", v)
        if not m:
            return f"для ползунка нужно число от {f['min']:g} до {f['max']:g}, а не «{v}»."
        x = min(max(float(m.group().replace(",", ".")), f["min"]), f["max"])
        if await loc.evaluate("e => e.matches('input[type=range]')"):
            await loc.evaluate("""(e, x) => {
                const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                set.call(e, String(x));
                e.dispatchEvent(new Event('input', {bubbles: true}));
                e.dispatchEvent(new Event('change', {bubbles: true}));
            }""", x)
            got = float(await loc.input_value())
        else:  # самодельный ползунок: Home, затем стрелка вправо нужное число раз
            await loc.click(timeout=3000)
            await loc.press("Home")
            steps = int(round((x - f["min"]) / f["step"]))
            for _ in range(min(steps, 300)):
                await loc.press("ArrowRight")
            got = float(await loc.get_attribute("aria-valuenow") or "nan")
        if abs(got - x) > f["step"] / 2:
            return f"ползунок встал на {got:g} вместо {x:g}."
        return None

    def _row_plan(self, q, values) -> tuple[list[tuple[dict, str]] | None, str | None]:
        rows = q["rows"]
        if len(rows) == 1:
            return [(rows[0], values[0])], None
        if all(_PAIR_RE.search(v) for v in values):
            plan = []
            for v in values:
                left, right = _PAIR_RE.split(v, maxsplit=1)
                i, err = _pick(left, [r["label"] for r in rows], "строка")
                if err:
                    return None, err
                plan.append((rows[i], right))
            return plan, None
        if len(values) == len(rows):
            return list(zip(rows, values)), None
        return None, f"строк {len(rows)} — передай пары 'строка → вариант' для каждой."

    async def _do_rows(self, q, values):
        plan, err = self._row_plan(q, values)
        if err:
            return err
        # все строки — иначе сайт ответит «Ответьте, пожалуйста, на вопрос»
        missing = [r["label"] for r in q["rows"] if not r.get("chosen") and all(r is not p[0] for p in plan)]
        if missing and len(q["rows"]) > 1:
            return "нет ответа для строк: " + " | ".join(f"«{m}»" for m in missing) + " — передай пары для ВСЕХ строк."
        legend = q.get("legend") or {}
        if legend:  # модель написала расшифровку вместо номера («→ Обезличенная информация…») — переводим в номер
            codes, texts = list(legend), list(legend.values())
            fixed = []
            for row, value in plan:
                v = value.strip()
                if v not in codes:
                    v2 = re.sub(r"^\s*([0-9]{1,2}|[А-ЯЁA-Z])\s*[).:—–-]\s*.*$", r"\1", v)
                    if v2 in codes:
                        v = v2
                    else:
                        i, e2 = _pick(v, texts)
                        if e2 is None:
                            v = codes[i]
                fixed.append((row, v))
            plan = fixed
        for row, value in plan:
            err = await (self._choose_native(q["frame"], row, value) if row["sid"] else self._choose_dropdown(q, row, value))
            if err:
                return (f"«{row['label']}»: " if row["label"] else "") + err
        return None

    async def _choose_native(self, frame, row, value):
        opts = [o for o in row["options"] if not o.get("ph")]
        i, err = _pick(value, [o["text"] for o in opts])
        if err:
            return err
        loc = frame.locator(f'[data-qa="{row["sid"]}"]').first
        await loc.select_option(index=opts[i]["i"], force=True, timeout=3000)
        got = await loc.evaluate("e => e.selectedIndex")
        return None if got == opts[i]["i"] else f"пункт «{opts[i]['text']}» не выбрался."

    async def _open_dropdown(self, frame, row) -> list[dict]:
        for _ in range(2):  # если список был открыт, первый клик его закрывает
            await frame.evaluate(_POPUP_JS, ["mark", ""])
            await self._click(frame, row["id"])
            await asyncio.sleep(0.4)
            opts = await frame.evaluate(_POPUP_JS, ["list", f"p{self.gen}_"])
            if opts:
                return opts
        return []

    async def _peek_dropdown(self, q, row) -> list[str]:
        """Открывает самодельный список, читает пункты и закрывает (для подсказки модели)."""
        ck = q["key"]
        if ck not in self._dd_cache:
            try:
                opts = await self._open_dropdown(q["frame"], row)
                if opts and await q["frame"].evaluate(_POPUP_JS, ["search", f"f{self.gen}_"]):
                    self._dd_search.add(ck)
                await self.page.keyboard.press("Escape")
                await asyncio.sleep(0.2)
                if opts and await q["frame"].evaluate(_ANY_VISIBLE_JS, [o["id"] for o in opts]):
                    await self._click(q["frame"], row["id"])  # Escape не закрыл — закрываем кликом
            except Exception:
                opts = []
            self._dd_cache[ck] = [o["text"] for o in opts][:20]
        return self._dd_cache[ck]

    async def _choose_dropdown(self, q, row, value):
        frame = q["frame"]
        opts = await self._open_dropdown(frame, row)
        if not opts:
            return "список не открылся."
        i, err = _pick(value, [o["text"] for o in opts], "пункт")
        if err:
            # список с поиском показывает только часть пунктов — вписываем ответ в его строку поиска
            find = await frame.evaluate(_POPUP_JS, ["search", f"f{self.gen}_"])
            if find:
                await frame.locator(f'[data-qa="{find[0]["id"]}"]').first.fill(value, timeout=2000)
                await asyncio.sleep(0.6)
                found = await frame.evaluate(_POPUP_JS, ["list", f"s{self.gen}_"])
                if found:
                    i, err2 = _pick(value, [o["text"] for o in found], "пункт")
                    if not err2:
                        opts, err = found, None
        if err:
            await self.page.keyboard.press("Escape")
            await asyncio.sleep(0.15)
            if await frame.evaluate(_ANY_VISIBLE_JS, [o["id"] for o in opts]):
                await self._click(frame, row["id"])   # Escape не закрыл список — закрываем кликом
            return err
        err = await self._click(frame, opts[i]["id"])
        if err:
            return err
        await asyncio.sleep(0.3)
        try:   # пометка «выбрано»: у самодельного списка после выбора просто меняется текст
            await frame.locator(f'[data-qa="{row["id"]}"]').first.evaluate("e => e.setAttribute('data-qa-dd', '1')", timeout=500)
        except Exception:
            pass
        return None

    async def _drag(self, frame, src_id: str, dst_id: str, up: bool, check) -> bool:
        """Перетаскивание тремя способами по очереди, пока check() не подтвердит результат:
        drag_to → пошаговая эмуляция мыши (SortableJS и др.) → HTML5-события."""
        src = frame.locator(f'[data-qa="{src_id}"]').first
        dst = frame.locator(f'[data-qa="{dst_id}"]').first
        try:
            await src.drag_to(dst, timeout=3000)
            await asyncio.sleep(0.4)
            if await check():
                return True
        except Exception:
            pass
        try:
            await src.scroll_into_view_if_needed(timeout=2000)
            sb, db = await src.bounding_box(), await dst.bounding_box()
            if sb and db:
                m = self.page.mouse
                sx, sy = sb["x"] + sb["width"] / 2, sb["y"] + sb["height"] / 2
                dx, dy = db["x"] + db["width"] / 2, db["y"] + db["height"] * (0.25 if up else 0.75)
                await m.move(sx, sy)
                await m.down()
                await m.move(sx + 4, sy + 4, steps=3)
                await m.move(dx, dy, steps=15)
                await asyncio.sleep(0.2)
                await m.move(dx, dy + 1)
                await m.up()
                await asyncio.sleep(0.4)
                if await check():
                    return True
        except Exception:
            pass
        try:
            await frame.evaluate(_HTML5_DRAG_JS, [src_id, dst_id, up])
            await asyncio.sleep(0.4)
            return await check()
        except Exception:
            return False

    async def _do_order(self, q, values):
        items = q["items"]
        texts = [it["text"] for it in items]
        picked = []
        for v in values:
            i, err = _pick(v, texts, "элемент")
            if err:
                return err
            picked.append(i)
        if len(set(picked)) != len(items) or len(picked) != len(items):
            return f"перечисли ВСЕ {len(items)} элементов, каждый один раз."
        want = [texts[i] for i in picked]
        frame, st = q["frame"], {"box": q["container"], "items": items}

        async def state():
            """Текущий порядок. Многие сайты после каждой перестановки рисуют список заново, и прежние
            метки пропадают — тогда находим этот же вопрос на странице ещё раз."""
            for _ in range(3):
                cur = await frame.evaluate(_READ_ORDER_JS, st["box"]) or []
                by_id = {it["id"]: it for it in st["items"]}
                if len(cur) == len(by_id) and set(cur) == set(by_id):
                    return [by_id[c] for c in cur]
                snap = await self.analyze()
                fresh = next((x for x in snap["questions"] if x["key"] == q["key"]), None)
                if fresh:
                    st["box"], st["items"] = fresh["container"], fresh["items"]
                else:
                    await asyncio.sleep(0.2)
            return None

        for _ in range(len(items) ** 2):
            cur = await state()
            if cur is None:
                return "список элементов пропал со страницы."
            now = [it["text"] for it in cur]
            if now == want:
                return None
            pos = next(i for i, (a, b) in enumerate(zip(now, want)) if a != b)
            src_pos = now.index(want[pos], pos)
            src, dst = cur[src_pos], cur[pos]

            async def moved(now=now):
                after = await state()
                return after is not None and [it["text"] for it in after] != now

            if src["up"]:  # стрелки ↑/↓ надёжнее перетаскивания; по одному нажатию — список мог перерисоваться
                await self._click(frame, src["up"])
                done = False
                for _ in range(6):
                    done = await moved()
                    if done:
                        break
                    await asyncio.sleep(0.1)
                if done:
                    continue
            if not await self._drag(frame, src["id"], dst["id"], src_pos > pos, moved):
                return "не получилось переставить элементы (сайт не принимает перетаскивание)."
        cur = await state()
        return None if cur and [it["text"] for it in cur] == want else "порядок выставился не полностью."

    async def _do_pairs(self, q, values):
        """«Соедините пары»: клик по элементу слева, потом по его паре справа."""
        left, right, plan = q["left"], q["right"], {}
        for v in values:
            if not _PAIR_RE.search(v):
                return "передай пары в виде 'левое → правое'."
            a, b = (x.strip() for x in _PAIR_RE.split(v, maxsplit=1))
            i, err = _pick(a, left, "элемент")
            if err:   # модель могла написать наоборот: «Лапласа → ∇²φ = 0»
                i2, err2 = _pick(b, left, "элемент")
                if err2:
                    return err
                i, b = i2, a
            j, err = _pick(b, right, "элемент")
            if err:
                return err
            plan[i] = j
        missing = [left[i] for i in range(len(left)) if i not in plan]
        if missing and len(left) <= len(right):
            return "нет пары для: " + " | ".join(f"«{m}»" for m in missing) + " — передай пары для ВСЕХ элементов слева."
        if len(set(plan.values())) < len(plan) and len(left) <= len(right):
            return "один элемент справа указан дважды — у каждого элемента слева своя пара."
        frame = q["frame"]

        async def js(mode, side="", i=0, new=""):
            return await frame.evaluate(_PAIRS_JS, [q["box"], q["tag"], left, right, mode, side, i, new])

        if (left, right) not in self.pairs_seen:
            self.pairs_seen.append((left, right))
        await js("mark")   # после первого клика тексты «обрастут» номерами — запоминаем исходные
        for n, (i, j) in enumerate(sorted(plan.items())):
            before = await js("state")
            for side, k in (("l", i), ("r", j)):
                el = await js("find", side, k, f"pair{self.gen}_{n}{side}")
                if not el:
                    if n:   # на части сайтов верно соединённые пары исчезают — но этот элемент ещё не трогали
                        return f"элемент «{(left if side == 'l' else right)[k]}» пропал со страницы."
                    return f"элемент «{(left if side == 'l' else right)[k]}» не найден на странице."
                err = await self._click(frame, el)
                if err:
                    return err
                await asyncio.sleep(0.12)
            if await js("state") == before:
                return f"страница не отреагировала на пару «{left[i]} → {right[j]}»."
        await js("done")
        return None

    async def _do_match_drag(self, q, values):
        items, zones = q["items"], q["zones"]

        def find_in(text, group, what):   # по тексту или по букве («E»)
            for n, x in enumerate(group):
                if x.get("code") and _norm(text).strip(" .)") == _norm(x["code"]):
                    return n, None
            return _pick(text, [x["text"] for x in group], what)

        for v in values:
            if not _PAIR_RE.search(v):
                return "передай пары в виде 'элемент → место'."
            left, right = _PAIR_RE.split(v, maxsplit=1)
            i, err = find_in(left, items, "элемент")
            j, err2 = find_in(right, zones, "место")
            if err and err2:   # модель написала пару наоборот: «место → элемент»
                i2, e = find_in(right, items, "элемент")
                j2, e2 = find_in(left, zones, "место")
                if not e and not e2:
                    i, j, err, err2 = i2, j2, None, None
            if err or err2:
                return err or err2
            it, z = items[i], zones[j]
            card = it.get("code") or it["text"]   # что написано на самой карточке
            find = [q.get("zroot"), card, j, len(zones), f"dr{self.gen}_{i}_", _ZONE_SEL]
            now = await q["frame"].evaluate(_DRAG_FIND_JS, find)
            if now and now[2]:
                continue
            src, dst = (now[0], now[1]) if now else (it["id"], z["id"])

            async def placed(it=it, z=z, find=find, card=card):
                got = await q["frame"].evaluate(_DRAG_FIND_JS, find)
                return got[2] if got else await q["frame"].evaluate(_IN_ZONE_JS, [it["id"], z["id"], card])

            if not await self._drag(q["frame"], src, dst, False, placed):
                return f"не удалось перетащить «{it['text']}» в «{z['text']}»."
        return None


DRIVER = QuizDriver()


# «Сдать тест», «Завершить», «Отправить» — но не «Отправить ответ» одного вопроса
_HUMAN_BTN_RE = re.compile(r"^\s*(?:заверш|законч|сдать|отправить(?!\s+ответ\s*$)|узнать результат|finish|submit(?!\s+answer))", re.I)
_ANSWER_BTN_RE = re.compile(r"^\s*(?:ответить|проверить|(?:отправить|подтвердить|принять|сохранить) ответ|submit answer|check)\s*$", re.I)
_LEAVE_RE = re.compile(r"^\s*(?:заверш|законч|сдать|отправ|узнать результат|проверить|следующ|finish|submit)", re.I)


def build_tools() -> Tools:
    tools = Tools(exclude_actions=EXCLUDED_ACTIONS)

    # Клик с проверкой: модель называет индекс И текст элемента. Если они не совпадают
    # (как в В9: хотела «6,15», а индекс был у «6,05»), клика НЕ будет — модель получит
    # правильный индекс. Это важно для тестов, где ответ нельзя изменить после клика.
    click_by_index = tools._click_by_index
    del tools.registry.registry.actions["click"]

    @tools.registry.action(
        "Click element by index. Also pass its exact visible text from browser_state: "
        "the click happens only if index and text match.",
        param_model=VerifiedClickAction,
    )
    async def click(params: VerifiedClickAction, browser_session: Browser):
        node = await browser_session.get_element_by_index(params.index)
        if node is None:
            return ActionResult(error=f"Элемента [{params.index}] нет — страница изменилась, посмотри список элементов заново.")

        if not _text_matches(params.text, node):
            actual = _node_texts(node)
            actual_str = f"«{actual[0][:60]}»" if actual else "без текста"
            selector_map = await browser_session.get_selector_map()
            want = _norm(params.text)
            candidates = [
                idx for idx, n in selector_map.items()
                if idx != params.index and want in _node_texts(n)
            ]
            hint = (
                f" Элемент с текстом «{params.text}»: " + ", ".join(f"[{i}]" for i in candidates[-5:]) +
                (" (если их несколько — бери тот, что относится к текущему вопросу, обычно последний)."
                 if len(candidates) > 1 else ".")
                if candidates else
                f" Элемента с текстом «{params.text}» в списке нет — прокрути страницу или проверь текст."
            )
            logging.info("Клик отменён: [%s] это %s, а не «%s».", params.index, actual_str, params.text)
            LAST_ACTION["failed"] = True
            return ActionResult(
                error=f"Клик НЕ выполнен: [{params.index}] — это {actual_str}, а не «{params.text}».{hint}"
            )

        if DRIVER.answered and re.match(r"\s*(пройти тест|начать|приступить|start)", params.text, re.I):
            LAST_ACTION["failed"] = False
            return ActionResult(error="Тест уже идёт — «Начать»/«Пройти тест» не нажимаю. Новых вопросов нет — сделай wait.")
        if not PRESS_FINAL_BUTTON and DRIVER.ready and (DRIVER.answered or DRIVER.shown) and _HUMAN_BTN_RE.search(params.text):
            logging.info("✋ «%s» не нажимаю: финальную кнопку нажимает человек.", params.text)
            LAST_ACTION["failed"] = False
            return ActionResult(error=f"«{params.text}» НЕ нажата и не будет: её нажимает человек. Если в блоке есть вопросы "
                                      "без ответа — ответь на них через answer, если нет — вызови finish_test.")
        left = [q for q in DRIVER.shown if not DRIVER.is_answered(q) and q["key"] not in DRIVER.click_hint] if DRIVER.ready else []
        if left and (_is_nav_text(params.text) or _LEAVE_RE.search(params.text)):
            k = "leave:" + left[0]["key"]
            DRIVER.leave_tries[k] = DRIVER.leave_tries.get(k, 0) + 1
            if DRIVER.leave_tries[k] <= 2:   # если вопрос распознан ошибочно, с третьего раза пропускаем
                logging.info("✋ «%s» не нажимаю: на странице ещё есть вопросы без ответа.", params.text)
                LAST_ACTION["failed"] = False
                return ActionResult(error=f"«{params.text}» НЕ нажата: на странице ещё есть вопросы без ответа. Сначала answer "
                                          f"на В1 «{_short(left[0]['text'])}», остальные появятся после него. Кнопку нажмёт скрипт.")
        result = await click_by_index(params, browser_session)
        LAST_ACTION["failed"] = bool(result.error)
        if not result.error and not _is_nav_text(params.text):
            SEARCH_STATE["since_answer"] = 0  # ответ дан — по следующему вопросу снова можно искать
        return result

    @tools.registry.action(
        "Answer test question N from the block 'ВОПРОСЫ НА СТРАНИЦЕ'. The script clicks / types / selects / "
        "drags itself and presses 'Далее' when needed.",
        param_model=AnswerAction,
    )
    async def answer(params: AnswerAction, browser_session: Browser):
        if not DRIVER.ready:
            return ActionResult(error="Скрипт не подключён к странице — отвечай через click по индексам.")
        return await DRIVER.answer(params.question, params.values)

    @tools.registry.action(
        "Drag element from_index onto to_index (for unusual drag tasks not listed in 'ВОПРОСЫ НА СТРАНИЦЕ'). "
        "Pass the exact texts of both elements.",
        param_model=DragAction,
    )
    async def drag_and_drop(params: DragAction, browser_session: Browser):
        src = await browser_session.get_element_by_index(params.from_index)
        dst = await browser_session.get_element_by_index(params.to_index)
        if src is None or dst is None:
            return ActionResult(error="Элемента с таким индексом нет — страница изменилась.")
        if not _text_matches(params.from_text, src):
            return ActionResult(error=f"Не перетаскиваю: [{params.from_index}] — это не «{params.from_text}».")
        if params.to_text.strip() and not _text_matches(params.to_text, dst):
            return ActionResult(error=f"Не перетаскиваю: [{params.to_index}] — это не «{params.to_text}».")
        cdp = await browser_session.cdp_client_for_node(src)
        sid = cdp.session_id
        send = cdp.cdp_client.send
        try:
            await send.DOM.scrollIntoViewIfNeeded(params={"backendNodeId": src.backend_node_id}, session_id=sid)
        except Exception:
            pass
        a = await browser_session.get_element_coordinates(src.backend_node_id, cdp)
        b = await browser_session.get_element_coordinates(dst.backend_node_id, cdp)
        if not a or not b:
            return ActionResult(error="Не удалось определить положение элементов на экране.")
        sx, sy = a.x + a.width / 2, a.y + a.height / 2
        dx, dy = b.x + b.width / 2, b.y + b.height / 2

        async def mouse(kind, x, y, **kw):
            await send.Input.dispatchMouseEvent(params={"type": kind, "x": x, "y": y, **kw}, session_id=sid)

        await mouse("mouseMoved", sx, sy)
        await mouse("mousePressed", sx, sy, button="left", buttons=1, clickCount=1)
        for i in range(1, 16):  # плавно, 15 шагов — так перетаскивание понимают SortableJS и подобные
            await mouse("mouseMoved", sx + (dx - sx) * i / 15, sy + (dy - sy) * i / 15, button="left", buttons=1)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        await mouse("mouseReleased", dx, dy, button="left", buttons=0, clickCount=1)
        await asyncio.sleep(0.4)
        return ActionResult(extracted_content=f"Перетащил «{params.from_text}» на [{params.to_index}]. Проверь результат.")

    if SEARCH_ENABLED:
        @tools.registry.action(
            "Search the internet. Use ONLY when you do not know the answer for sure "
            "(a fact or rule you don't remember). Never for arithmetic. Query: question essence + options.",
            param_model=WebSearchAction,
            terminates_sequence=True,  # сначала прочитать выдачу, потом кликать
        )
        async def web_search(params: WebSearchAction, browser_session: Browser):
            if SEARCH_STATE["total"] >= MAX_SEARCHES_PER_TEST:
                return ActionResult(error="Лимит поиска на этот тест исчерпан — отвечай сам.")
            if SEARCH_STATE["since_answer"] >= 1:
                return ActionResult(error="По этому вопросу ты уже искал — теперь выбери ответ.")
            SEARCH_STATE["total"] += 1
            SEARCH_STATE["since_answer"] += 1
            logging.info("🔎 Поиск (%d/%d): %s", SEARCH_STATE["total"], MAX_SEARCHES_PER_TEST, params.query)
            try:
                engine, text = await search_in_background_tab(
                    browser_session.cdp_url, params.query,
                    DRIVER.answer_check(params.query) if DRIVER.ready else None,
                    DRIVER.deep_extract(params.query) if DRIVER.ready else None)
            except Exception as e:
                return ActionResult(error=f"Поиск не удался ({e}). Отвечай сам.")
            if not text:
                return ActionResult(error="Поиск ничего не дал. Отвечай сам.")
            hint = DRIVER.note_search(text) if DRIVER.ready else ""
            if hint:
                logging.info("%s", hint)
            return ActionResult(
                extracted_content=f"Результаты поиска ({engine}) по «{params.query}»:\n{text}" + (f"\n{hint}" if hint else "")
                + "\nСверь ответ с найденным: если найденное противоречит тому, что ты думал, — выбирай ПО НАЙДЕННОМУ. "
                  "В memory напиши, что именно нашёл."
                + (" Но если у вопроса есть отрывок из конспекта с прямым ответом — конспект главнее интернета."
                   if REF.chunks and not (DRIVER.ready and DRIVER.literary) else ""),
                long_term_memory=f"Искал в интернете: {params.query}",
                include_extracted_content_only_once=True,  # не таскать выдачу в следующие шаги
            )

    # Agent для некоторых моделей пересоздаёт click (клик по координатам) — не даём затереть наш
    tools._register_click_action = lambda: None

    # Встроенный done требует text + success с длинным описанием — маленькие модели
    # на нём «спотыкаются» и возвращают пустое действие. Действие без параметров надёжнее.
    @tools.action("Завершить работу: вызывай, когда отвечено на все вопросы и видна финальная кнопка.")
    async def finish_test() -> ActionResult:
        why = await DRIVER.finish_check()
        if why:
            logging.info("finish_test отклонён: %s.", why)
            return ActionResult(error=f"Тест НЕ закончен: {why}.")
        return ActionResult(is_done=True, success=True, extracted_content="Тест завершён")

    return tools


_FINISH_MARKERS = (
    "finish_test", "done", "узнать результат", "завершить тест", "заверш",
    "final button", "финальн",
)


class TestOllama(ChatOllama):
    """ChatOllama с подстраховкой на финальном шаге.

    Бывает, что модель пишет в memory «тест пройден, вызываю done», но возвращает
    пустой список действий. browser-use на этом зацикливается до лимита ошибок
    (и не сохраняет такой шаг в историю). Здесь пустое действие заменяется на finish_test.
    """

    def get_client(self):
        """Тот же клиент Ollama, но размышления модели (поле thinking) выводятся в лог."""
        client = super().get_client()
        if not (THINK and LOG_THINKING_CHARS):  # "auto" тоже истинно
            return client
        chat = client.chat

        async def chat_streamed(*args, **kwargs):
            """Размышления — потоком: если модель пошла по кругу («Let me check X again…» десятки раз),
            обрываем сразу, а не ждём, пока она сожжёт весь лимит (~50 сек)."""
            kwargs["stream"] = True
            think_buf, content_buf, last, checked = [], [], None, 0
            stream = await chat(*args, **kwargs)
            async for part in stream:
                last = part
                msg = part.message
                if getattr(msg, "thinking", None):
                    think_buf.append(msg.thinking)
                if msg.content:
                    content_buf.append(msg.content)
                if not content_buf:
                    text = "".join(think_buf)
                    if len(text) - checked > 300:
                        checked = len(text)
                        if _thinking_loops(text):
                            await stream.aclose()   # закрыть соединение, иначе Ollama продолжит писать в пустоту
                            raise RuntimeError("размышления зациклились")
            if last is None:
                raise RuntimeError("пустой ответ модели")
            last.message.thinking = "".join(think_buf)
            last.message.content = "".join(content_buf)
            return last

        async def chat_logged(*args, **kwargs):
            resp = await (chat_streamed(*args, **kwargs) if kwargs.get("think") else chat(*args, **kwargs))
            thinking = " ".join((getattr(resp.message, "thinking", None) or "").split())
            if thinking:
                cut = thinking if len(thinking) <= LOG_THINKING_CHARS else "…" + thinking[-LOG_THINKING_CHARS:]
                logging.info("💭 Размышления: %s", cut)
            return resp

        client.chat = chat_logged
        return client

    async def ainvoke(self, messages, output_format=None, **kwargs):
        if output_format is not None and DRIVER.ready:
            # В конец запроса — блок с вопросами, которые нашёл скрипт
            try:
                block = await DRIVER.observe()
            except Exception as e:
                logging.warning("Не удалось разобрать вопросы на странице: %s", e)
                block = None
            if block:
                logging.info("%s", block)
                content = block
                if DRIVER.images:
                    content = [ContentPartTextParam(text=block)] + [
                        ContentPartImageParam(image_url=ImageURL(url="data:image/jpeg;base64," + b64, media_type="image/jpeg"))
                        for b64 in DRIVER.images]
                messages = list(messages) + [UserMessage(content=content)]
        if output_format is not None:
            self._set_thinking(messages)
        try:
            res = await super().ainvoke(messages, output_format, **kwargs)
        except Exception as e:
            if (output_format is not None and DRIVER.ready and DRIVER.images and not self.ollama_options.get("think")
                    and not _truncated_json(e)):   # ответ оборвался на лимите — снимок ни при чём, он нужен и дальше
                # модель не принимает картинки — тот же шаг без снимка
                logging.info("🖼️  Модель не приняла снимок (%s) — повторяю шаг без него.", str(e).splitlines()[0][:80])
                DRIVER.images = []
                messages = list(messages[:-1]) + [UserMessage(content=block)]
                res = await super().ainvoke(messages, output_format, **kwargs)
                return await self._post(res, output_format)
            # размышления съели весь лимит → пустой JSON; повторяем шаг без них
            if output_format is not None and not self.ollama_options.get("think") and _truncated_json(e):
                logging.info("✂️  Ответ модели оборвался на лимите (раздутый memory) — повторяю шаг с коротким ответом.")
                messages = list(messages) + [UserMessage(content=(
                    "Твой прошлый ответ оборвался: memory был слишком длинным и ты повторял одно и то же. "
                    "Ответь заново: memory — не длиннее 2 строк, без перебора по кругу; сразу нужное действие."))]
                self.ollama_options["num_predict"] = max(self.ollama_options.get("num_predict") or 0, NUM_PREDICT * 2)
                res = await super().ainvoke(messages, output_format, **kwargs)
                return await self._post(res, output_format)
            if output_format is None or not self.ollama_options.get("think"):
                raise
            if re.search(r"does not support think|thinking is not supported", str(e), re.I):
                # другая модель без режима размышлений (qwen3-vl:8b, mistral-small) — больше не включаем
                self.no_think = True
                logging.info("💭 Модель %s не умеет размышлять — дальше без размышлений.", MODEL)
            why = "зациклилась в размышлениях" if "зациклил" in str(e) else "не уложилась в лимит с размышлениями"
            logging.info("💭 Модель %s (%s) — повторяю шаг без них.", why, str(e).splitlines()[0][:80])
            self.ollama_options["think"] = False
            self.ollama_options["num_predict"] = NUM_PREDICT_THINK
            res = await super().ainvoke(messages, output_format, **kwargs)
        return await self._post(res, output_format)

    async def _post(self, res, output_format):
        """Подстраховки после ответа модели: пустое действие, поиск вместо догадки, исправление текста."""
        out = res.completion
        actions = getattr(out, "action", None)
        if output_format is None or actions is None:
            return res
        mem = getattr(out, "memory", None)
        if isinstance(mem, str) and _NEXT_STEP_RE.search(mem):
            try:
                out.memory = _NEXT_STEP_RE.sub("", mem).strip()
            except Exception:
                pass
        if not actions or all(a.model_dump(exclude_none=True) == {} for a in actions):
            memory = (getattr(out, "memory", "") or "").lower()
            data = out.model_dump(exclude_none=True)
            if DRIVER.ready:
                # finish_test сам проверит, не осталось ли вопросов, и откажет, если остались
                data["action"] = [{"finish_test": {}}] if DRIVER.all_done else [{"wait": {"seconds": 2}}]
            elif any(m in memory for m in _FINISH_MARKERS):
                data["action"] = [{"finish_test": {}}]
            else:
                return res
            logging.info("Модель не вернула действие — подставляю %s.", next(iter(data["action"][0])))
            res.completion = output_format.model_validate(data)
            return res

        out = self._typed_to_answer(out, output_format)
        res.completion = out
        replaced = self._search_instead_of_guess(out, output_format)
        if replaced is not None:
            res.completion = replaced
            return res
        self._fix_answer_text(out)
        return res

    def _typed_to_answer(self, out, output_format):
        """Модель печатает ответ прямо в поле (input) вместо answer: сайт его засчитает, но мимо проверки
        поиском и мимо отчёта. Если на экране один вопрос с одним полем — превращаем input в answer."""
        if not DRIVER.ready or len(DRIVER.shown) != 1:
            return out
        q = DRIVER.shown[0]
        if q["type"] != "text" or len(q.get("fields") or []) != 1 or q["key"] in DRIVER.click_hint:
            return out   # click_hint: answer уже не сработал — печатать напрямую разрешено
        typed = [getattr(getattr(a, "root", a), "input", None) for a in out.action]
        texts = [p.text.strip() for p in typed if p is not None and (p.text or "").strip()]
        # «напечатать ответ + нажать Далее/Завершить» — тоже сюда: кнопку после ответа нажмёт сам скрипт
        extra = [a for a, p in zip(out.action, typed) if p is None and getattr(getattr(a, "root", a), "click", None) is None]
        if extra or len(texts) != 1:
            return out
        logging.info("Модель печатает ответ прямо в поле — ставлю его через answer: %s", texts[0])
        data = out.model_dump(exclude_none=True)
        data["action"] = [{"answer": {"question": 1, "values": texts}}]
        return output_format.model_validate(data)

    def _set_thinking(self, messages) -> None:
        """Умное включение размышлений на этот шаг (THINK = "auto")."""
        think, why = _think_decision(messages)
        if think and getattr(self, "no_think", False):
            think, why = False, "модель не умеет размышлять"
        board = (think and DRIVER.ready and DRIVER.images and "gemma" not in MODEL.lower()
                 and all(_is_board_task(q) for q in DRIVER.shown))   # проверено на qwen: мат и ходы считает верно
        if think and DRIVER.ready and DRIVER.images and not board:
            # со снимком Gemma в размышлениях зацикливается («ТПО or ТПО or …») и тратит минуту впустую
            think, why = False, "к шагу приложен снимок — размышления со снимком зацикливаются"
        self.ollama_options["think"] = think
        # со снимком модель сначала описывает картинку — 1024 токенов не хватает, JSON обрывается
        self.ollama_options["num_predict"] = NUM_PREDICT_THINK if think else (
            NUM_PREDICT * 3 if DRIVER.ready and DRIVER.images else NUM_PREDICT)
        self.timeout = LLM_TIMEOUT_THINK if think else LLM_TIMEOUT  # таймаут запроса к Ollama на этот шаг
        if THINK == "auto":
            logging.info("💭 Размышления на этом шаге: %s (%s)", "ВКЛ" if think else "выкл", why)

    def _search_instead_of_guess(self, out, output_format):
        """Модель собирается кликнуть наугад («as a guess», «for now», «наугад») или зациклилась
        в рассуждениях — вместо клика запускаем поиск по вопросу. Только если лимиты позволяют."""
        if not SEARCH_ENABLED:
            return None
        if SEARCH_STATE["total"] >= MAX_SEARCHES_PER_TEST:
            return None
        clicks = [getattr(getattr(a, "root", a), "click", None) for a in out.action]
        answers = [p for a in out.action if (p := getattr(getattr(a, "root", a), "answer", None)) is not None]
        if len(answers) > 1 and len(answers) == len(out.action):
            # ответы — сверху вниз по номерам вопросов: так страница не скачет туда-обратно
            out.action.sort(key=lambda a: getattr(getattr(a, "root", a), "answer").question)
            answers.sort(key=lambda p: p.question)
        if answers and VERIFY_BY_SEARCH:
            # каждый вопрос на знание — один проверочный поиск; при нескольких вопросах на экране
            # ответы до первого непроверенного ставим сразу, а по нему ищем (раньше проверялся только первый)
            acts = list(out.action)
            for i, a in enumerate(acts):
                p = getattr(getattr(a, "root", a), "answer", None)
                if p is None:
                    continue
                key = DRIVER.key_of(p.question)
                if key is None or key in DRIVER.verified:
                    continue
                if i == 0 and SEARCH_STATE["since_answer"] >= 1:
                    DRIVER.verified.add(key)   # только что искали — это ответ по найденному
                    continue
                query = DRIVER.verify_query(DRIVER._map_number(p.question) or p.question)
                if not query:
                    continue
                DRIVER.verified.add(key)
                logging.info("Вопрос из тех, где модель часто ошибается — сначала проверяю поиском: %s", query)
                DRIVER.remember_prior(p.question, list(p.values or []))
                data = out.model_dump(exclude_none=True)
                data["action"] = data["action"][:i] + [{"web_search": {"query": query}}]
                return output_format.model_validate(data)
        if SEARCH_STATE["since_answer"] >= 1:
            return None
        if not answers and not any(c is not None and not _is_nav_text(c.text or "") for c in clicks):
            return None
        memory = getattr(out, "memory", "") or ""
        if not _is_hesitant(memory):
            return None
        if answers and DRIVER.is_opinion(answers[0].question):
            return None  # «кто ты из Винкс»: правильного ответа нет — искать бесполезно
        query = (DRIVER.query_for(answers[0].question) if answers else None) or _question_query(memory)
        if not query:
            return None
        logging.info("Модель не уверена в ответе — вместо клика наугад ищу: %s", query)
        data = out.model_dump(exclude_none=True)
        data["action"] = [{"web_search": {"query": query}}]
        return output_format.model_validate(data)

    def _fix_answer_text(self, out) -> None:
        """«Решил одно — кликнул другое»: в memory модель пишет «правильно 'Аполлона'»,
        а в click передаёт text='Аполона' (соседний вариант). Тогда подменяем text на
        объявленный ответ: проверка клика не найдёт совпадения, клик НЕ выполнится,
        и модель получит индекс нужного варианта."""
        memory = getattr(out, "memory", "") or ""
        self._fix_answer_values(out, memory)
        declared = _declared_answer(memory)
        if not declared:
            return
        for a in out.action:
            # действие — RootModel: параметры лежат в a.root.click (в других версиях — в a.click)
            params = getattr(getattr(a, "root", a), "click", None)
            if params is None or not getattr(params, "text", None):
                continue
            if _is_nav_text(params.text) or _same_answer(params.text, declared):
                continue
            key = (params.index, _norm(declared))
            if key == getattr(self, "_last_answer_fix", None):
                continue  # уже поправляли этот клик — модель настаивает, не зацикливаемся
            self._last_answer_fix = key
            logging.info("В memory ответ «%s», а в click — «%s». Клик пойдёт с текстом из memory.",
                         declared, params.text)
            params.text = declared
            return  # правим только клик по варианту, дальше в шаге — кнопки

    def _fix_answer_values(self, out, memory: str) -> None:
        """То же для answer: в memory «В2: ... ОТВЕТ: 'Аполлона'», а в values — 'Аполона'.
        Для вопросов с одним ответом и ввода берём ответ из memory (там модель рассуждала)."""
        answers = [p for a in out.action if (p := getattr(getattr(a, "root", a), "answer", None)) is not None]
        if not answers:
            return
        declared = _declared_by_question(memory)
        only = _declared_answer(memory) if len(answers) == 1 else None
        for p in answers:
            d = declared.get(p.question) or only
            if not d or len(p.values) != 1 or not (1 <= p.question <= len(DRIVER.shown)):
                continue
            if DRIVER.shown[p.question - 1]["type"] not in ("single", "text", "select"):
                continue
            if _clean(p.values[0]) == _clean(d):
                continue
            if _clean(p.values[0]).startswith(_clean(d)):
                continue   # в memory ответ обрезан (кавычка, многоточие) — полный вариант в answer вернее
            q = DRIVER.shown[p.question - 1]
            old = {_clean(str(v)) for k, vals in DRIVER.answered.items() if k != q["key"] for v in vals}
            if _clean(d) in old and _clean(p.values[0]) not in old:
                logging.info("В memory осталась запись прошлого вопроса («%s») — беру ответ из answer: «%s».", d, p.values[0])
                continue
            if q["type"] == "single" and q.get("options"):
                texts = [o["text"] for o in q["options"]]
                if any(_clean(p.values[0]) == _clean(t) for t in texts):
                    continue   # в answer точный вариант — это окончательный выбор (в memory бывают черновые колебания)
                if not _closest_options([d], texts, 0.75):
                    continue   # в memory ответ не из этого вопроса (остался с прошлого) — верим answer
            logging.info("В memory ответ на В%d «%s», а в answer — «%s». Беру ответ из memory.",
                         p.question, d, p.values[0])
            p.values = [d]


# «ОТВЕТ: '...'» из правил, а также то, как модель пишет сама: «The correct answer is '...'»
# апостроф внутри слова (wasn't, O'Brien, д'Артаньян) — не закрывающая кавычка
_QUOTED = r"\s*['«\"“]((?:[^'»\"”\n]|(?<=\w)'(?=\w)){1,200})['»\"”]"
_ANSWER_TAG_RE = re.compile(r"(?<!\w)ответ\s*:" + _QUOTED, re.IGNORECASE)   # не «Подтвердить ответ' ...»
_ANSWER_PHRASE_RE = re.compile(
    r"(?:correct\s+(?:answer|option|choice|variant|spelling)\s+is"
    r"|правильн\w*\s+(?:ответ|вариант)\w*\s*(?:[-—:]|это))" + _QUOTED,
    re.IGNORECASE,
)
_NAV_WORDS = ("далее", "подтверд", "начать", "отправ", "следующ", "продолж", "ответить", "заверш", "результат")


# Признаки, что модель выбирает наугад (из реальных логов: «as a guess», «for now», «placeholder»)
_HESITATION_RE = re.compile(
    r"\bguess|placeholder|for now|not sure|unsure|not certain|no idea|at random|randomly"
    r"|likely candidate|наугад|не уверен|не знаю|предположу|наобум|случайн",
    re.I,
)
_HESITANT_MEMORY_LEN = 1500   # такие длинные рассуждения в memory = модель зациклилась и не знает ответ


def _is_hesitant(memory: str) -> bool:
    return bool(_HESITATION_RE.search(memory)) or len(memory) > _HESITANT_MEMORY_LEN


def _question_query(memory: str) -> str | None:
    """Достаёт из memory текст вопроса и варианты: «Question 8 ...: 'Отыщите...'. The options are 'a', 'b'»."""
    q = re.search(r"(?<!\w)(?:question|вопрос|В)\s*\d+[^'«\"“]{0,40}['«\"“]([^'»\"”\n]{8,300})['»\"”]", memory, re.I)
    if not q:
        return None
    query = q.group(1).strip()
    opts = re.search(r"(?:options are|варианты:?)\s*(.{0,300}?)(?:\.\s|$)", memory, re.I)
    if opts:
        options = re.findall(r"['«\"“]([^'»\"”\n]{1,60})['»\"”]", opts.group(1))[:5]
        if options:
            query += " " + " ".join(options)
    return query[:250]


_QNUM_RE = re.compile(r"(?<!\w)[ВB]\s*(\d{1,3})\s*[:.)]")


def _declared_by_question(memory: str) -> dict[int, str]:
    """{номер вопроса: ответ} из memory вида «В1: ... ОТВЕТ: 'x'. В2: ... ОТВЕТ: 'y'»."""
    marks = list(_QNUM_RE.finditer(memory))
    res = {}
    for i, m in enumerate(marks):
        seg = memory[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(memory)]
        found = _ANSWER_TAG_RE.findall(seg)
        if found:
            res[int(m.group(1))] = found[-1].strip()
    return res


def _declared_answer(memory: str) -> str | None:
    found = _ANSWER_TAG_RE.findall(memory) or _ANSWER_PHRASE_RE.findall(memory)
    return found[-1].strip() if found else None


def _is_nav_text(text: str) -> bool:
    t = _norm(text)
    return any(t.startswith(w) for w in _NAV_WORDS)


def _same_answer(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    for x, y in ((a, b), (b, a)):
        if re.search(rf"(?<!{_EDGE}){re.escape(x)}(?!{_EDGE})", y):
            return True
    return False


async def create_agent(ws_url: str, task: str, test_target_id: str):
    profile = BrowserProfile(
        keep_alive=True,                          # не трогать пользовательский Chrome при завершении
        minimum_wait_page_load_time=0.25,
        wait_for_network_idle_page_load_time=0.5,  # даём SPA дорисовать следующий вопрос
        wait_between_actions=0.3,
    )
    browser = Browser(cdp_url=ws_url, browser_profile=profile)
    SEARCH_STATE.update(total=0, since_answer=0)  # лимиты поиска — на каждый запуск заново

    # browser-use при подключении берёт ПЕРВУЮ вкладку, а не активную — переключаем явно.
    # Повторный start() внутри agent.run() переподключение пропускает.
    await browser.start()
    await browser.event_bus.dispatch(SwitchTabEvent(target_id=test_target_id))

    # Отдельное подключение Playwright к той же вкладке: распознавание вопросов и ответы
    lit_keep, topic_keep, op_keep = DRIVER.literary, DRIVER.topic, DRIVER.opinion_test
    notes_keep = getattr(DRIVER, "notes_whole", False)
    DRIVER.__init__()
    DRIVER.literary = lit_keep   # название произведения определено до запуска — нужно для поисковых запросов
    DRIVER.topic = topic_keep
    DRIVER.opinion_test = op_keep
    DRIVER.notes_whole = notes_keep
    try:
        await DRIVER.attach(ws_url, test_target_id)
    except Exception as e:
        logging.warning("Распознавание вопросов недоступно (%s) — агент будет отвечать кликами.", e)
        await DRIVER.close()

    llm = TestOllama(
        model=MODEL,
        ollama_options={
            "num_ctx": NUM_CTX,
            "num_predict": NUM_PREDICT,
            "temperature": 0.0,
            "keep_alive": "2m",   # если окно закрыли крестиком, Ollama сама освободит память через 2 минуты
            # browser-use передаёт think в chat(), а не в options; при "auto" меняется на каждом шаге
            "think": THINK if THINK != "auto" else False,
        },
    )

    agent = Agent(
        task=task,
        llm=llm,
        browser=browser,
        use_vision="auto" if VISION_ON_DEMAND else False,  # скриншот только по запросу модели
        use_judge=False,
        directly_open_url=False,   # ссылка внутри конспекта — не повод открывать её вместо теста
        flash_mode=True,
        # Несколько answer за шаг — для тестов, где все вопросы на одной странице.
        # Безопасно: при ошибке или смене страницы остальные действия шага не выполняются.
        max_actions_per_step=MAX_SHOWN_QUESTIONS,
        max_history_items=6,
        max_failures=12,   # по умолчанию 5 неудач подряд — и агент бросает тест
        llm_timeout=LLM_TIMEOUT_THINK + 30,  # общий потолок шага; на шагах без размышлений срабатывает LLM_TIMEOUT
        tools=build_tools(),
    )
    return agent, browser


def unload_model() -> None:
    """Просит Ollama сразу убрать модель из памяти (иначе она висит там ещё несколько минут после теста)."""
    try:
        import ollama
        ollama.Client(timeout=15).generate(model=MODEL, keep_alive=0)
        print("Модель выгружена, память освобождена.")
    except Exception as e:
        print(f"Не удалось выгрузить модель ({e}). Вручную: ollama stop {MODEL}")


async def close_browser(browser) -> None:
    try:
        await DRIVER.close()
    except Exception:
        pass
    for name in ("stop", "close"):
        fn = getattr(browser, name, None)
        if fn:
            try:
                await fn()
            except Exception as e:
                logging.warning("Не удалось корректно отключиться от браузера: %s", e)
            return


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class _PlainFormatter(logging.Formatter):
    def format(self, record):
        return _ANSI_RE.sub("", super().format(record))


class _Tee:
    """Всё, что печатается в консоль (print, input), — ещё и в файл лога."""
    def __init__(self, stream, fh):
        self.stream, self.fh = stream, fh

    def write(self, s):
        self.stream.write(s)
        try:
            self.fh.write(_ANSI_RE.sub("", s))
            self.fh.flush()
        except Exception:
            pass
        return len(s)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


_LOG_HANDLER: logging.Handler | None = None


def attach_full_log() -> None:
    """Подключает файл лога ко всем логгерам (в т.ч. browser-use, созданным позже)."""
    if _LOG_HANDLER is None:
        return
    targets = [logging.getLogger()] + [
        lg for lg in logging.root.manager.loggerDict.values()
        if isinstance(lg, logging.Logger) and not lg.propagate
    ]
    for lg in targets:
        if _LOG_HANDLER not in lg.handlers:
            lg.addHandler(_LOG_HANDLER)


_HIST_COLS = ["Дата", "Время", "Тест", "Ссылка", "Результат", "Ответов", "Длительность, с", "Лог"]


def _history_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), HISTORY_FILE)


def _url_key(url: str) -> str:
    """Ссылка без хвоста (#, utm-метки) — чтобы один тест узнавался при повторном запуске."""
    url = (url or "").split("#")[0]
    url = re.sub(r"[?&](utm_[^=&]+|yclid|gclid|fbclid)=[^&]*", "", url)
    return url.rstrip("/?&").lower()


def history_runs(url: str) -> list[dict]:
    """Прошлые прогоны этого теста из журнала."""
    import csv
    path = _history_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return [r for r in csv.DictReader(f, delimiter=";") if _url_key(r.get("Ссылка", "")) == _url_key(url)]
    except Exception:
        return []


def history_add(row: dict) -> None:
    import csv
    path = _history_path()
    new = not os.path.exists(path)
    try:
        with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_HIST_COLS, delimiter=";")
            if new:
                w.writeheader()
            w.writerow({k: row.get(k, "") for k in _HIST_COLS})
    except Exception as e:
        print(f"Не удалось записать журнал прогонов ({e}).")


_SCORE_RE = re.compile(
    r"\d{1,3}(?:[.,]\d{1,2})?\s*%|\d+\s*балл\w*(?:\s*из\s*\d+)?|(?:правильных|верных)\s+ответов\s*:?\s*\d+(?:\s*из\s*\d+)?"
    r"|(?:правильно|верно)\s*:?\s*\d+\s*(?:из|/)\s*\d+|\d+\s*из\s*\d+\s*(?:правильн|верн|балл)\w*|оценка\s*:?\s*[1-5]\b", re.I)


async def read_score(driver) -> str:
    """Результат со страницы теста («64.29%», «19 баллов», «Правильных ответов: 9 из 14»), если он виден."""
    if not driver.ready:
        return ""
    for _ in range(6):  # после «Отправить» сайт может считать результат несколько секунд
        s = await _read_score_once(driver)
        if s:
            return s
        await asyncio.sleep(2)
    if driver.score_seen:
        return driver.score_seen   # страница после finish_test перезагрузилась — берём замеченный раньше
    try:   # в полный лог — начало страницы, чтобы было видно, как сайт пишет результат
        t = await asyncio.wait_for(driver.page.evaluate(
            "(l) => (" + _DEEP_TEXT_JS + ")(l) + ' ||| ' + (" + _DEEP_ALLTEXT_JS + ")(l)", 600), 3)
        logging.info("Результат не распознан. Начало страницы: %s", " ".join(t.split()))
    except Exception:
        pass
    return ""


async def _read_score_once(driver) -> str:
    for frame in ([driver._test_frame] if driver._test_frame else []) + driver._frames():
        try:
            if frame.is_detached():
                continue
            t = await asyncio.wait_for(frame.evaluate(_DEEP_TEXT_JS, 20000), 3)
            if not _SCORE_RE.search(t) or not _RESULT_PAGE_RE.search(t):
                t += "\n" + await asyncio.wait_for(frame.evaluate(_DEEP_ALLTEXT_JS, 40000), 3)
        except Exception:
            continue
        per_q = re.findall(r"балл\w*\s*:?\s*(\d+(?:[.,]\d+)?)\s*из\s*(\d+(?:[.,]\d+)?)", t, re.I)
        if not _RESULT_PAGE_RE.search(t) and len(per_q) < 2:
            continue
        found = []
        # таблица итога: «Количество баллов (правильных ответов) 26 Максимально возможное количество баллов 28 Процент 92.86»
        flat = " ".join(t.split())
        tb = re.search(r"(?:набрано|количество)\s+баллов[^\d]{0,40}?(\d+(?:[.,]\d+)?)\D{0,30}?максимальн[^\d]{0,50}?(\d+(?:[.,]\d+)?)", flat, re.I)
        if tb:
            pc = re.search(r"процент\w*[^\d]{0,30}?(\d{1,3}(?:[.,]\d{1,2})?)", flat[tb.end():tb.end() + 80], re.I)
            return f"{tb.group(1)} из {tb.group(2)} баллов" + (f" ({pc.group(1)}%)" if pc else "")
        if len(per_q) >= 2:
            # разбор по вопросам («Баллов: 1 из 1», «Баллов: 0 из 1») без общего итога — складываем сами
            got = sum(float(a.replace(",", ".")) for a, _ in per_q)
            mx = sum(float(b.replace(",", ".")) for _, b in per_q)
            if 0 < mx and not any(re.search(r"\d+\s*из\s*\d+", s) and float(re.findall(r"из\s*(\d+)", s)[0]) >= mx
                                  for s in [" ".join(x.group(0).split()) for x in _SCORE_RE.finditer(t)]):
                found.append(f"{got:g} из {mx:g} баллов (сумма по вопросам)")
        near, other = [], []
        for m in _SCORE_RE.finditer(t):
            s = " ".join(m.group(0).split())
            if re.fullmatch(r"\d+\s*балл\w*\s*из\s*1", s) or s in found or s in near or s in other:
                continue   # «1 балл из 1» одного вопроса — не итог
            # на одностраничном тесте вопросы остаются на экране: «100%» в варианте ответа — не итог
            ctx = t[max(0, m.start() - 70):m.start()]
            (near if re.search(r"результат|правильн|верн|набрал|балл|ответил|итог|score", ctx + s, re.I) else other).append(s)
        found += near or other
        if found:
            return ", ".join(found[:3])
        if _RESULT_PAGE_RE.search(t) or re.search(r"результат", t, re.I):
            # тест-личность: итог — не баллы, а текст («Ваша идеология — либерализм», «Ты — Блум», «Ваш тип: …»)
            for m in re.finditer(r"(?<!\w)(?:ваш[аеи]?|тво[йяеи]|вы|ты)\s+(?:[а-яё\-]+\s+){0,2}?[—:–-]\s*([^\n.!?|]{2,80})", t, re.I):
                if not re.search(r"имя|ответ|ошибк|email|почт|телефон|возраст|класс", m.group(0), re.I):
                    return " ".join(m.group(0).split())
            # заголовок «Результат» / «Ваш результат», а под ним — имя итога («Дафна») и описание
            lines = [x.strip() for x in t.splitlines() if x.strip()]
            for i, x in enumerate(lines[:-1]):
                if re.fullmatch(r"(?:ваш|твой)?\s*результат\s*:?", x, re.I):
                    name = lines[i + 1]
                    if 1 < len(name) <= 60 and not re.search(r"\d|показать|пройти|ответ|результат", name, re.I):
                        desc = lines[i + 2] if i + 2 < len(lines) else ""
                        desc = re.split(r"(?<=[.!?])\s", desc)[0][:120] if len(desc) > 20 else ""
                        return name + (f" — {desc}" if desc and not desc.startswith(name + " ") else
                                       f" — {desc[len(name):].lstrip(' -—–')}" if desc else "")
    return ""


def setup_full_log() -> str:
    global _LOG_HANDLER
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), LOG_DIR)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("run_%Y-%m-%d_%H-%M-%S.log"))
    fh = open(path, "a", encoding="utf-8", buffering=1)
    _LOG_HANDLER = logging.StreamHandler(fh)
    _LOG_HANDLER.setFormatter(_PlainFormatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s", "%H:%M:%S"))
    _LOG_HANDLER.setLevel(logging.DEBUG if os.environ.get("TESTOBOT_DEBUG") else logging.INFO)
    attach_full_log()
    sys.stdout = _Tee(sys.stdout, fh)
    sys.stderr = _Tee(sys.stderr, fh)
    return path


async def main():
    log_path = setup_full_log()
    print(f"Полный лог этого запуска: {log_path}")
    print(f"Модель: {MODEL}")
    try:
        ws_url, pages = get_tabs_info(PORT)
    except Exception as e:
        print(f"Ошибка подключения к Chrome (порт {PORT}): {e}")
        return
    if not pages:
        print("Открытых вкладок не найдено.")
        return

    print(f"\nНайдено вкладок: {len(pages)}")
    for idx, p in enumerate(pages, start=1):
        print(f"  {idx}. {_tab_name(p.get('title') or '', p.get('url') or '')}")

    choice = await asyncio.to_thread(ask_tabs, pages)
    if choice is None:
        return
    test_idx, extra_indices = choice
    test_page = pages[test_idx - 1]
    test_url = test_page.get("url", "")
    print(f"\nТест: {test_page.get('title', '')}\nСсылка: {test_url}")
    past = history_runs(test_url)
    if past:
        print(f"⚠️  Этот тест уже проходили {len(past)} раз(а):")
        for r in past[-5:]:
            print(f"   {r.get('Дата')} {r.get('Время')} — результат: {r.get('Результат') or 'не записан'}")

    print("\nСчитываю конспекты и активирую вкладку с тестом...")
    try:
        materials = await extract_materials(ws_url, [pages[i - 1]["id"] for i in extra_indices])
    except Exception as e:
        print(f"Не удалось прочитать материалы ({e}), продолжаю без них.")
        materials = ""
    lit = ref_query_from_title(test_page.get("title", ""), await page_description(ws_url, test_page["id"]))
    DRIVER.topic = test_topic(test_page.get("title", ""))
    DRIVER.opinion_test = bool(_OPINION_TEST_RE.search(test_page.get("title", "")))
    if DRIVER.opinion_test:
        print("Это опрос / тест-личность: правильных ответов нет, поиск в интернете не нужен.")
    if PERSONA:
        print("🎭 Режим «в образе»: на вопросы о себе отвечаю " +
              ("своей личностью (без архетипа)" if _PERSONA_STD else f"как {PERSONA}"))
    if lit:
        DRIVER.literary = lit.replace("читать полный текст", "").strip()
    if REF_AUTO and (q := lit):
        print(f"Ищу текст произведения для справки: {q} ...")
        try:
            words = re.findall(r"[А-Яа-яЁё]{4,}", q.replace("читать полный текст", ""))
            for url, text in await asyncio.wait_for(fetch_reference(ws_url, q, words), REF_CRAWL_SECONDS + 60):
                if REF.add(url, text):
                    print(f"  📖 взял текст: {url} ({len(text)} символов)")
                else:
                    print(f"  📖 {url}: тот же текст уже есть во вкладке-конспекте — не дублирую")
        except Exception as e:
            print(f"  не удалось найти текст ({e}) — продолжаю без него.")
        if not REF.sources:
            print("  текст не найден — модель будет отвечать по памяти и поиску.")
    activate_tab(test_page["id"])

    task = build_task(test_page, materials)

    print("Запускаю агента...")
    start_time = time.perf_counter()
    try:
        agent, browser = await create_agent(ws_url, task, test_page["id"])
    except Exception as e:
        print(f"Не удалось подключить агента к вкладке с тестом: {e}")
        return
    attach_full_log()  # browser-use создаёт свои логгеры при запуске агента
    history = None
    try:
        history = await agent.run(max_steps=MAX_STEPS)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nОстановлено пользователем.")
    except Exception as e:
        print(f"\nАгент завершился с ошибкой: {e}")
    finally:
        elapsed = time.perf_counter() - start_time
        history = history or getattr(agent, "history", None)
        short, full = build_report(history, DRIVER.log)
        try:
            score = await asyncio.wait_for(read_score(DRIVER), 25)
        except Exception:
            score = ""
        header = (f"Тест: {test_page.get('title', '')}\nСсылка: {test_url}\n"
                  f"Дата: {time.strftime('%d.%m.%Y %H:%M')}\nРезультат на странице: {score or 'не найден'}\n\n")
        full = header + full
        history_add({"Дата": time.strftime("%d.%m.%Y"), "Время": time.strftime("%H:%M"),
                     "Тест": test_page.get("title", ""), "Ссылка": test_url, "Результат": score,
                     "Ответов": len(DRIVER.log), "Длительность, с": f"{elapsed:.0f}", "Лог": os.path.basename(log_path)})

        print("\n" + "=" * 40)
        print(f"ГОТОВО ЗА {elapsed:.1f} СЕК. ОТВЕТЫ ПО ВОПРОСАМ:")
        print("=" * 40)
        print(short)
        print(f"\nТест: {test_url}\nРезультат на странице: {score or 'не найден'}")

        with open(REPORT_FILE, "w", encoding="utf-8") as f:
            f.write(full)
        print(f"\nОтчёт сохранён в файл {REPORT_FILE}, полный лог — {log_path}")

        await asyncio.to_thread(unload_model)
        try:
            await asyncio.to_thread(
                input, "\nПроверьте ответы во вкладке и нажмите Enter в консоли для завершения..."
            )
        finally:
            await close_browser(browser)


if __name__ == "__main__":
    asyncio.run(main())
