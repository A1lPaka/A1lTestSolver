"""Теория музыки: тональности, аккорды и интервалы."""
import re

from .base import FactSolver

# Построить гамму / аккорд / интервал: выводится по правилу, а поиск приносит общие статьи.
# «Кто ввёл понятие тональности?» сюда не входит — это знание.
_MUSIC_RE = re.compile(
    r"(?i)^(?!.*\b(?:кто|когда|в каком году)\b)(?=.*(?:"
    r"(?:параллельн|одноим[её]нн|тональност|гамм[аыеу]\b|трезвучи|септаккорд|аккорд)[^?]*(?:мажор|минор|бемол|диез|\bот\s+(?:до|ре|ми|фа|соль|ля|си)\b)"
    r"|(?:мажор|минор)[^?]*(?:параллельн|тональност|трезвучи|аккорд|ключев)"
    r"|(?:сколько|какой)\b[^?]*(?:полутон|знак\w* при ключе|ключев\w+ знак)))", re.S)
_KEY_RE = re.compile(r"\b(до|ре|ми|фа|соль|ля|си)(?:[- ]?(бемоль|диез))?[- ]?(мажор|минор)")
_FIFTHS = ("фа", "до", "соль", "ре", "ля", "ми", "си")   # квинтовый круг: «до» — номер 0, «фа» — минус 1
_ALTERATIONS = {0: "", 1: "-диез", -1: "-бемоль", 2: "-дубль-диез", -2: "-дубль-бемоль"}
_INTERVALS = ("полутонов в интервалах: м. секунда 1, б. секунда 2, м. терция 3, б. терция 4, ч. кварта 5, тритон 6, "
              "ч. квинта 7, м. секста 8, б. секста 9, м. септима 10, б. септима 11, октава 12")


class MusicSolver(FactSolver):
    """Рассказывает о тональности из вопроса. Нота — это её номер на квинтовом круге: шаг вправо — квинта вверх."""

    intro = "🎵 "

    def recognizes(self, text: str) -> bool:
        return bool(_MUSIC_RE.search(text))

    def facts(self, text: str) -> str:
        if not self.recognizes(text):
            return ""
        keys = dict.fromkeys(_KEY_RE.findall(text.lower()))   # каждую тональность один раз, по порядку
        found = [self._describe_key(*key) for key in keys]
        if re.search(r"полутон|интервал", text, re.I):
            found.append(_INTERVALS)
        return "Скрипт рассчитал точно: " + ". ".join(found) + "." if found else ""

    def _describe_key(self, note: str, alteration: str, mode: str) -> str:
        tonic = _FIFTHS.index(note) - 1 + {"бемоль": -7, "диез": 7}.get(alteration, 0)
        major = mode == "мажор"
        signs = tonic if major else tonic - 3
        third = tonic + 4 if major else tonic - 3
        parallel = self._name(tonic + 3) + " минор" if major else self._name(tonic - 3) + " мажор"
        kind = " диез." if signs > 0 else " бемол." if signs < 0 else ""
        triad = ", ".join(map(self._name, (tonic, third, tonic + 1)))
        seventh_chord = ", ".join(map(self._name, (tonic + 1, tonic + 5, tonic + 2, tonic - 1)))
        return (f"{self._name(tonic)} {mode}: знаков при ключе — {abs(signs)}{kind}; "
                f"параллельная тональность — {parallel}; "
                f"одноимённая — {self._name(tonic)} {'минор' if major else 'мажор'}; тоническое трезвучие — {triad}; "
                f"доминантсептаккорд — {seventh_chord}")

    @staticmethod
    def _name(position: int) -> str:
        """Номер на квинтовом круге → «ми-бемоль»."""
        alteration, note = divmod(position + 1, 7)
        return _FIFTHS[note] + _ALTERATIONS.get(alteration, "?")
