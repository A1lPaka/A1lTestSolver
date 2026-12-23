"""Шифр сдвига (Цезаря)."""
import re

from .base import FactSolver

# Расшифровать / зашифровать слово, собрать анаграмму: ответ получается по правилу, в интернете его нет.
# «Кто придумал шифр Цезаря?», «Расшифруйте аббревиатуру ООН» — вопросы на знание, сюда не входят.
_CIPHER_TASK_RE = re.compile(
    r"(?=.*(?:(?:рас|за|де)шифр(?:уй|ова[тн])|закодирова|раскодир|декодир))"
    r"(?=.*(?:цезар|виженер|атбаш|сдвиг|сдвинут|ключ|алфавит|номер\w*\s+букв|шифр(?:ом|а|е)\b))"
    r"(?!.*(?:аббревиатур|сокращени))|анаграмм\w*.*[А-ЯЁA-Z]{4}|[А-ЯЁA-Z]{4}.*анаграмм", re.I | re.S)
_CAPS_WORD_RE = re.compile(r"(?<![А-ЯЁA-Zа-яёa-z])(?:[А-ЯЁ]{3,}|[A-Z]{3,})(?![А-ЯЁA-Zа-яёa-z])")
_RUSSIAN = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
_LATIN = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class CipherSolver(FactSolver):
    """Модели плохо отсчитывают буквы, скрипт — безошибочно. Сдвигает зашифрованное слово по алфавиту;
    что из этого ответ, решает модель."""

    intro = "🔤 "

    def recognizes(self, text: str) -> bool:
        return bool(_CIPHER_TASK_RE.search(text) and _CAPS_WORD_RE.search(text))

    def facts(self, text: str) -> str:
        if not self._is_shift_cipher(text):
            return ""
        word = _CAPS_WORD_RE.findall(text)[-1]
        alphabet = self._alphabet(word, text)
        shift = self._known_shift(text)
        if 0 < shift < len(alphabet):
            return (f"Скрипт сдвинул «{word}» по алфавиту: на {shift} назад — {self._move(word, alphabet, -shift)}; "
                    f"на {shift} вперёд — {self._move(word, alphabet, shift)}. "
                    "Буквы посчитаны точно, не пересчитывай: если шифровали сдвигом вперёд, расшифровка — назад, и наоборот.")
        return (f"Скрипт сдвинул «{word}» по алфавиту назад (буквы посчитаны точно, найди осмысленное слово): "
                + "; ".join(f"{k} — {self._move(word, alphabet, -k)}" for k in range(1, len(alphabet))))

    def _is_shift_cipher(self, text: str) -> bool:
        """Виженер тоже говорит о сдвиге, но там он у каждой буквы свой."""
        return (self.recognizes(text) and bool(re.search(r"цезар|сдвиг|сдвинут", text, re.I))
                and not re.search(r"виженер", text, re.I))

    @staticmethod
    def _alphabet(word: str, text: str) -> str:
        if not re.match(r"[А-ЯЁ]", word):
            return _LATIN
        without_yo = re.search(r"\b32\b|без\s+(?:буквы\s+)?[«\"]?ё", text, re.I)
        return _RUSSIAN.replace("Ё", "") if without_yo and "Ё" not in word else _RUSSIAN

    @staticmethod
    def _known_shift(text: str) -> int:
        """На сколько букв сдвигали; 0 — в вопросе не сказано."""
        found = (re.search(r"(?:сдви\w+)\D{0,40}?(\d{1,2})\b", text, re.I)
                 or re.search(r"\b(\d{1,2})\s+(?:букв|позици)\w*\s+(?:впер|наз|влев|вправ)", text, re.I))
        return int(found[1]) if found else 0

    @staticmethod
    def _move(word: str, alphabet: str, shift: int) -> str:
        return "".join(alphabet[(alphabet.index(letter) + shift) % len(alphabet)] for letter in word)
