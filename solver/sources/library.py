"""Справочный текст: конспекты и текст произведения, разбитые на отрывки."""
import html
import math
import re
from dataclasses import dataclass

from ..run.settings import Settings
from ..text import _stems

_OVERLAP = 120       # столько символов повторяется в соседних отрывках: ответ не должен разрезаться между ними
_MIN_CHOSEN = 40     # знаков: короче — пустая вкладка, а не конспект
_MIN_SCORE = 6.0     # отрывок слабее этого — случайное совпадение
_JUNK_RE = re.compile(r"общественное достояние|ГК РФ|VIAF|GND:|ЭнциклопедииВикипроекты|Викитека|"
                      r"Wikisource|Источник: http|cookie|Все права защищены|©", re.I)


@dataclass(frozen=True)
class Passage:
    """Отрывок и основы его слов."""
    text: str
    stems: set[str]

    def is_like(self, stems: set[str]) -> bool:
        """Почти тот же текст: больше половины слов общие."""
        return len(self.stems & stems) / (len(self.stems | stems) or 1) > 0.5


class ReferenceLibrary:
    """Хранит тексты и находит отрывки по словам вопроса (TF-IDF: редкое слово важнее частого)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.sources: list[str] = []   # откуда взяты тексты
        self._texts: list[str] = []
        self._passages: list[Passage] = []
        self._counts: dict[str, int] = {}   # основа слова → в скольких отрывках она есть
        self._size = 0

    @property
    def is_empty(self) -> bool:
        return not self._passages

    def knows(self, stem: str) -> bool:
        """Есть ли такое слово (его основа) хоть в одном тексте."""
        return stem in self._counts

    # --- добавить текст ---
    def add(self, source: str, text: str, is_chosen: bool = False) -> bool:
        """Добавляет текст. False — если это тот же текст, что уже есть (другая редакция того же произведения).
        is_chosen — конспект выбрал человек: лекции по одному шаблону похожи, поэтому лишняя только точная копия."""
        text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", html.unescape(text or "")).strip()
        if len(text) < (_MIN_CHOSEN if is_chosen else 300) or self._size >= self._settings.library_max_chars:
            return False
        text = text[: self._settings.library_max_chars - self._size]
        pieces = [piece for piece in self._split(text) if not _JUNK_RE.search(piece)]   # лицензия, ссылки, навигация
        if not pieces or (text in self._texts if is_chosen else self._is_known(pieces)):
            return False
        self._size += len(text)
        self.sources.append(source)
        self._texts.append(text)
        for piece in pieces:
            self._add_passage(piece)
        return True

    def _split(self, text: str) -> list[str]:
        """Делит текст на отрывки по границам предложений."""
        pieces, current = [], ""
        for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text):
            if len(current) + len(sentence) > self._settings.passage_chars and current:
                pieces.append(current)
                current = current[-_OVERLAP:]
            current = (current + " " + sentence).strip()
        return pieces + [current] if current else pieces

    def _is_known(self, pieces: list[str]) -> bool:
        """Тот же текст уже есть (вкладка-конспект и Викитека): сверяем несколько отрывков из первой половины."""
        if self.is_empty:
            return False
        start = len(pieces) // 4
        sample = [set(_stems(piece)) for piece in pieces[start: start + 6]]
        known = sum(any(passage.is_like(stems) for passage in self._passages) for stems in sample)
        return bool(sample) and known >= len(sample) * 0.5

    def _add_passage(self, text: str) -> None:
        stems = set(_stems(text))
        if len(stems) < 5:
            return
        self._passages.append(Passage(text, stems))
        for stem in stems:
            self._counts[stem] = self._counts.get(stem, 0) + 1

    def parts(self, size: int, limit: int) -> list[str]:
        """Все тексты подряд, частями не длиннее size, без разреза посреди предложения. Длиннее limit — пусто."""
        sentences = [sentence for text in self._texts for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text)
                     if sentence.strip() and not _JUNK_RE.search(sentence)]
        if sum(map(len, sentences)) > limit:
            return []
        parts = [""]
        for sentence in sentences:
            for piece in (sentence[i:i + size] for i in range(0, len(sentence), size)):
                if parts[-1] and len(parts[-1]) + len(piece) >= size:
                    parts.append("")
                parts[-1] = f"{parts[-1]}\n{piece}".strip()
        return [part for part in parts if part]

    # --- найти отрывки ---
    def find(self, question: str, extra: str = "", count: int = 0) -> list[str]:
        """Отрывки по вопросу, лучшие первыми. extra — слова вариантов, они весят вдвое меньше слов вопроса.
        count — сколько отрывков нужно, 0 — как в настройках."""
        asked = set(_stems(question))
        offered = set(_stems(extra)) - asked
        if not (asked or offered) or self.is_empty:
            return []
        rare = self._rare(asked, offered)
        scored = [(self._score(passage, asked, offered), passage) for passage in self._passages
                  if (passage.stems & (asked | offered) & rare) or len(passage.stems & asked) >= 3]
        scored.sort(key=lambda pair: -pair[0])
        return self._pick(scored, count or self._settings.passages_per_question)

    def _rare(self, asked: set[str], offered: set[str]) -> set[str]:
        """Опорные слова: отрывок берётся, только если в нём есть РЕДКИЕ слова из вопроса (не только «Герасим»).
        Редкое слово варианта тоже опора: «Как звали отца Дарёнки?» → «семья Григория Потопаева»."""
        total = len(self._passages)
        rare = {stem for stem in asked | offered if 0 < self._counts.get(stem, 0) <= max(3, total * 0.08)}
        # «Действие происходит в:» — в вопросе нет опорных слов, ищем по вариантам («Москве»)
        return rare or {stem for stem in offered if self._counts.get(stem, 0) <= total * 0.2}

    def _score(self, passage: Passage, asked: set[str], offered: set[str]) -> float:
        return (2 * sum(self._weight(stem) for stem in asked & passage.stems)
                + sum(self._weight(stem) for stem in offered & passage.stems))

    def _weight(self, stem: str) -> float:
        return math.log((len(self._passages) + 1) / (self._counts.get(stem, 0) + 0.5))

    @staticmethod
    def _pick(scored: list[tuple[float, Passage]], limit: int) -> list[str]:
        """Лучшие отрывки, без почти одинаковых и без заметно более слабых."""
        picked: list[Passage] = []
        for score, passage in scored:
            if len(picked) >= limit or score < max(_MIN_SCORE, scored[0][0] * 0.6):
                break
            if not any(passage.is_like(other.stems) for other in picked):
                picked.append(passage)
        return [passage.text for passage in picked]
