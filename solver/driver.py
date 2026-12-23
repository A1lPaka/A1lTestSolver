"""Ход теста: что показать модели, как поставить её ответ и когда нажать «Далее».
Саму страницу читают классы из solver/page/. На этапе 5.4 остальное тоже делится: ответы, кнопки, TestSession."""
import asyncio
import logging
import re
import time

from browser_use import ActionResult

from .config import AUTO_ADVANCE_WAIT, MAX_SHOWN_QUESTIONS, VERIFY_ALL_KNOWLEDGE, _FINAL_INSTRUCTION
from .notes import REF, _LIT_ANALYSIS_RE, _TROPE_RE
from .page import (
    PageDescriber, PageSnapshot, PageView, PassagePicker, PictureLabels, PictureReader, ProgressCounter, QuestionDescriber,
    QuestionReader, QuestionWaiter, ResultReader, TestPage,
)
from .page_js import (
    _ANY_VISIBLE_JS, _CONTINUE_JS, _DRAG_FIND_JS, _HTML5_DRAG_JS, _IN_ZONE_JS, _OPTION_STATE_JS, _PAIRS_JS, _POPUP_JS,
    _READ_ORDER_JS, _ZONE_SEL,
)
from .page_phrases import NOT_CONTINUE_RE
from .questions import (
    OptionMatcher, Question, QuestionRules, QuestionType, Row, SearchEvidence, StressQuestion, is_pair, split_pair,
    without_site_number,
)
from .search import SEARCH_STATE
from .state import LAST_ACTION
from .text import _REF_STOP, _norm, _stems, clean, short

_ANSWER_BTN_RE = re.compile(r"^\s*(?:ответить|проверить|(?:отправить|подтвердить|принять|сохранить) ответ|submit answer|check)\s*$", re.I)
_EMPTY_STEPS_TO_FINISH = 3   # столько шагов подряд нет ни вопросов, ни кнопок — тест закончен


class QuizDriver:
    """Ведёт тест: показывает модели вопросы, ставит её ответы, жмёт «Далее» и помнит, что уже отвечено."""

    def __init__(self):
        self.rules = QuestionRules()
        self.tab = TestPage()
        self.reader = QuestionReader(self.tab)
        self.waiter = QuestionWaiter(self.tab, self.reader, self.is_answered)
        self.result = ResultReader(self.tab)
        self._progress = ProgressCounter(self.tab)
        self._pictures = PictureReader(PictureLabels(self.tab, self.rules))
        self._passages = PassagePicker(REF, self.rules)
        self._describer = PageDescriber(QuestionDescriber(self.rules))

        # о чём тест: определяется до запуска по заголовку и конспектам
        self.topic = ""                       # тема теста из заголовка («химия оксиды») — для запросов
        self.opinion_test = False             # весь тест — опрос / тест-личность (по заголовку)
        self.literary = ""                    # тест по произведению («Городок в табакерке») — название
        self.notes_whole = False              # конспект отдан модели целиком

        # что видит модель на этом шаге
        self.shown: list[Question] = []       # показанные ей вопросы (В1, В2, ...)
        self.images: list[str] = []           # снимки вопросов с картинками
        self.stale = False                    # страница сменилась внутри шага
        self.all_done = False

        # что уже отвечено
        self.answered: dict[str, list[str]] = {}
        self.log: list[dict] = []
        self.done_counters: set[str] = set()  # номера вопросов сайта («3» из «Вопрос 3 из 10»), на которые ответили

        # что не получилось
        self._fails: dict[str, int] = {}      # неудачные ответы по вопросу
        self._hard_fails: dict[str, int] = {} # подряд не поставленные ответы (не опечатка в варианте)
        self.skipped: set[str] = set()        # вопросы, которые скрипт пропустил после 3 неудач
        self._skip_seen: dict[str, int] = {}
        self.click_hint: set[str] = set()     # вопросы, где answer не сработал — ставить через click
        self.leave_tries: dict[str, int] = {} # сколько раз модель пыталась уйти, не ответив

        # поиск в интернете
        self.prior_answer: dict[str, str] = {}   # ключ вопроса → ответ модели ДО поиска
        self.verified: set[str] = set()          # вопросы, по которым уже был проверочный поиск
        self.stress_hint: dict[str, str] = {}    # ключ вопроса → вариант с ударением по поисковой выдаче

        # кнопки и конец теста
        self._nav_pressed: dict[frozenset, int] = {}
        self._continue_pressed: set[str] = set()
        self.finish_refusals = 0
        self.unseen_refusals = 0
        self.empty_seen = 0                   # сколько шагов подряд на странице нет ни вопросов, ни кнопок

        # самодельные выпадающие списки
        self._dd_cache: dict[str, list[str]] = {}
        self._dd_search: set[str] = set()     # списки с поиском: видна только часть пунктов

    @property
    def ready(self) -> bool:
        return self.tab.is_ready

    def is_answered(self, q: Question) -> bool:
        if q.key in self.skipped:
            return True
        if self._hard_fails.get(q.key):
            return False   # последний ответ встал не целиком (часть галочек) — вопрос ещё не готов
        return q.key in self.answered or q.is_answered

    def _unanswered(self, snap: PageSnapshot) -> list[Question]:
        return [q for q in snap.questions if not self.is_answered(q)]

    # --- шаг модели: что ей показать ---
    async def observe(self) -> str | None:
        """Блок «ВОПРОСЫ НА СТРАНИЦЕ» для модели — добавляется к каждому шагу."""
        self.stale = False
        await self.tab.close_popups()
        await self.tab.open_details()
        snap = await self.waiter.wait()
        if snap.questions and await self.tab.wait_images():
            snap = await self.reader.read()   # картинка догрузилась — теперь она видна как часть вопроса
        snap = await self._skip_intro(snap)
        snap = await self._leave_answered_page(snap)
        self._return_skipped(snap)
        await self._progress.update()
        snap = await self._continue_test(snap)
        snap = await self._load_all_options(snap)
        await self._show(self._unanswered(snap))
        return await self._describe_page(snap)

    async def _skip_intro(self, snap: PageSnapshot) -> PageSnapshot:
        """Тест ещё не начат, вопросов нет, а «Далее» есть (страница-вступление после «Пройти тест»):
        жмём сами — слабые модели здесь путаются и кликают по чему попало."""
        buttons = snap.active_next_buttons
        if snap.questions or not buttons or self.answered:
            return snap
        state = frozenset({"intro:" + buttons[0].text})
        if self._nav_pressed.get(state, 0) >= 2 or _ANSWER_BTN_RE.search(buttons[0].text):
            return snap
        logging.info("Вопросов ещё нет, есть «%s» — нажимаю её сам (вступление теста).", buttons[0].text)
        await self._press_nav(snap, state)
        self.stale = False
        return await self.waiter.wait()

    async def _leave_answered_page(self, snap: PageSnapshot) -> PageSnapshot:
        """Всё на странице отвечено, а «Далее» не нажата (например, после «Ответить» появилась «Далее»).
        Только если недавно отвечал сам скрипт: иначе «отвечено» может оказаться ошибкой распознавания."""
        buttons = snap.active_next_buttons
        if self._unanswered(snap) or not buttons or self.waiter.seconds_since_answer >= 90:
            return snap
        # число ответов — чтобы одинаково «пустые» страницы разных вопросов не считались одной и той же
        state = snap.keys | {"nav:" + buttons[0].text, f"answered:{len(self.answered)}"}
        if self._nav_pressed.get(state, 0) >= 1 or not self._may_press(snap, buttons[0].text):
            return snap
        logging.info("Все вопросы на странице отвечены — нажимаю «%s».", buttons[0].text)
        await self._press_nav(snap, state)
        self.stale = False
        return await self.waiter.wait()

    def _return_skipped(self, snap: PageSnapshot) -> None:
        """Пропуск не помог: сайт без ответа дальше не пускает — возвращаем вопрос, ответ через click."""
        stuck = [q for q in snap.questions if q.key in self.skipped and not q.is_answered]
        if stuck and not self._unanswered(snap) and self._skip_seen.get(stuck[0].key, 0) >= 1:
            for q in stuck:
                self.skipped.discard(q.key)
                self._hard_fails[q.key] = 0
                self.click_hint.add(q.key)
            logging.info("↩️  Пропущенный вопрос всё ещё на экране (без ответа дальше не пустит) — возвращаю его.")
        for q in stuck:
            self._skip_seen[q.key] = self._skip_seen.get(q.key, 0) + 1

    async def _continue_test(self, snap: PageSnapshot) -> PageSnapshot:
        """Вопросы кончились, но тест может идти дальше через кнопку с необычным текстом."""
        if self._unanswered(snap) or not self.answered or self._unseen(snap) or not await self.press_continue():
            return snap
        self.stale = False
        return await self.waiter.wait(force=True)

    async def _load_all_options(self, snap: PageSnapshot) -> PageSnapshot:
        """Варианты ниже экрана могут подгружаться при прокрутке: долистываем и читаем страницу ещё раз."""
        todo = self._unanswered(snap)
        if not todo or not await self.tab.scroll_to_last_options(todo[:self._show_count(todo)]):
            return snap
        await asyncio.sleep(0.7)
        return await self.reader.read()

    async def _show(self, todo: list[Question]) -> None:
        """Выбирает вопросы для этого шага и собирает к ним всё, что поможет ответить."""
        self.shown = todo[:self._show_count(todo)]
        for n, q in enumerate(self.shown, 1):
            if q.picture.holds_question and not self.reader.is_picture_tried(q):
                self.reader.remember_picture_text(q, await self._pictures.read_text(n, q))
        self._passages.pick(self.shown, bool(self.literary))
        self.images = await self._pictures.take_snapshots(self.shown)

    async def _describe_page(self, snap: PageSnapshot) -> str:
        todo = self._unanswered(snap)
        is_over = bool(self.answered) and not todo   # отвечено всё, что видно
        self.all_done = is_over and not snap.active_next_buttons
        if is_over:   # возможно, на экране итог: запоминаем его сразу
            await self.result.notice_score()
        self._count_empty_steps(snap)
        if is_over and (self.empty_seen >= _EMPTY_STEPS_TO_FINISH or await self.result.is_result_page()):
            return self._describer.describe_result()
        if is_over and self._unseen(snap):
            self.all_done = False
            return self._describer.describe_unknown_question(self._unseen(snap))
        for q in self.shown:
            if q.has_lists and not q.rows[0].choices:
                await self._peek_dropdown(q)
        return self._describer.describe(PageView(
            snapshot=snap, unanswered=todo, shown=self.shown, stuck_keys=self.click_hint,
            has_answers=bool(self.answered), is_literary=bool(self.literary)))

    def _count_empty_steps(self, snap: PageSnapshot) -> None:
        """Считает шаги подряд, на которых нет ни вопросов, ни кнопок."""
        is_empty = bool(self.answered) and not (snap.questions or snap.final_buttons or snap.active_next_buttons)
        self.empty_seen = self.empty_seen + 1 if is_empty else 0
        if self.empty_seen == _EMPTY_STEPS_TO_FINISH:
            logging.info("Вопросов и кнопок нет уже 3 шага подряд — считаю тест законченным.")

    # --- конец теста ---
    async def finish_check(self) -> str | None:
        """Причина НЕ завершать тест или None. Ждёт и листает: вопросы могут появиться ниже."""
        if not self.ready:
            return None
        await self.tab.close_popups()
        snap = await self.waiter.wait(timeout=8, force=True)
        left = len(self._unanswered(snap))
        if not left and self._unseen(snap) and self.unseen_refusals < 3:
            self.unseen_refusals += 1
            return (f"на экране вопрос {self._unseen(snap)}, на него ещё не отвечали, а скрипт его не распознал. Сделай screenshot и "
                    "ответь через click / input / drag_and_drop, потом нажми «Ответить»")
        if not left and await self.press_continue():
            snap = await self.waiter.wait(timeout=8, force=True)
            left = len(self._unanswered(snap))
        if left:
            return f"на странице есть неотвеченные вопросы ({left}) — ответь на них"
        await self.result.wait_counting()
        if await self.result.is_result_page():
            await self.result.notice_score()
        if snap.final_buttons or self.empty_seen >= _EMPTY_STEPS_TO_FINISH or await self.result.is_result_page():
            return None   # видна финальная кнопка или уже страница результата — счётчик («7 из 10» в разборе) не важен
        prog = await self._progress.update()
        if prog and prog[0] < prog[1] and self.finish_refusals < 2:
            self.finish_refusals += 1
            return (f"по счётчику на странице это вопрос {prog[0]} из {prog[1]}. Если есть кнопка перехода "
                    "дальше (Далее / Продолжить / Следующий) — нажми её через click, иначе wait")
        return None

    async def press_continue(self) -> str | None:
        """Все вопросы отвечены, «Далее» нет, но тест идёт дальше через кнопку с необычным
        текстом («Проверить пересечение»). Жмёт последнюю ещё не нажатую такую кнопку во фрейме теста."""
        frame = self.tab.live_test_frame
        if frame is None:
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
        button = frame.locator(f'[data-qa-c="{c["id"]}"]').first
        try:
            await button.click(timeout=3000)
        except Exception:
            try:
                await button.evaluate("e => e.click()")
            except Exception:
                return None
        logging.info("➡️  Вопросов нет — нажимаю кнопку перехода «%s».", c["text"])
        self.stale = True
        self.waiter.button_pressed()
        await asyncio.sleep(1.0)
        return c["text"]

    # --- вопросы на экране и поиск по ним ---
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
            if await self.tab.close_popups():  # клик перехватило всплывающее окно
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
            await self.tab.page.mouse.move(2, 2)
        except Exception:
            pass
        await asyncio.sleep(0.15)
        return None

    async def _wait_change(self, keys: frozenset, timeout: float = 4.0) -> bool:
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            await asyncio.sleep(0.3)
            try:
                now = {q.key for q in (await self.reader.read()).questions}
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

        snap = await self.reader.read()
        q = snap.find(key)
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
        self.tab.test_frame = q.frame
        self.waiter.answer_given()
        entry = {"type": q.type.value, "question": q.text, "answer": values, "searched": searched, "nav": ""}
        self.log.append(entry)
        logging.info("✍️  В%d [%s] «%s» → %s", n, q.type.value, short(q.text), " | ".join(values))

        nav_msg = await self._after_answer(q, snap)
        entry["nav"] = nav_msg
        return ActionResult(
            extracted_content=f"В{n}: ответ поставлен ({' | '.join(values)}). {nav_msg}".strip(),
            long_term_memory=f"Ответил на «{short(q.text, 60)}»: {' | '.join(values)}",
        )

    async def _after_answer(self, q: Question, before: PageSnapshot) -> str:
        """Автопереход или «Далее»: решает код, сравнивая вопросы до и после."""
        key = q.key
        others = {x.key for x in before.questions} - {key}

        qtext = _norm(q.text)

        def advanced(s) -> bool:
            now = {x.key for x in s.questions}
            if q.type in (QuestionType.ORDER, QuestionType.MATCH_DRAG):  # после перетаскивания вопрос «меняет вид» — не признак
                return False
            # ключ вопроса после ответа может измениться (выбранный пункт списка, текст в поле) —
            # если на странице тот же текст вопроса того же типа, вопрос никуда не делся
            if any(_norm(x.text) == qtext and x.type == q.type for x in s.questions):
                return False
            return key not in now and not (others & now)

        snap = await self.reader.read()
        if advanced(snap):
            self.stale = True
            return "Вопрос сменился сам (автопереход)."
        if any(not self.is_answered(x) for x in snap.questions):
            return ""  # на странице есть ещё вопросы — сначала они
        await asyncio.sleep(AUTO_ADVANCE_WAIT)
        snap = await self.reader.read()
        keys = frozenset(x.key for x in snap.questions) | {key}
        if advanced(snap):
            self.stale = True
            return "Вопрос сменился сам (автопереход)."
        navs = snap.active_next_buttons
        if navs:
            return await self._press_nav(snap, keys)
        if snap.final_buttons:
            return f"Все вопросы отвечены, видна финальная кнопка «{snap.final_buttons[0].text}» — {_FINAL_INSTRUCTION}"
        return ("Кнопки «Далее» нет. Если вопрос не сменится — возможно, вопросы ниже: прокрути страницу (scroll), "
                "или нажми нужную кнопку через click.")

    def _unseen(self, snap: PageSnapshot) -> str:
        """Номер вопроса на экране («Вопрос 3 из 10»), если на него ещё не отвечали, иначе ''."""
        c = "" if snap.questions else snap.counter
        return c if c and self.done_counters and c not in self.done_counters else ""

    def _may_press(self, snap: PageSnapshot, text: str) -> bool:
        """Можно ли скрипту нажать «Далее»/«Ответить» самому. Нельзя, если вопрос на странице не распознан:
        сортировка и сопоставление часто оживают на полсекунды позже кнопок, и вопрос ушёл бы без ответа."""
        if snap.questions:
            return True
        return not _ANSWER_BTN_RE.search(text) and not self._unseen(snap)

    async def _press_nav(self, snap: PageSnapshot, keys: frozenset) -> str:
        """Жмёт «Далее»/«Ответить». Если после «Ответить» вопрос закрылся, а новых вопросов нет
        и появилась «Далее» — жмёт и её (до 3 кнопок подряд)."""
        self.waiter.button_pressed()
        pressed = []
        for _ in range(3):
            navs = snap.active_next_buttons
            if not navs:
                break
            b = navs[0]
            if pressed and not self._may_press(snap, b.text):
                return f"Скрипт нажал «{' → '.join(pressed)}» — открывается следующий вопрос."
            self._nav_pressed[keys] = self._nav_pressed.get(keys, 0) + 1
            err = await self._click(b.frame, b.id)
            if err:
                return f"Скрипт не смог нажать «{b.text}» ({err}) — нажми её сам через click."
            pressed.append(b.text)
            self.stale = True
            await self._wait_change(keys)
            snap = await self.reader.read()
            if any(not self.is_answered(x) for x in snap.questions):
                return f"Скрипт нажал «{' → '.join(pressed)}» — открыт следующий вопрос."
            if keys & {x.key for x in snap.questions}:
                break  # вопрос остался на месте — повторно не жмём
            keys = frozenset(x.key for x in snap.questions) | {"nav:" + b.text}
        if snap.final_buttons and not any(not self.is_answered(x) for x in snap.questions):
            return (f"Скрипт нажал «{' → '.join(pressed)}». Все вопросы отвечены, видна финальная кнопка "
                    f"«{snap.final_buttons[0].text}» — {_FINAL_INSTRUCTION}")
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
            opts = await frame.evaluate(_POPUP_JS, ["list", f"p{self.reader.reading_number}_"])
            if opts:
                return opts
        return []

    async def _peek_dropdown(self, q: Question) -> None:
        """Открывает самодельный список, записывает его пункты в вопрос (для подсказки модели) и закрывает."""
        row = q.rows[0]
        if q.key not in self._dd_cache:
            try:
                opts = await self._open_dropdown(q.frame, row)
                if opts and await q.frame.evaluate(_POPUP_JS, ["search", f"f{self.reader.reading_number}_"]):
                    self._dd_search.add(q.key)
                await self.tab.page.keyboard.press("Escape")
                await asyncio.sleep(0.2)
                if opts and await q.frame.evaluate(_ANY_VISIBLE_JS, [o["id"] for o in opts]):
                    await self._click(q.frame, row.id)  # Escape не закрыл — закрываем кликом
            except Exception:
                opts = []
            self._dd_cache[q.key] = [o["text"] for o in opts][:20]
        q.opened_items = self._dd_cache[q.key]
        q.opened_items_are_partial = q.key in self._dd_search

    async def _choose_dropdown(self, q, row, value):
        frame = q.frame
        opts = await self._open_dropdown(frame, row)
        if not opts:
            return "список не открылся."
        i, err = OptionMatcher([o["text"] for o in opts], "пункт").find(value)
        if err:
            # список с поиском показывает только часть пунктов — вписываем ответ в его строку поиска
            find = await frame.evaluate(_POPUP_JS, ["search", f"f{self.reader.reading_number}_"])
            if find:
                await frame.locator(f'[data-qa="{find[0]["id"]}"]').first.fill(value, timeout=2000)
                await asyncio.sleep(0.6)
                found = await frame.evaluate(_POPUP_JS, ["list", f"s{self.reader.reading_number}_"])
                if found:
                    i, err2 = OptionMatcher([o["text"] for o in found], "пункт").find(value)
                    if not err2:
                        opts, err = found, None
        if err:
            await self.tab.page.keyboard.press("Escape")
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
                m = self.tab.page.mouse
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
                snap = await self.reader.read()
                fresh = snap.find(q.key)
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

        self.reader.remember_pairs(left, right)
        await js("mark")   # после первого клика тексты «обрастут» номерами — запоминаем исходные
        for n, (i, j) in enumerate(sorted(plan.items())):
            before = await js("state")
            for side, k in (("l", i), ("r", j)):
                el = await js("find", side, k, f"pair{self.reader.reading_number}_{n}{side}")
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
            find = [q.places_box_id, card, j, len(zones), f"dr{self.reader.reading_number}_{i}_", _ZONE_SEL]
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
