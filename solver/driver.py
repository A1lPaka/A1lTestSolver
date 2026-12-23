"""Работа с вкладкой теста: находит вопросы, ставит ответы, нажимает «Далее»."""
import asyncio
import base64
import logging
import re
import time

from browser_use import ActionResult
from playwright.async_api import async_playwright

from .browser import _wait_page_by_target
from .config import (
    AUTO_ADVANCE_WAIT, IMAGE_OPTIONS, IMAGE_SEARCH, IMAGE_SEARCH_PARALLEL, IMAGE_SEARCH_TIMEOUT,
    MAX_IMAGE_SEARCHES, MAX_SHOWN_QUESTIONS, MODEL, NEXT_QUESTION_WAIT, NUM_CTX, VERIFY_ALL_KNOWLEDGE,
    VISION_ON_DEMAND, _FINAL_INSTRUCTION,
)
from .notes import REF, _LIT_ANALYSIS_RE, _TROPE_RE, _passage_relevant
from .page_js import (
    _AD_FRAME_RE, _ANALYZE_JS, _ANY_VISIBLE_JS, _BADGES_JS, _CLOSE_POPUPS_JS, _CONTINUE_JS, _DEEP_TEXT_JS,
    _DRAG_FIND_JS, _HTML5_DRAG_JS, _IN_ZONE_JS, _OPTION_STATE_JS, _PAIRS_JS, _POPUP_JS, _PROGRESS_JS,
    _READ_ORDER_JS, _REVEAL_JS, _SCROLL_DOWN_JS, _ZONE_SEL,
)
from .page_phrases import NOT_CONTINUE_RE, RESULT_PAGE_RE
from .pictures import enlarge, plain_latex
from .questions import (
    OptionMatcher, Question, QuestionCleaner, QuestionRules, QuestionType, Row, SearchEvidence, StressQuestion, is_pair,
    split_pair, without_site_number,
)
from .report import _read_score_once
from .search import SEARCH_STATE, image_search
from .solvers import all_solvers
from .state import LAST_ACTION
from .text import _REF_STOP, _norm, _stems, clean, short

_ANSWER_BTN_RE = re.compile(r"^\s*(?:ответить|проверить|(?:отправить|подтвердить|принять|сохранить) ответ|submit answer|check)\s*$", re.I)

# как вид вопроса объясняем модели
_TYPE_TITLES = {
    QuestionType.SINGLE: "один ответ",
    QuestionType.MULTI: "несколько ответов — перечисли ВСЕ верные",
    QuestionType.TEXT: "ввод ответа",
    QuestionType.SELECT: "выбор из списка",
    QuestionType.GRID: "таблица — в КАЖДОЙ строке выбери один столбец: values=['строка → столбец', ...] для ВСЕХ строк",
    QuestionType.MATCH: "сопоставление — values=['строка → вариант', ...] для ВСЕХ строк",
    QuestionType.ORDER: "порядок — перечисли ВСЕ элементы в правильном порядке",
    QuestionType.PAIRS: "соедини пары — values=['левое → правое', ...] для ВСЕХ элементов слева",
    QuestionType.MATCH_DRAG: "сопоставление перетаскиванием — values=['элемент → место', ...]",
}


class QuizDriver:
    """Видит вопросы на вкладке с тестом и выполняет ответы через Playwright
    (тот же Chrome, отдельное подключение). Сам жмёт «Далее», ведёт список отвеченных."""

    def __init__(self):
        self.pw = self.browser = self.page = None
        self.rules = QuestionRules()
        self._cleaner = QuestionCleaner()
        self._solvers = all_solvers()
        self.gen = 0
        self.shown: list[Question] = []          # вопросы, показанные модели на этом шаге (В1, В2, ...)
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

    async def _label_images(self, n: int, q: Question) -> None:
        """Подписывает варианты-картинки результатами поиска по картинке (умно: только когда нужно)."""
        todo = [o for o in q.options if o.image_url and not o.hint]
        if (not IMAGE_SEARCH or not todo or self.img_fails >= 2 or self.rules.is_opinion(q)
                or self.browser is None):
            return
        need = [o.image_url for o in todo if o.image_url not in self.img_cache]
        if need and q.key not in self.img_done and self.img_searches + len(need) <= MAX_IMAGE_SEARCHES:
            self.img_done.add(q.key)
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
            label = self.img_cache.get(o.image_url)
            if label:
                o.hint = "Яндекс: " + label
                found += 1
        if found:
            logging.info("🔍 В%d: подписал %d из %d картинок.", n, found, len(todo))

    async def _reveal(self, qs: list[Question]) -> bool:
        moved = False
        for q in qs:
            parts = q.options or q.fields or q.rows or q.cards
            if not parts:
                continue
            try:
                moved |= bool(await asyncio.wait_for(q.frame.evaluate(_REVEAL_JS, parts[-1].id), 3))
            except Exception:
                pass
        if moved:
            logging.info("↕️  Долистал до последнего варианта — проверяю, нет ли ещё вариантов ниже.")
        return moved

    async def _read_picture(self, n: int, q: Question) -> None:
        """Вопрос целиком на картинке: модель сначала просто переписывает его текстом. Дальше это обычный вопрос —
        работают размышления (со снимком они зацикливаются), конспект и поиск. Не вышло — останется снимок."""
        text = ""
        shot = await self._snapshot(q, q.picture.close_up_id or q.picture.block_id, badges=False)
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
                text = plain_latex(r.message.content or "")[:900]
            except Exception as e:
                logging.info("Картинку вопроса прочитать не удалось: %s", str(e)[:100])
        self.pic_text[q.key] = text if len(text) >= 8 else ""
        if self.pic_text[q.key]:
            q.use_text_from_picture(text)
            logging.info("🔠 В%d: вопрос на картинке, прочитано: %s", n, text)

    async def _snapshot(self, q, blk: str | None = None, badges: bool = True) -> str | None:
        """Снимок вопроса (JPEG base64) для модели; badges — красные номера на вариантах."""
        frame = q.frame
        ids = [o.id for o in q.options] if badges else []
        try:
            await frame.evaluate(_BADGES_JS, [ids, bool(ids)])
            loc = frame.locator(f'[data-qa="{blk or q.options_box_id}"]').first
            box = await loc.bounding_box()
            if not box or box["height"] > 3000:
                return None
            math = q.picture.holds_question or q.picture.holds_codes or box["height"] < 400
            data = await loc.screenshot(type="jpeg", quality=90 if math else 60, scale="css", timeout=6000)
            if math and box["width"] < 1000 and box["height"] < 700:
                data = await asyncio.to_thread(enlarge, data)   # мелкие индексы и минусы иначе не разобрать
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
                 and not NOT_CONTINUE_RE.search(c["text"])]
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
            found = [Question.from_page(data, frame) for data in res["questions"]]
            for q in self._cleaner.clean(found):
                self._restore_pair_texts(q)
                q.key = q.make_key()
                if self.pic_text.get(q.key):
                    q.use_text_from_picture(self.pic_text[q.key])
                snap["questions"].append(q)
            snap["counter"] = snap["counter"] or res.get("counter") or ""
            for kind in ("nav", "final"):
                snap[kind] += [dict(b, frame=frame) for b in res[kind]]
        return snap

    def _restore_pair_texts(self, q: Question) -> None:
        """«Лапласа¹», «∇²φ = 0¹»: номер дописал сайт после соединения — возвращаем исходный текст."""
        now = q.pairs.left + q.pairs.right
        for left, right in self.pairs_seen:
            was = left + right
            if q.type is QuestionType.PAIRS and len(now) == len(was) and all(
                    old in new and len(new) <= len(old) + 4 for new, old in zip(now, was)):
                q.pairs.left, q.pairs.right = left, right
                return

    async def wait_for_question(self, timeout: float = NEXT_QUESTION_WAIT, force: bool = False) -> dict:
        """Сразу после ответа следующий вопрос может ещё дорисовываться (WebAsk) или появляться
        только при прокрутке — ждём и листаем вниз, чтобы модель не увидела пустую страницу
        и не завершила тест раньше времени."""
        snap = await self.analyze()
        if not force and time.perf_counter() - self._last_answer_ts > 60:
            return snap
        # страница та же, что и в прошлый раз, когда мы уже прождали впустую, — не ждём снова
        sig = (frozenset(q.key for q in snap["questions"]), tuple(b["text"] for b in snap["nav"]),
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
            self._idle_sig = (frozenset(q.key for q in snap["questions"]),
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
            if RESULT_PAGE_RE.search(t):
                return True
        return False

    def is_answered(self, q: Question) -> bool:
        if q.key in self.skipped:
            return True
        if self._hard_fails.get(q.key):
            return False   # последний ответ встал не целиком (часть галочек) — вопрос ещё не готов
        return q.key in self.answered or q.is_answered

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
            state = frozenset(q.key for q in qs) | {"nav:" + navs[0]["text"], f"answered:{len(self.answered)}"}
            if self._nav_pressed.get(state, 0) < 1 and self._may_press(snap, navs[0]["text"]):
                logging.info("Все вопросы на странице отвечены — нажимаю «%s».", navs[0]["text"])
                await self._press_nav(snap, state)
                self.stale = False
                snap = await self.wait_for_question()
                qs = snap["questions"]
                todo = [q for q in qs if not self.is_answered(q)]
        stuck = [q for q in qs if q.key in self.skipped and not q.is_answered]
        if not todo and stuck and self._skip_seen.get(stuck[0].key, 0) >= 1:
            # пропуск не помог: сайт без ответа дальше не пускает — возвращаем вопрос, ответ через click
            for q in stuck:
                self.skipped.discard(q.key)
                self._hard_fails[q.key] = 0
                self.click_hint.add(q.key)
            logging.info("↩️  Пропущенный вопрос всё ещё на экране (без ответа дальше не пустит) — возвращаю его.")
            todo = [q for q in qs if not self.is_answered(q)]
        for q in stuck:
            self._skip_seen[q.key] = self._skip_seen.get(q.key, 0) + 1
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
            if q.picture.holds_question and q.key not in self.pic_text:
                await self._read_picture(n, q)
        # отрывки из справочного текста (конспект / текст произведения) к каждому вопросу
        budget = 3500
        for q in self.shown:
            # вопрос на смысл без цитаты («Почему Герасим ушёл?», «Тема произведения») — отрывки по словам
            # приходят случайные и сбивают; там работают размышления + поиск готового разбора
            analysis = self.literary and _LIT_ANALYSIS_RE.search(q.text) and not re.search(r"[«\"“][^»\"”]{15,}[»\"”]", q.text)
            if REF.chunks and budget > 0 and not analysis and not self.rules.is_opinion(q):
                for p in [p for p in REF.find(q.text, q.all_words()) if _passage_relevant(p, q)]:
                    if budget - len(p) < 0:
                        break
                    q.passages.append(p)
                    budget -= len(p)
                # отрывки с ключевыми словами вопроса — ответ в них; только с вариантом — поиск всё равно нужен
                key = {s for s in _stems(q.text) if s not in _REF_STOP}
                # ответ в отрывке: ≥2 слова вопроса, или слово вопроса + ≥2 варианта («Проводники: медь, графит…»)
                opts = [o.text.lower().replace("ё", "е").strip(" .…;,") for o in q.options]
                qlow = q.text.lower().replace("ё", "е")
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
                q.passages_have_answer = any(_strong(p) for p in q.passages)
        if IMAGE_OPTIONS:
            for n, q in enumerate(self.shown, 1):
                if q.options_are_pictures and len(self.images) < 2:
                    await self._label_images(n, q)
                    shot = await self._snapshot(q)
                    if shot:
                        self.images.append(shot)
                        logging.info("🖼️  В%d: варианты — картинки, прикладываю снимок с номерами.", n)
                elif q.picture.block_id and len(self.images) < 2:
                    src_url = q.picture.url
                    # поиск по картинке — только когда вопрос про неё (ребус, схема, портрет);
                    # иллюстрации («пловец», «лыжник») дают в Яндексе шум и сбивают модель
                    if (IMAGE_SEARCH and src_url and q.picture.is_subject and self.img_fails < 2 and self.browser is not None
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
                            q.picture.search_hint = self.img_cache[src_url]
                    shot = await self._snapshot(q, q.picture.block_id, badges=False)
                    if shot:
                        self.images.append(shot)
                        q.picture.is_attached = True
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
            if q.key in self.click_hint and q.type is QuestionType.ORDER:
                lines.append("   ⚠️ Порядок через answer не встал. Ещё раз передай ВСЕ элементы, скопировав их текст точно; "
                             "если снова не выйдет — двигай элементы по одному (кнопки вверх/вниз через click или drag_and_drop).")
            elif q.key in self.click_hint and q.type is QuestionType.TEXT:
                lines.append("   ⚠️ Прошлый ответ поле не приняло. Дай другой через answer: только цифры, без пробелов и "
                             "запятых (для вопроса с вариантами — номера верных подряд, например 124).")
            elif q.key in self.click_hint:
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

    async def _describe(self, n: int, q: Question) -> str:
        qt = q.text if len(q.text) <= 400 else "…" + q.text[-400:]
        cut = lambda s: s if len(s) <= 150 else s[:150] + "…"
        tname = _TYPE_TITLES[q.type] if not q.required_count else f"нужно выбрать РОВНО {q.required_count} варианта(ов)"
        head = f"В{n} [{tname}] «{qt or '(текст вопроса не найден — смотри страницу)'}»"
        if q.is_choice and self.rules.asks_exception(q):
            head += ("\n   Ищешь ОШИБКУ / ЛИШНЕЕ / ИСКЛЮЧЕНИЕ: проверь каждый вариант по отдельности и выбери тот, что "
                     "не подходит. В memory — одна короткая строка: «верно: …; ошибка/лишнее: …». "
                     "Не отвечай «все верны» — такой вариант есть.")
        if q.picture.holds_question:
            head += ("\n   Сам вопрос — НА КАРТИНКЕ (снимок приложен). Сначала перепиши с неё задание и все числа по строкам "
                     "(не потеряй минусы), потом реши по шагам и сверь с вариантами. В интернете не ищи."
                     if q.picture.is_attached else "\n   Сам вопрос — на картинке, а снимок не получился: вызови screenshot и прочитай его.")
        elif q.picture.is_attached:
            head += ("\n   В вопросе картинка (ребус / схема / рисунок) — она на приложенном снимке. "
                     "Сначала опиши в memory, что на ней, потом отвечай." if q.picture.is_subject else
                     "\n   В вопросе есть картинка (на приложенном снимке). Если вопрос про неё (прибор, схема, "
                     "график) — опиши её в memory и отвечай по ней; если это просто иллюстрация — отвечай по сути вопроса.")
        for hint in (solver.hint(q.text) for solver in self._solvers):
            if hint:
                head += "\n   " + hint
        if q.passages and not self.literary:
            head += ("\n   📒 Отрывки из конспекта (скрипт подобрал их по словам вопроса — могут быть и НЕ про то). "
                     "Если ответ прямо виден в отрывке — отвечай ПО КОНСПЕКТУ, даже если в интернете или в твоей памяти "
                     "сказано иначе: тест составлен по нему (те же определения, формулировки, даты). "
                     "Если отрывки не про этот вопрос — отвечай как обычно:\n"
                     + "\n".join(f"      «{p}»" for p in q.passages))
        elif q.passages:
            head += ("\n   📖 Отрывки из текста (скрипт подобрал их по словам вопроса — могут быть и НЕ про то). "
                     "Если ответ прямо виден в отрывке — отвечай по нему. Если отрывки не про это или вопрос на смысл "
                     "(тема, идея, почему, приём) — отвечай по своему знанию произведения и школьному разбору, "
                     "НЕ выбирай вариант только потому, что его слов нет в отрывках:\n"
                     + "\n".join(f"      «{p}»" for p in q.passages))
        if q.picture.search_hint:
            head += (f"\n   Поиск по этой картинке в Яндексе: {q.picture.search_hint}\n   "
                     "(для ребуса это часто прямо подсказывает слово; сверь с вариантами. "
                     "Если зашифровано понятие, а варианты — определения, выбери определение этого понятия.)")
        if q.type is QuestionType.GRID:
            body = ("строки: " + " | ".join(f"«{r}»" for r in q.table.rows)
                    + "\n   столбцы: " + " | ".join(f"«{c}»" for c in q.table.columns))
        elif q.is_choice and q.options_are_pictures:
            body = ("варианты — картинки без подписи, см. приложенный снимок: красные номера 1, 2, 3… стоят у вариантов. "
                    "Ответ — values=['Картинка N']:\n   "
                    + "\n   ".join(f"«{o.text}»" + (f" — {o.hint}" if o.hint.startswith("Яндекс") else f" (файл: {o.hint})")
                                     if o.hint else f"«{o.text}»" for o in q.options))
        elif q.is_choice:
            body = "варианты: " + " | ".join(f"«{cut(o.text)}»" for o in q.options)
        elif q.type is QuestionType.TEXT and q.has_slider:
            body = ("ползунок — values=[число] для каждого ползунка по порядку: "
                    + " | ".join(f"{i}) «{f.label or 'ползунок'}» от {f.min:g} до {f.max:g}, шаг {f.step:g}"
                                 for i, f in enumerate(q.fields, 1)))
        elif q.type is QuestionType.TEXT:
            def _ctx(f):  # пропуск в контексте: «…с помощью ___ идентификации…»
                lab, aft = (f.label or (q.text if len(q.fields) == 1 else ""))[-70:], f.after or ""
                return f"«{lab} ___ {aft}»" if aft and not re.fullmatch(r"[\W\d]*", aft) else f"«{lab or '…'}»"
            blanks = any((f.after or "").strip() and re.search(r"[а-яёa-z]{2}", f.after or "", re.I)
                         for f in q.fields)
            if len(q.fields) == 1:
                f = q.fields[0]
                body = ("пропуск в тексте: " + _ctx(f)) if blanks else (
                    "поле для ответа" + (f" ({f.label})" if f.label else ""))
                body += " — values=['ответ']"
            else:
                body = (f"полей: {len(q.fields)} — values по порядку полей: "
                        + " | ".join(f"{i}) {_ctx(f)}" for i, f in enumerate(q.fields, 1)))
                gaps = list(re.finditer(r"\.{3,}|…|_{2,}", q.text))
                if len(gaps) == len(q.fields):
                    k = iter(range(1, len(gaps) + 1))
                    numbered = re.sub(r"\.{3,}|…|_{2,}", lambda m: f"[{next(k)}]", q.text)
                    body = (f"полей: {len(q.fields)} — пропуски в тексте пронумерованы, values — слово для "
                            f"[1], [2], … по порядку: «{numbered.strip(' *')}»")
                    blanks = True
            if blanks:
                body += ("\n   Это пропуски в тексте: впиши слово в такой форме (род, число, падеж), чтобы оно "
                         "грамматически подходило к словам ДО и ПОСЛЕ пропуска.")
        elif q.has_lists:
            opts = [item.text for item in q.rows[0].choices]
            if not opts:
                opts = await self._peek_dropdown(q, q.rows[0])
            def _lbl(s):  # расшифровка номеров из той же строки таблицы — не часть подписи строки
                for code, txt in (q.legend).items():
                    s = re.sub(rf"\s*{re.escape(code)}\s*[).:\-—–]\s*{re.escape(txt[:40])}.*$", "", s)
                return s.strip()
            body = ("строки: " + " | ".join(f"«{_lbl(r.label)}»" for r in q.rows) + "\n   " if q.type is QuestionType.MATCH else "")
            legend = q.legend
            if legend and opts:
                body += "варианты (номер — что он значит; в ответе пиши номер):\n   " + "\n   ".join(
                    f"«{o}» — {legend[o]}" if o in legend else f"«{o}»" for o in opts)
            else:
                body += "варианты: " + (" | ".join(f"«{o}»" for o in opts) if opts else "(откроются при выборе — напиши текст варианта)")
                if q.key in self._dd_search:
                    body += ("\n   (это НЕ все варианты: список с поиском, показано начало. Знаешь ответ — напиши его, "
                             "даже если здесь его нет: скрипт найдёт сам)")
            order_like = re.search(r"последовательн|по порядку|в порядке|хронологи|очерёдност|очередност|порядок", q.text, re.I)
            if not legend and opts and order_like and all(re.fullmatch(r"[0-9]{1,2}", o) for o in opts):
                body += ("\n   (номер = место в последовательности: 1 — первое, 2 — второе…; каждому событию "
                         "строки поставь его место)")
            elif not legend and opts and all(re.fullmatch(r"[0-9]{1,2}|[А-ЯЁA-Z]", o, re.I) for o in opts):
                body += ("\n   (что значат номера, скрипт не нашёл — посмотри на странице: screenshot; "
                         "НЕ расставляй номера по порядку наугад)")
        elif q.type is QuestionType.ORDER:
            body = "элементы (сейчас): " + " | ".join(f"«{i.text}»" for i in q.cards)
        elif q.type is QuestionType.PAIRS:
            body = ("слева: " + " | ".join(f"«{x}»" for x in q.pairs.left)
                    + "\n   справа: " + " | ".join(f"«{x}»" for x in q.pairs.right))
        else:
            body = ("элементы: " + " | ".join(f"«{i.text}»" for i in q.cards)
                    + "\n   места: " + " | ".join(f"«{z.text}»" for z in q.places))
        return f"{head}\n   {body}"

    def is_opinion(self, n: int) -> bool:
        """Вопрос о самом проходящем (тесты-личности, опросы): «Какой твой любимый цвет?»."""
        return 1 <= n <= len(self.shown) and (self.opinion_test or self.rules.is_opinion(self.shown[n - 1]))

    def in_notes(self, q: Question) -> bool:
        """Вопрос по теме конспекта, который модель получила целиком. Посторонние вопросы (тест на эрудицию
        с чужим конспектом) сюда не попадают — для них поиск в интернете остаётся обязательным."""
        if not self.notes_whole:
            return False
        key = {st for st in _stems(without_site_number(q.text)) if st not in _REF_STOP}
        hit = sum(1 for st in key if REF.df.get(st))
        return bool(key) and hit >= min(2, len(key)) and hit >= len(key) * 0.5

    def verify_query(self, n: int) -> str | None:
        """Запрос для обязательной проверки (ударение / написание) или None."""
        if not (1 <= n <= len(self.shown)):
            return None
        q = self.shown[n - 1]
        if q.picture.holds_question:
            return None   # искать нечего: слов вопроса скрипт не знает, их видит только модель на снимке
        stress = StressQuestion(q)
        if stress.is_about_stress:
            return stress.search_query
        if self.rules.asks_spelling(q):
            return self.query_for(n)
        if self.rules.is_opinion(q) or self.opinion_test:
            return None   # опрос — искать нечего
        if self.rules.is_registration_form(q):
            return None   # форма регистрации — искать нечего
        trope = _TROPE_RE.search(q.text + " " + " ".join(q.option_texts))
        if self.literary and _LIT_ANALYSIS_RE.search(q.text) and not trope:
            return self.query_for(n)   # «тема», «почему ушёл», «что символизирует» — в тексте прямо не сказано
        if self.in_notes(q):
            return None   # весь конспект уже у модели; если темы там нет, она вызовет поиск сама
        if q.passages and q.passages_have_answer:
            return None   # деталь сюжета — ответ в отрывках из текста
        # любой вопрос на знание (кроме расчётов): модель часто «уверенно» ошибается — сверяем с интернетом
        if VERIFY_ALL_KNOWLEDGE and q.type not in (QuestionType.GRID, QuestionType.ORDER, QuestionType.MATCH_DRAG) and not self.rules.is_calculation(q):
            return self.query_for(n)
        # варианты-картинки: модель выбирает по памяти и легко путает (Хрущёв ↔ Брежнев) — сначала поиск
        if q.options_are_pictures or self.rules.asks_date(q):
            return self.query_for(n)
        # тест по произведению, а текста нет: детали сюжета модель выдумывает — сначала поиск
        if self.literary and (q.is_choice or q.type is QuestionType.TEXT):
            return self.query_for(n)
        return None

    def _show_count(self, todo: list) -> int:
        """Сколько вопросов показать модели за шаг. Вопрос на знание — строго по одному: иначе модель
        отвечает на всю пачку по памяти, а поиском проверяется только первый. Пачкой — только то,
        что не ищется (опрос / тест-личность, задачи на расчёт)."""
        n = 0
        for q in todo[:MAX_SHOWN_QUESTIONS]:
            if not (self.opinion_test or self.rules.is_opinion(q) or self.rules.is_calculation(q)):
                break
            n += 1
        return max(n, 1)

    def query_for(self, n: int) -> str | None:
        """Запрос для поиска по вопросу В{n}: текст вопроса + варианты."""
        if not (1 <= n <= len(self.shown)):
            return None
        q = self.shown[n - 1]
        opts = q.option_texts[:5]
        if q.type is QuestionType.PAIRS:
            opts = q.pairs.left[:5]
        if q.options_are_pictures:  # варианты «Картинка N» в запросе бесполезны — только суть вопроса
            opts = []
        text = without_site_number(q.text.lstrip("…").replace("*", " ")).strip()
        # служебные хвосты сайта («Выберите один из 6 вариантов ответа:») — шум для поисковика
        text = re.sub(r"\s*(?:Выберите\s+(?:один|несколько)\s+из\s+\d+\s+вариант\w*\s+ответ\w*|"
                      r"Можно\s+выбрать\s+несколько\s+вариантов|Варианты\s+ответов|Запишите\s+ответ|Введите\s+ответ)\s*:?\s*", " ", text, flags=re.I).strip()
        if q.type is QuestionType.MATCH and q.rows and len(_stems(text)) < 4:
            # заголовок сопоставления («Описание», «Герой романа») для поисковика пуст — суть в строках
            labels = q.row_labels
            # короткие строки (имена, термины) — все сразу; длинные (описания) — только первая
            text = f"{text} " + (" ".join(labels) if all(len(l) <= 40 for l in labels) else labels[0][:120])
            if not opts:
                opts = [item.text for item in q.rows[0].items][:5]
        legend = q.legend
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
        return self.shown[m - 1].key if m is not None and 1 <= m <= len(self.shown) else None

    def remember_prior(self, n: int, values: list) -> None:
        if 1 <= n <= len(self.shown) and len(values) == 1:
            self.prior_answer[self.shown[n - 1].key] = str(values[0])

    def deep_extract(self, query: str):
        """Для глубокого поиска: функция page_text → абзацы страницы про вопрос, по которому ищем (или '')."""
        q = self._search_target(query)
        return SearchEvidence(q).paragraphs if q is not None else None

    def answer_check(self, query: str):
        """Проверка выдачи для вопроса, по которому ищем: функция text → есть ли там ответ. None — не проверять."""
        q = self._search_target(query)
        return SearchEvidence(q).has_answer if q is not None else None

    def _search_target(self, query: str):
        """Вопрос на экране, к которому относится поисковый запрос (больше всего общих слов)."""
        qs = set(_stems(query))
        best, score = None, 0
        for q in self.shown:
            if not q.is_choice or not q.options or self.rules.is_calculation(q):
                continue
            k = len(qs & set(_stems(q.text)))
            if k > score:
                best, score = q, k
        return best if best is not None and score >= 2 else None

    def note_search(self, text: str) -> str:
        """По выдаче поиска определяет ударение в вопросах-ударениях. Возвращает подсказку для модели."""
        notes = []
        for n, q in enumerate(self.shown, 1):
            stress = StressQuestion(q)
            win = stress.confirmed_option(text) if stress.is_about_stress else None
            if win:
                self.stress_hint[q.key] = win
                notes.append(f"Скрипт: по выдаче поиска для В{n} правильное ударение — «{win}».")
        for n, q in enumerate(self.shown, 1):
            if q.is_choice and not StressQuestion(q).has_stressed_options:
                hint = SearchEvidence(q).hint(text, self.prior_answer.get(q.key, ""))
                if hint:
                    notes.append(f"Скрипт: В{n} — {hint}")
        return "\n".join(notes)

    def _map_number(self, n: int, values: list[str] | None = None) -> int | None:
        """Модель часто пишет номер вопроса с сайта («10»), а не номер из блока (В1)."""
        if 1 <= n <= len(self.shown):
            return n
        for i, q in enumerate(self.shown, 1):
            if re.match(rf"^\W*(вопрос\s*)?{n}\b", q.text.lstrip("…"), re.I) or re.search(rf"·\s*{n}\.", q.text):
                return i
        if len(self.shown) != 1:
            return None
        # один вопрос в блоке, а номер чужой: это либо опечатка в номере, либо ответ НАПЕРЁД на вопрос,
        # которого ещё нет в блоке (модель видит всю страницу) — его нельзя вписать в текущий
        q = self.shown[0]
        if q.is_choice and q.options and values:
            texts = q.option_texts
            return 1 if all(OptionMatcher(texts).closest([v], 0.75) for v in values) else None
        site = re.match(r"^\W*(?:вопрос\s*)?(\d{1,3})\b", q.text.lstrip("…"), re.I)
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
                now = {q.key for q in (await self.analyze())["questions"]}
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
        key = self.shown[n - 1].key
        if key in self.answered:
            return ActionResult(error=f"В{n} уже отвечен ({self.answered[key]}). Повторно не отвечаю.")
        # модель иногда сбивается в JSON и пишет «]}**14**» — убираем обломки скобок, сам ответ остаётся
        values = [re.sub(r"^[\]}][\]}{\[\"*\s]*|(?<=\*)\*+$|\*+$", "", v) if re.match(r"\s*[\]}]", v) else v for v in values]
        values = [clean(v) for v in values if clean(v)]
        if not values:
            return ActionResult(error="Пустой ответ: передай values=['...'].")
        hint = self.stress_hint.get(key)
        if hint and values != [hint]:
            logging.info("Ударение по выдаче поиска: «%s», модель выбрала «%s» — ставлю «%s».", hint, values[0], hint)
            values = [hint]

        snap = await self.analyze()
        q = next((x for x in snap["questions"] if x.key == key), None)
        if q is None:
            self.stale = True
            return ActionResult(extracted_content=f"В{n} пропущен: вопроса уже нет на странице (она сменилась).")

        handler = {
            QuestionType.SINGLE: self._do_single, QuestionType.MULTI: self._do_multi, QuestionType.TEXT: self._do_text,
            QuestionType.SELECT: self._do_rows, QuestionType.MATCH: self._do_rows, QuestionType.GRID: self._do_grid,
            QuestionType.ORDER: self._do_order, QuestionType.MATCH_DRAG: self._do_match_drag,
            QuestionType.PAIRS: self._do_pairs,
        }[q.type]
        try:
            err = await handler(q, values)
        except Exception as e:
            err = f"ошибка выполнения: {str(e).splitlines()[0][:200]}"
        if err and "не найден" in err and q.is_choice:
            # вариант написан неточно: берём ближайший по тексту (при повторной ошибке — смелее)
            self._fails[key] = self._fails.get(key, 0) + 1
            fixed = OptionMatcher(q.option_texts).closest(values, 0.75 if self._fails[key] < 2 else 0.5)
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
            if self._hard_fails[key] >= 3 and q.is_choice and q.options:
                # третий раз мимо: ставим ближайший к ответу модели вариант (лучше, чем вечный повтор)
                fixed = OptionMatcher(q.option_texts).closest(values, 0.0)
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
        if q.site_number:
            self.done_counters.add(q.site_number)
        self._test_frame = q.frame
        self._last_answer_ts = time.perf_counter()
        entry = {"type": q.type.value, "question": q.text, "answer": values, "searched": searched, "nav": ""}
        self.log.append(entry)
        logging.info("✍️  В%d [%s] «%s» → %s", n, q.type.value, short(q.text), " | ".join(values))

        nav_msg = await self._after_answer(q, snap)
        entry["nav"] = nav_msg
        return ActionResult(
            extracted_content=f"В{n}: ответ поставлен ({' | '.join(values)}). {nav_msg}".strip(),
            long_term_memory=f"Ответил на «{short(q.text, 60)}»: {' | '.join(values)}",
        )

    async def _after_answer(self, q: Question, before: dict) -> str:
        """Автопереход или «Далее»: решает код, сравнивая вопросы до и после."""
        key = q.key
        others = {x.key for x in before["questions"]} - {key}

        qtext = _norm(q.text)

        def advanced(s) -> bool:
            now = {x.key for x in s["questions"]}
            if q.type in (QuestionType.ORDER, QuestionType.MATCH_DRAG):  # после перетаскивания вопрос «меняет вид» — не признак
                return False
            # ключ вопроса после ответа может измениться (выбранный пункт списка, текст в поле) —
            # если на странице тот же текст вопроса того же типа, вопрос никуда не делся
            if any(_norm(x.text) == qtext and x.type == q.type for x in s["questions"]):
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
        keys = frozenset(x.key for x in snap["questions"]) | {key}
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
            if keys & {x.key for x in snap["questions"]}:
                break  # вопрос остался на месте — повторно не жмём
            keys = frozenset(x.key for x in snap["questions"]) | {"nav:" + b["text"]}
        if snap["final"] and not any(not self.is_answered(x) for x in snap["questions"]):
            return (f"Скрипт нажал «{' → '.join(pressed)}». Все вопросы отвечены, видна финальная кнопка "
                    f"«{snap['final'][0]['text']}» — {_FINAL_INSTRUCTION}")
        return f"Скрипт нажал «{' → '.join(pressed)}», но новый вопрос не появился — посмотри на страницу."

    async def _states(self, frame, ids: list[str]) -> list:
        return await frame.evaluate(_OPTION_STATE_JS, ids)

    async def _do_single(self, q, values):
        if len(values) != 1:
            return "в этом вопросе один ответ — передай один вариант."
        i, err = OptionMatcher(q.option_texts).find_picture(values[0])
        if err:
            return err
        o = q.options[i]
        if o.selected:
            return None  # уже выбран — повторный клик мог бы снять выбор
        err = await self._click(q.frame, o.id)
        if err:
            return err
        if o.input_id:
            st = (await self._states(q.frame, [o.input_id]))[0]
            if st is False:  # клик по подписи не сработал — кликаем прямо по radio
                await q.frame.locator(f'[data-qa="{o.input_id}"]').first.check(force=True, timeout=3000)
                if (await self._states(q.frame, [o.input_id]))[0] is False:
                    return f"вариант «{o.text}» не отметился."
        return None

    async def _do_grid(self, q, values):
        rows = list(q.table.rows)
        plan, done_rows = [], set()
        for v in values:
            v = v.strip("«»'\" ")
            parts = split_pair(v)
            if len(parts) != 2:
                m = re.match(r"^(.+?)\s*:\s*(.+)$", v)
                parts = [m.group(1), m.group(2)] if m else parts
            if len(parts) != 2:
                return f"«{v}»: пиши пары 'строка → столбец'."
            ri, err = OptionMatcher(rows, "строка").find(parts[0].strip("«»'\" "))
            if err:
                return err
            cols = list(q.table.rows[rows[ri]])
            ci, err = OptionMatcher(cols, "столбец").find(parts[1].strip("«»'\" "))
            if err:
                return err
            plan.append(q.table.rows[rows[ri]][cols[ci]])
            done_rows.add(ri)
        if len(done_rows) < len(rows):
            return f"нужен ответ для КАЖДОЙ строки ({len(rows)}), а дано для {len(done_rows)}."
        for i in plan:
            o = q.options[i]
            if o.selected:
                continue
            err = await self._click(q.frame, o.id)
            if err:
                return f"«{o.text}»: {err}"
            if o.input_id and (await self._states(q.frame, [o.input_id]))[0] is False:
                await q.frame.locator(f'[data-qa="{o.input_id}"]').first.check(force=True, timeout=3000)
        return None

    async def _do_multi(self, q, values):
        matcher = OptionMatcher(q.option_texts)
        want = set()
        for v in values:
            i, err = matcher.find_picture(v)
            if err:
                return err
            want.add(i)
        for i, o in enumerate(q.options):
            ids = [o.input_id or o.id]
            cur = (await self._states(q.frame, ids))[0]
            if bool(cur) == (i in want):
                continue
            if cur is False and i not in want and not o.input_id:
                continue  # у самодельного варианта состояние неизвестно — лишний раз не кликаем
            err = await self._click(q.frame, o.id)
            if err:
                return f"«{o.text}»: {err}"
        if any(o.input_id for o in q.options):
            states = await self._states(q.frame, [o.input_id for o in q.options])
            wrong = [i for i, s in enumerate(states) if s is not None and bool(s) != (i in want)]
            for i in wrong:   # клик не попал (перекрыто, вне экрана) — ставим отметку напрямую
                loc = q.frame.locator(f'[data-qa="{q.options[i].input_id}"]').first
                try:
                    await loc.scroll_into_view_if_needed(timeout=2000)
                    await (loc.check if i in want else loc.uncheck)(force=True, timeout=3000)
                except Exception:
                    pass
            if wrong:
                states = await self._states(q.frame, [o.input_id for o in q.options])
                wrong = [q.options[i].text for i, s in enumerate(states) if s is not None and bool(s) != (i in want)]
            if wrong:
                return "не удалось выставить отметки у: " + ", ".join(f"«{w}»" for w in wrong)
        return None

    async def _do_text(self, q, values):
        fields = q.fields
        if len(values) != len(fields):
            if len(fields) == 1:
                values = [", ".join(values)]
            else:
                return f"полей {len(fields)}, а значений {len(values)} — дай значение для каждого поля по порядку."
        for f, v in zip(fields, values):
            loc = q.frame.locator(f'[data-qa="{f.id}"]').first
            if f.is_slider:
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
            if clean(got) != clean(v) and not clean(got):
                # поле только для цифр молча стирает «1, 2, 4» — номера вариантов пишут туда подряд: «124»
                if re.fullmatch(r"\s*\d(?:\s*[,;. ]\s*\d)+\s*", v) and (len(re.findall(r"\d", v)) > 2 or re.search(r"[\s;]", v.strip())):
                    v = "".join(re.findall(r"\d", v))
                    await loc.fill(v, timeout=3000)
                    await loc.dispatch_event("change")
                    await loc.evaluate("e => e.blur()")
                    got = await loc.input_value()
                if not clean(got):
                    return (f"поле не приняло «{v}» и осталось пустым: оно только для цифр. Дай одно число; если вопрос "
                            "с вариантами — номера верных вариантов по порядку подряд, без пробелов и запятых, например 124.")
            if clean(got) != clean(v):
                return f"в поле записалось «{got}» вместо «{v}»."
        return None

    async def _set_slider(self, loc, f, v) -> str | None:
        m = re.search(r"-?\d+(?:[.,]\d+)?", v)
        if not m:
            return f"для ползунка нужно число от {f.min:g} до {f.max:g}, а не «{v}»."
        x = min(max(float(m.group().replace(",", ".")), f.min), f.max)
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
            steps = int(round((x - f.min) / f.step))
            for _ in range(min(steps, 300)):
                await loc.press("ArrowRight")
            got = float(await loc.get_attribute("aria-valuenow") or "nan")
        if abs(got - x) > f.step / 2:
            return f"ползунок встал на {got:g} вместо {x:g}."
        return None

    def _row_plan(self, q, values) -> tuple[list[tuple[Row, str]] | None, str | None]:
        rows = q.rows
        if len(rows) == 1:
            return [(rows[0], values[0])], None
        if all(is_pair(v) for v in values):
            plan = []
            for v in values:
                left, right = split_pair(v)
                i, err = OptionMatcher([r.label for r in rows], "строка").find(left)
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
        missing = [r.label for r in q.rows if not r.chosen and all(r is not p[0] for p in plan)]
        if missing and len(q.rows) > 1:
            return "нет ответа для строк: " + " | ".join(f"«{m}»" for m in missing) + " — передай пары для ВСЕХ строк."
        legend = q.legend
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
                        i, e2 = OptionMatcher(texts).find(v)
                        if e2 is None:
                            v = codes[i]
                fixed.append((row, v))
            plan = fixed
        for row, value in plan:
            err = await (self._choose_native(q.frame, row, value) if row.select_id else self._choose_dropdown(q, row, value))
            if err:
                return (f"«{row.label}»: " if row.label else "") + err
        return None

    async def _choose_native(self, frame, row, value):
        opts = row.choices
        i, err = OptionMatcher([o.text for o in opts]).find(value)
        if err:
            return err
        loc = frame.locator(f'[data-qa="{row.select_id}"]').first
        await loc.select_option(index=opts[i].index, force=True, timeout=3000)
        got = await loc.evaluate("e => e.selectedIndex")
        return None if got == opts[i].index else f"пункт «{opts[i].text}» не выбрался."

    async def _open_dropdown(self, frame, row) -> list[dict]:
        for _ in range(2):  # если список был открыт, первый клик его закрывает
            await frame.evaluate(_POPUP_JS, ["mark", ""])
            await self._click(frame, row.id)
            await asyncio.sleep(0.4)
            opts = await frame.evaluate(_POPUP_JS, ["list", f"p{self.gen}_"])
            if opts:
                return opts
        return []

    async def _peek_dropdown(self, q, row) -> list[str]:
        """Открывает самодельный список, читает пункты и закрывает (для подсказки модели)."""
        ck = q.key
        if ck not in self._dd_cache:
            try:
                opts = await self._open_dropdown(q.frame, row)
                if opts and await q.frame.evaluate(_POPUP_JS, ["search", f"f{self.gen}_"]):
                    self._dd_search.add(ck)
                await self.page.keyboard.press("Escape")
                await asyncio.sleep(0.2)
                if opts and await q.frame.evaluate(_ANY_VISIBLE_JS, [o["id"] for o in opts]):
                    await self._click(q.frame, row.id)  # Escape не закрыл — закрываем кликом
            except Exception:
                opts = []
            self._dd_cache[ck] = [o["text"] for o in opts][:20]
        return self._dd_cache[ck]

    async def _choose_dropdown(self, q, row, value):
        frame = q.frame
        opts = await self._open_dropdown(frame, row)
        if not opts:
            return "список не открылся."
        i, err = OptionMatcher([o["text"] for o in opts], "пункт").find(value)
        if err:
            # список с поиском показывает только часть пунктов — вписываем ответ в его строку поиска
            find = await frame.evaluate(_POPUP_JS, ["search", f"f{self.gen}_"])
            if find:
                await frame.locator(f'[data-qa="{find[0]["id"]}"]').first.fill(value, timeout=2000)
                await asyncio.sleep(0.6)
                found = await frame.evaluate(_POPUP_JS, ["list", f"s{self.gen}_"])
                if found:
                    i, err2 = OptionMatcher([o["text"] for o in found], "пункт").find(value)
                    if not err2:
                        opts, err = found, None
        if err:
            await self.page.keyboard.press("Escape")
            await asyncio.sleep(0.15)
            if await frame.evaluate(_ANY_VISIBLE_JS, [o["id"] for o in opts]):
                await self._click(frame, row.id)   # Escape не закрыл список — закрываем кликом
            return err
        err = await self._click(frame, opts[i]["id"])
        if err:
            return err
        await asyncio.sleep(0.3)
        try:   # пометка «выбрано»: у самодельного списка после выбора просто меняется текст
            await frame.locator(f'[data-qa="{row.id}"]').first.evaluate("e => e.setAttribute('data-qa-dd', '1')", timeout=500)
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
        items = q.cards
        texts = [it.text for it in items]
        picked = []
        for v in values:
            i, err = OptionMatcher(texts, "элемент").find(v)
            if err:
                return err
            picked.append(i)
        if len(set(picked)) != len(items) or len(picked) != len(items):
            return f"перечисли ВСЕ {len(items)} элементов, каждый один раз."
        want = [texts[i] for i in picked]
        frame, st = q.frame, {"box": q.cards_box_id, "items": items}

        async def state():
            """Текущий порядок. Многие сайты после каждой перестановки рисуют список заново, и прежние
            метки пропадают — тогда находим этот же вопрос на странице ещё раз."""
            for _ in range(3):
                cur = await frame.evaluate(_READ_ORDER_JS, st["box"]) or []
                by_id = {it.id: it for it in st["items"]}
                if len(cur) == len(by_id) and set(cur) == set(by_id):
                    return [by_id[c] for c in cur]
                snap = await self.analyze()
                fresh = next((x for x in snap["questions"] if x.key == q.key), None)
                if fresh:
                    st["box"], st["items"] = fresh.cards_box_id, fresh.cards
                else:
                    await asyncio.sleep(0.2)
            return None

        for _ in range(len(items) ** 2):
            cur = await state()
            if cur is None:
                return "список элементов пропал со страницы."
            now = [it.text for it in cur]
            if now == want:
                return None
            pos = next(i for i, (a, b) in enumerate(zip(now, want)) if a != b)
            src_pos = now.index(want[pos], pos)
            src, dst = cur[src_pos], cur[pos]

            async def moved(now=now):
                after = await state()
                return after is not None and [it.text for it in after] != now

            if src.up:  # стрелки ↑/↓ надёжнее перетаскивания; по одному нажатию — список мог перерисоваться
                await self._click(frame, src.up)
                done = False
                for _ in range(6):
                    done = await moved()
                    if done:
                        break
                    await asyncio.sleep(0.1)
                if done:
                    continue
            if not await self._drag(frame, src.id, dst.id, src_pos > pos, moved):
                return "не получилось переставить элементы (сайт не принимает перетаскивание)."
        cur = await state()
        return None if cur and [it.text for it in cur] == want else "порядок выставился не полностью."

    async def _do_pairs(self, q, values):
        """«Соедините пары»: клик по элементу слева, потом по его паре справа."""
        left, right, plan = q.pairs.left, q.pairs.right, {}
        for v in values:
            if not is_pair(v):
                return "передай пары в виде 'левое → правое'."
            a, b = (x.strip() for x in split_pair(v))
            i, err = OptionMatcher(left, "элемент").find(a)
            if err:   # модель могла написать наоборот: «Лапласа → ∇²φ = 0»
                i2, err2 = OptionMatcher(left, "элемент").find(b)
                if err2:
                    return err
                i, b = i2, a
            j, err = OptionMatcher(right, "элемент").find(b)
            if err:
                return err
            plan[i] = j
        missing = [left[i] for i in range(len(left)) if i not in plan]
        if missing and len(left) <= len(right):
            return "нет пары для: " + " | ".join(f"«{m}»" for m in missing) + " — передай пары для ВСЕХ элементов слева."
        if len(set(plan.values())) < len(plan) and len(left) <= len(right):
            return "один элемент справа указан дважды — у каждого элемента слева своя пара."
        frame = q.frame

        async def js(mode, side="", i=0, new=""):
            return await frame.evaluate(_PAIRS_JS, [q.pairs.box_id, q.pairs.tag, left, right, mode, side, i, new])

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
        items, zones = q.cards, q.places

        def find_in(text, group, what):   # по тексту или по букве («E»)
            for n, x in enumerate(group):
                if x.code and _norm(text).strip(" .)") == _norm(x.code):
                    return n, None
            return OptionMatcher([x.text for x in group], what).find(text)

        for v in values:
            if not is_pair(v):
                return "передай пары в виде 'элемент → место'."
            left, right = split_pair(v)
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
            card = it.code or it.text   # что написано на самой карточке
            find = [q.places_box_id, card, j, len(zones), f"dr{self.gen}_{i}_", _ZONE_SEL]
            now = await q.frame.evaluate(_DRAG_FIND_JS, find)
            if now and now[2]:
                continue
            src, dst = (now[0], now[1]) if now else (it.id, z.id)

            async def placed(it=it, z=z, find=find, card=card):
                got = await q.frame.evaluate(_DRAG_FIND_JS, find)
                return got[2] if got else await q.frame.evaluate(_IN_ZONE_JS, [it.id, z.id, card])

            if not await self._drag(q.frame, src, dst, False, placed):
                return f"не удалось перетащить «{it.text}» в «{z.text}»."
        return None


DRIVER = QuizDriver()
