"""Вопросы теста: типы, правила распознавания, разбор текста и выбор варианта."""
import logging
import re

from .solvers import _MUSIC_RE, _is_cipher_task, _music_facts
from .text import _REF_STOP, _norm, _norm_ru, _same_answer, _stems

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
_SCORE_RE = re.compile(
    r"\d{1,3}(?:[.,]\d{1,2})?\s*%|\d+\s*балл\w*(?:\s*из\s*\d+)?|(?:правильных|верных)\s+ответов\s*:?\s*\d+(?:\s*из\s*\d+)?"
    r"|(?:правильно|верно)\s*:?\s*\d+\s*(?:из|/)\s*\d+|\d+\s*из\s*\d+\s*(?:правильн|верн|балл)\w*|оценка\s*:?\s*[1-5]\b", re.I)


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


# Логическая формула, шестнадцатеричное число: вычисляется по шагам
_LOGIC_RE = re.compile(r"[∧∨⊕↔]|¬\s*[A-Za-zА-Я(]|\b0x[0-9A-F]+\b|\b(?:XOR|NAND|NOR)\b")

# Позиция на доске (шахматы, шашки): решается по картинке, поиск по словам «в этой позиции» ничего не найдёт
_BOARD_RE = re.compile(r"\bход(?:а|ом)?\s+(?:белых|ч[её]рных)\b|\b(?:став\w+|да[её]т|объявля\w+)\s+(?:мат|шах)\b"
                       r"|\bмат\s+в\s+(?:\d|один|два|три)|\bв\s+(?:этой|данной|показанной)\s+позиции", re.I)


def _is_board_task(q: dict) -> bool:
    return bool((q.get("qimg") or q.get("qshot")) and _BOARD_RE.search(q["text"]))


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
