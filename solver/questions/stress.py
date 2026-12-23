"""Вопросы на ударение: варианты отличаются только заглавной буквой («звОнит» / «звонИт»)."""
import re

from .question import Question, QuestionType

_ACCENT = "\u0301"
_VOWELS = "аеёиоуыэюяaeiouy"
_STRESSED_WORD_RE = re.compile(r"[а-яё][АЕЁИОУЫЭЮЯ]")   # заглавная гласная внутри слова = ударение


class StressQuestion:
    """Вопрос, где нужно выбрать верное ударение."""

    def __init__(self, question: Question) -> None:
        self._options = question.option_texts
        self._stressed = [text for text in self._options if _STRESSED_WORD_RE.search(text)]
        self.has_stressed_options = bool(self._stressed)
        self.is_about_stress = question.type is QuestionType.SINGLE and len(self._stressed) >= 2

    @property
    def search_query(self) -> str:
        return f"ударение в слове {min(self._stressed, key=len).lower()}"

    def confirmed_option(self, text: str) -> str | None:
        """Какой вариант подтверждает текст выдачи (кварта́л, квартАл, свёкла)."""
        words: dict[str, dict[int, str]] = {}
        for option in self._options:
            place = self._capital_vowel(option.strip())
            if place is not None:
                words.setdefault(self._plain(option.strip()), {})[place] = option
        if len(words) != 1:
            return None
        word, variants = next(iter(words.items()))
        votes = dict.fromkeys(variants, 0)
        for found in re.findall(r"[А-Яа-яЁё\u0301]+", text):
            place = self._stress_place(found) if self._plain(found.replace(_ACCENT, "")) == word else None
            if place in votes:
                votes[place] += 1
        ranked = sorted(votes.items(), key=lambda item: -item[1])
        if ranked[0][1] >= 1 and (len(ranked) == 1 or ranked[0][1] >= 2 * ranked[1][1]):
            return variants[ranked[0][0]]
        return None

    @staticmethod
    def _plain(word: str) -> str:
        return word.lower().replace("ё", "е")

    @staticmethod
    def _capital_vowel(word: str) -> int | None:
        """«квартАл» → 5: место ударной гласной."""
        return next((i for i, letter in enumerate(word) if i and letter.isupper() and letter.lower() in _VOWELS), None)

    def _stress_place(self, word: str) -> int | None:
        """Ударение в слове из выдачи: значок над буквой, заглавная гласная или буква ё."""
        if _ACCENT in word:
            return word.index(_ACCENT) - 1
        capital = self._capital_vowel(word)
        if capital is not None and sum(letter.isupper() for letter in word[1:]) == 1:
            return capital
        return word.lower().index("ё") if "ё" in word.lower() else None
