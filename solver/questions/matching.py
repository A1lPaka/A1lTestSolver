"""Поиск варианта по тексту модели: она пишет «звонит», «M13» или «вариант 3», а на странице чуть иначе."""
import difflib
import logging
import re

from ..text import _norm, _same_answer, clean
from .question import is_picture_name

_ARROW_RE = re.compile(r"\s*(?:→|->|=>|⇒)\s*")
_ARROW_OR_EQUALS_RE = re.compile(r"\s*(?:→|->|=>|⇒|=)\s*")
_CUT_END_RE = re.compile(r"(…|\.\.\.)\s*$")
_PICTURE_NUMBER_RE = re.compile(r"\s*(?:картинка|вариант|изображение|фото|рисунок)?\s*№?\s*(\d+)\s*", re.I)
_SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")


def is_pair(text: str) -> bool:
    """Ответ вида «левое → правое»."""
    return bool(_ARROW_OR_EQUALS_RE.search(text))


def split_pair(text: str) -> list[str]:
    """«левое → правое» на две части. Стрелка важнее знака «=»: в «∇²φ = 0 → Лапласа» он часть уравнения."""
    separator = _ARROW_RE if _ARROW_RE.search(text) else _ARROW_OR_EQUALS_RE
    return separator.split(text, maxsplit=1)


def _flat(text: str) -> str:
    """«M_13», «M13» и «M₁₃» — одно и то же."""
    return re.sub(r"[_{}\s]", "", text.translate(_SUBSCRIPTS))


def _similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


class OptionMatcher:
    """Находит среди текстов на странице тот, который имела в виду модель."""

    # для карточек, мест и строк прощаем опечатку: у вариантов ответа отличие в букве может быть смыслом
    _TYPO_ALLOWED = ("элемент", "место", "строка")

    def __init__(self, texts: list[str], what: str = "вариант") -> None:
        """what — как назвать это модели, если ничего не нашлось: «вариант», «строка», «элемент»."""
        self._texts = texts
        self._cleaned = [clean(text) for text in texts]
        self._what = what

    def find(self, wanted: str) -> tuple[int | None, str | None]:
        """Номер подходящего текста или понятная модели ошибка. Сначала точно (с учётом регистра:
        «звОнит» ≠ «звонИт»), потом мягче. При неоднозначности — ошибка, а не догадка."""
        wanted = clean(wanted)
        if not wanted:
            return None, f"Пустой {self._what}."
        for search in (self._find_by_index_notation, self._find_by_beginning):
            index = search(wanted)
            if index is not None:
                return index, None
        index, error = self._find_by_text(wanted)
        if index is None and error is None:
            index = self._find_with_typo(wanted)
        if index is not None or error is not None:
            return index, error
        return None, f"{self._what.capitalize()} «{wanted}» не найден. Есть: " + self._listing(self._cleaned)

    def find_picture(self, wanted: str) -> tuple[int | None, str | None]:
        """То же для вариантов, среди которых бывают картинки: «3», «№3», «изображение 3» → «Картинка 3»."""
        if self._texts and all(is_picture_name(text) for text in self._texts):
            number = _PICTURE_NUMBER_RE.fullmatch(wanted)
            if number and 1 <= int(number[1]) <= len(self._texts):
                wanted = self._texts[int(number[1]) - 1]
        return self.find(wanted)

    def closest(self, values: list[str], min_ratio: float) -> list[str] | None:
        """Ближайший текст для каждого значения; None, если хоть одно не похоже ни на что."""
        found = [self._closest_one(value, min_ratio) for value in values]
        return None if None in found else found

    def _closest_one(self, value: str, min_ratio: float) -> str | None:
        value = _norm(_CUT_END_RE.sub("", value))
        best, best_ratio = None, 0.0
        for text in self._texts:
            # модель пишет только начало длинного варианта — сравниваем с началом
            ratio = _similarity(value, _norm(text)[:len(value) + 20])
            if ratio > best_ratio:
                best, best_ratio = text, ratio
        return best if best_ratio >= min_ratio else None

    def _find_by_index_notation(self, wanted: str) -> int | None:
        """«M_13» и «M13» от модели, «M₁₃» на странице."""
        if wanted in self._cleaned:
            return None
        if not re.search(r"[₀-₉]", " ".join(self._cleaned)) and not re.search(r"\w_\{?\w", wanted):
            return None
        same = [i for i, text in enumerate(self._cleaned) if _flat(text) == _flat(wanted)]
        return same[0] if len(same) == 1 else None

    def _find_by_beginning(self, wanted: str) -> int | None:
        """Модель скопировала вариант, обрезанный в блоке вопросов («…прав и з…»)."""
        if not _CUT_END_RE.search(wanted) or len(wanted) <= 25:
            return None
        start = _norm(_CUT_END_RE.sub("", wanted))
        same = [i for i, text in enumerate(self._cleaned) if text and _norm(text).startswith(start)]
        return same[0] if len(same) == 1 else None

    def _find_by_text(self, wanted: str) -> tuple[int | None, str | None]:
        """От точного совпадения к мягкому: ё = е, без регистра, целым словом."""
        def without_yo(text: str) -> str:
            return text.replace("ё", "е").replace("Ё", "Е")
        for is_same in (
            lambda text: text == wanted,
            lambda text: without_yo(text) == without_yo(wanted),
            lambda text: _norm(text) == _norm(wanted),
            lambda text: _same_answer(text, wanted),
        ):
            same = [i for i, text in enumerate(self._cleaned) if text and is_same(text)]
            names = [self._cleaned[i] for i in same]
            if len(set(names)) == 1:
                return same[0], None   # на сайте бывают два одинаковых варианта — они равнозначны, берём первый
            if names:
                return None, (f"«{wanted}» подходит сразу к нескольким: {self._listing(names)}"
                              ". Напиши текст точно, с теми же заглавными буквами.")
        return None, None

    def _find_with_typo(self, wanted: str) -> int | None:
        """Опечатка в окончании («Найти производная»): берём похожий, только если он один и числа те же."""
        if self._what not in self._TYPO_ALLOWED or len(wanted) < 8:
            return None
        numbers = re.findall(r"\d+", wanted)
        near = sorted(((_similarity(_norm(wanted), _norm(text)), i) for i, text in enumerate(self._cleaned)
                       if text and re.findall(r"\d+", text) == numbers), reverse=True)
        if not near or near[0][0] < 0.88 or (len(near) > 1 and near[0][0] - near[1][0] < 0.08):
            return None
        index = near[0][1]
        logging.info("🎯 «%s» — опечатка, беру «%s».", wanted, self._cleaned[index])
        return index

    @staticmethod
    def _listing(texts: list[str]) -> str:
        return " | ".join(f"«{text}»" for text in texts if text)
