"""Модель: размышления, проверка её ответов, создание агента и выгрузка из памяти."""
import logging
import re

# Нужен browser-use 0.x (проверено на 0.13.14). В 1.0 убраны BrowserProfile и ChatOllama:
#   pip install "browser-use<1"
from browser_use import Agent, Browser, BrowserProfile, ChatOllama
from browser_use.browser.events import SwitchTabEvent
from browser_use.llm.messages import ContentPartImageParam, ContentPartTextParam, ImageURL, UserMessage

from .actions import build_tools
from .config import (
    LLM_TIMEOUT, LLM_TIMEOUT_THINK, LOG_THINKING_CHARS, MAX_SEARCHES_PER_TEST, MAX_SHOWN_QUESTIONS, MODEL,
    NUM_CTX, NUM_PREDICT, NUM_PREDICT_THINK, PERSONA, SEARCH_ENABLED, THINK, VERIFY_BY_SEARCH, VISION_ON_DEMAND,
)
from .driver import DRIVER
from .notes import _LIT_ANALYSIS_RE
from .questions import OptionMatcher, QuestionType, without_site_number
from .search import SEARCH_STATE
from .solvers import MatrixSolver
from .state import LAST_ACTION
from .text import _is_nav_text, _norm, _same_answer, clean

_NEXT_STEP_RE = re.compile(r"\s*(следующ\w* шаг|далее нужно|теперь нужно)\s*[-—:–]?[^.\n]*\.?", re.I)


def _msg_text(m) -> str:
    c = getattr(m, "content", "")
    if isinstance(c, str):
        return c
    return " ".join(getattr(p, "text", "") or "" for p in (c or []))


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
        if MatrixSolver().facts(q.text) and not re.search(r"\bкак(?:им)?\b|способ|метод|помощ", q.text, re.I):
            if len(real) == 1:
                return False, "определитель и миноры уже посчитал скрипт"
            continue
        if q.picture.holds_question or q.picture.holds_codes or q.picture.was_read:
            return True, f"В{n} — условие на картинке: прочитать и решить по шагам"
    if ("Результаты поиска" not in recent and VERIFY_BY_SEARCH and SEARCH_ENABLED
            and SEARCH_STATE["since_answer"] == 0 and SEARCH_STATE["total"] < MAX_SEARCHES_PER_TEST
            and any(DRIVER.verify_query(n) for n, _ in real)):
        # скрипт всё равно заменит ответ поиском — размышлять до поиска бесполезно (лишние 5–50 сек)
        return False, "сначала поиск в интернете, размышления — после него"
    for n, q in real:
        if DRIVER.rules.asks_exception(q) and q.is_choice:
            # «В каком варианте ошибка / что лишнее / кроме…» — без размышлений модель пробегает глазами и
            # пишет «все верны»; с размышлениями проверяет каждый вариант по отдельности
            return True, f"В{n} — найти ошибку / лишнее: проверить каждый вариант"
    if "Результаты поиска" in recent:
        if any(_LIT_ANALYSIS_RE.search(q.text) for _, q in real):
            return True, "смысловой вопрос — сверяю найденное с вариантами"
        if any(q.type is QuestionType.MULTI for _, q in real):
            return True, "несколько верных — сверяю каждый вариант с найденным"
        return False, "ответ берётся из найденного в интернете"
    if all(DRIVER.in_notes(q) or (DRIVER.notes_whole and q.type in (QuestionType.ORDER, QuestionType.MATCH_DRAG)) for _, q in real):
        # найти место в конспекте модель может и сразу; думать — где надо сопоставить даты, посчитать, проверить варианты
        if any(q.type in (QuestionType.ORDER, QuestionType.MULTI, QuestionType.MATCH_DRAG) or re.search(r"\d", without_site_number(q.text)) for _, q in real):
            return True, "собираю ответ по конспекту"
        return False, "ответ есть в конспекте"
    for n, q in real:
        why = DRIVER.rules.difficulty.reason(q)
        if why:
            return True, f"В{n} — {why}"
    for n, q in real:
        if _LIT_ANALYSIS_RE.search(q.text):
            return True, f"В{n} — анализ текста (смысл / приём)"
    calc = sum(1 for _, q in real if DRIVER.rules.is_calculation(q))
    if calc >= 2:
        # несколько задач за один ответ: без размышлений модель путается в арифметике (240/12 → «24»)
        return True, f"{calc} расчёта(ов) на шаге — считаю по шагам"
    if calc:
        return False, "простой расчёт — справится без размышлений"
    return False, "вопрос на знание — при сомнении сработает поиск"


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
        if q.type is not QuestionType.TEXT or len(q.fields) != 1 or q.key in DRIVER.click_hint:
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
                 and all(DRIVER.rules.difficulty.is_board_task(q) for q in DRIVER.shown))   # проверено на qwen: мат и ходы считает верно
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
            if DRIVER.shown[p.question - 1].type not in (QuestionType.SINGLE, QuestionType.TEXT, QuestionType.SELECT):
                continue
            if clean(p.values[0]) == clean(d):
                continue
            if clean(p.values[0]).startswith(clean(d)):
                continue   # в memory ответ обрезан (кавычка, многоточие) — полный вариант в answer вернее
            q = DRIVER.shown[p.question - 1]
            old = {clean(str(v)) for k, vals in DRIVER.answered.items() if k != q.key for v in vals}
            if clean(d) in old and clean(p.values[0]) not in old:
                logging.info("В memory осталась запись прошлого вопроса («%s») — беру ответ из answer: «%s».", d, p.values[0])
                continue
            if q.type is QuestionType.SINGLE and q.options:
                texts = q.option_texts
                if any(clean(p.values[0]) == clean(t) for t in texts):
                    continue   # в answer точный вариант — это окончательный выбор (в memory бывают черновые колебания)
                if not OptionMatcher(texts).closest([d], 0.75):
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
        await DRIVER.tab.attach(ws_url, test_target_id)
    except Exception as e:
        logging.warning("Распознавание вопросов недоступно (%s) — агент будет отвечать кликами.", e)
        await DRIVER.tab.close()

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
        await DRIVER.tab.close()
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
