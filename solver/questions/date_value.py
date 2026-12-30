"""Дата для поля-календаря: такое поле принимает только запись вида 1789-07-14, а пишут её по-разному."""
import re
from datetime import date

_MONTHS = (("янв", "jan"), ("фев", "feb"), ("мар", "mar"), ("апр", "apr"), ("ма", "may"), ("июн", "jun"), ("июл", "jul"),
           ("авг", "aug"), ("сен", "sep"), ("окт", "oct"), ("ноя", "nov"), ("дек", "dec"))
_YEAR_FIRST_RE = re.compile(r"(\d{4})[-./](\d{1,2})(?:[-./](\d{1,2}))?")
_DAY_FIRST_RE = re.compile(r"(?:(\d{1,2})[-./])?(\d{1,2})[-./](\d{3,4})")
_NAMED_RE = re.compile(r"(?:(\d{1,2})(?:-?го)?\s+)?([а-яa-z]{3,})\s*(?:(\d{1,2})\s*,\s*)?(\d{3,4})", re.I)
_TIME_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:.]([0-5]\d)(?!\d)")
_EXAMPLES = {"date": "день, месяц и год, например 14.07.1789", "month": "месяц и год, например 07.1789",
             "time": "время, например 09:30", "datetime-local": "дата и время, например 14.07.1789 09:30"}


def date_example(kind: str) -> str:
    """Что нужно такому полю, словами."""
    return _EXAMPLES[kind]


def date_value(kind: str, text: str) -> str:
    """kind — вид поля на странице. Возвращает запись, которую поле примет; не вышло — ValueError с объяснением."""
    if kind == "time":
        return _time(kind, text)
    year, month, day = _date(kind, text)
    if kind == "month":
        return f"{year:04}-{month:02}"
    value = _checked(year, month, day, text)
    return f"{value}T{_time(kind, text[text.find(str(year)) + 4:])}" if kind == "datetime-local" else value


def _time(kind: str, text: str) -> str:
    found = _TIME_RE.search(text)
    if not found:
        raise ValueError(f"в «{text}» нет времени. Полю нужно {date_example(kind)}.")
    return f"{int(found[1]):02}:{found[2]}"


def _date(kind: str, text: str) -> tuple[int, int, int]:
    """Год, месяц и день; день 0 — не назван."""
    if found := _YEAR_FIRST_RE.search(text):
        year, month, day = found[1], int(found[2]), found[3]
    elif found := _DAY_FIRST_RE.search(text):
        day, month, year = found[1], int(found[2]), found[3]
    elif found := _NAMED_RE.search(text):
        day, month, year = found[1] or found[3], _month(found[2]), found[4]
    else:
        raise ValueError(f"«{text}» — это не полная дата. Полю нужно: {date_example(kind)}.")
    if not 1 <= month <= 12 or kind != "month" and not day:
        raise ValueError(f"в «{text}» не хватает дня или месяца. Полю нужно: {date_example(kind)}.")
    return int(year), month, int(day or 0)


def _month(word: str) -> int:
    return next((number for number, starts in enumerate(_MONTHS, 1) if word.lower().startswith(starts)), 0)


def _checked(year: int, month: int, day: int, text: str) -> str:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        raise ValueError(f"даты «{text}» не бывает.") from None
