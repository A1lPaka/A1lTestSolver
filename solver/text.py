"""Сравнение текстов: общее для вопросов, конспектов, поиска и модели."""
import re


def short(text: str, limit: int = 90) -> str:
    """Начало длинного текста: для лога, отчёта и сообщений модели."""
    text = (text or "").lstrip("…").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def clean(text: str) -> str:
    """Без лишних пробелов и кавычек по краям; регистр сохраняется."""
    return " ".join((text or "").split()).strip(" '\"«»“”")


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace("ё", "е").split())


# Граница «слова» для чисел и дробей: «6,15» не совпадёт с «16,15», «8» — с «48», «5» — с «5/6»
_EDGE = r"[\w,./]"


_REF_STOP = {"котор", "когда", "чтобы", "такой", "этого", "этому", "этой", "только", "очень", "потом", "сказа",
             "говор", "тольк", "всего", "своей", "своих", "перед", "после", "между", "через", "более", "можно",
             "нужно", "какой", "какие", "каких", "каком", "какая", "почем", "зачем", "назов", "выбер", "укажи",
             "ответ", "вопро", "верны", "прави", "дейст", "проис", "произ", "автор", "герой", "героя", "геро",
             "главн", "текст", "повес", "расск", "сказк", "роман", "глава", "назва", "описа", "испол", "фразе",
             "предл", "слова", "являе", "какую", "какое", "каким", "каков", "чтобы", "этому", "почем"}


def _stems(text: str) -> list[str]:
    return [w[:5] for w in re.findall(r"[а-яёa-z]{4,}", text.lower().replace("ё", "е")) if w[:5] not in _REF_STOP]


def _norm_ru(s: str) -> str:
    return " ".join(re.sub(r"[^а-яёa-z0-9 ]", " ", (s or "").lower().replace("ё", "е")).split())


def _same_answer(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    for x, y in ((a, b), (b, a)):
        if re.search(rf"(?<!{_EDGE}){re.escape(x)}(?!{_EDGE})", y):
            return True
    return False


_CAPTCHA_RE = re.compile(r"captcha|unusual traffic|не робот|подозрительн\w+ трафик|are you a robot", re.I)


def _looks_relevant(query: str, text: str) -> bool:
    """Хотя бы одно значимое слово запроса (по основе из 5 букв) есть в выдаче."""
    low = text.lower()
    stems = {w[:5] for w in re.findall(r"\w{5,}", query.lower())}
    return not stems or any(s in low for s in stems)


_NAV_WORDS = ("далее", "подтверд", "начать", "отправ", "следующ", "продолж", "ответить", "заверш", "результат")


def _is_nav_text(text: str) -> bool:
    t = _norm(text)
    return any(t.startswith(w) for w in _NAV_WORDS)
