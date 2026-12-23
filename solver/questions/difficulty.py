"""Насколько вопрос сложный: на сложном модели нужно время подумать, на простом это лишние минуты."""
import re

from ..solvers import CipherSolver, MusicSolver
from .question import Question, without_site_number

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
# решается сразу. Размышления — только если и само вычисление непростое (см. _calculation_load).
_TOPIC_RE = re.compile(
    r"процент|\bкор(ень|ня|нем|не|ни)\b|√|степен|дроб|модул\w* числ|треугольн\w*|\bугол\b|\bугл[аыуом]\w*\b|окружн"
    r"|параллел|перпендикул|площад|объ[её]м|периметр|диагонал|радиус|диаметр|медиан|биссектр|трапец|ромб"
    r"|делител|кратн|\bНОД\b|\bНОК\b|[²³π]", re.I)
# Слова, сложные только рядом с числами: «скорость 60 км/ч» — задача, «скоростные способности» — нет
_HARD_WITH_NUMBERS_RE = re.compile(r"скорост|степен|достаточно|следует|логическ|если .{0,80}то", re.I)
# Логическая формула, шестнадцатеричное число: вычисляется по шагам
_LOGIC_RE = re.compile(r"[∧∨⊕↔]|¬\s*[A-Za-zА-Я(]|\b0x[0-9A-F]+\b|\b(?:XOR|NAND|NOR)\b")
# Позиция на доске (шахматы, шашки): решается по картинке, поиск по словам «в этой позиции» ничего не найдёт
_BOARD_RE = re.compile(r"\bход(?:а|ом)?\s+(?:белых|ч[её]рных)\b|\b(?:став\w+|да[её]т|объявля\w+)\s+(?:мат|шах)\b"
                       r"|\bмат\s+в\s+(?:\d|один|два|три)|\bв\s+(?:этой|данной|показанной)\s+позиции", re.I)
_OPERATION = r"[-+×x*/:−÷·⋅]"
_NUMBER = r"\d+(?:[.,]\d+)?"


class QuestionDifficulty:
    """Объясняет, почему вопрос сложный."""

    def __init__(self) -> None:
        self._music = MusicSolver()
        self._cipher = CipherSolver()

    def reason(self, question: Question) -> str | None:
        """Почему нужны размышления, или None для простого вопроса."""
        text = without_site_number(question.text)
        return (self._special_reason(question, text)
                or self._math_reason(text, " ".join(question.option_texts))
                or self._numbers_reason(text))

    def is_logic_formula(self, text: str) -> bool:
        return bool(_LOGIC_RE.search(text))

    def is_board_task(self, question: Question) -> bool:
        has_picture = question.picture.block_id or question.picture.is_attached
        return bool(has_picture and _BOARD_RE.search(question.text))

    def _special_reason(self, question: Question, text: str) -> str | None:
        """Задачи со своим правилом решения."""
        if self._cipher.recognizes(text):
            return "шифр: расшифровать по правилу"
        if self._music.recognizes(text) and not self._music.facts(text):
            return "теория музыки: построить по правилу"
        if self.is_logic_formula(text):
            return "логическая формула: проверить по шагам"
        if self.is_board_task(question):
            return "позиция на доске: проверить ходы по картинке"
        return None

    def _math_reason(self, text: str, options: str) -> str | None:
        """Сложная тема или тяжёлое вычисление."""
        found = _HARD_RE.search(text + " " + options)
        if found:
            return f"сложная задача («{found[0].strip()}»)"
        load = self._calculation_load(text)
        if load:
            return load
        found = _TOPIC_RE.search(text)
        if found and len(re.findall(r"\d+(?:[.,/]\d+)?", text)) >= 3:
            return f"задача по теме «{found[0].strip()}» с несколькими данными"
        found = _HARD_WITH_NUMBERS_RE.search(text)
        if found and re.search(r"\d", text) and not re.fullmatch(r"\D*\d{1,2}\D*", text):
            return f"сложная задача («{found[0].strip()}»)"
        return None

    @staticmethod
    def _numbers_reason(text: str) -> str | None:
        """Задача видна по количеству чисел в условии."""
        numbers = re.findall(_NUMBER, text)
        if (re.search(r"(?:делител|кратн)\w*\s+чисел|\bНО[ДК]\b", text)
                and sum(len(number) > 1 for number in numbers) >= 2):
            return "общий делитель / кратное — считаю по шагам"
        if len(numbers) >= 2 and (len(re.findall(r"\d\s*%", text)) >= 2 or re.search(r"\bКПД\b", text)):
            return "задача на проценты / КПД"
        if (len(text) > 140 and len(numbers) >= 2) or (len(text) > 60 and len(numbers) >= 3):
            return "текстовая задача"
        return None

    @staticmethod
    def _calculation_load(text: str) -> str | None:
        """Насколько тяжело само вычисление: None — в уме за один шаг."""
        without_fractions = re.sub(r"\b\d+/\d+\b", "7", text)   # дробь 3/8 — число, не деление
        if len(re.findall(rf"[\d)]\s*{_OPERATION}\s*(?=[\d(])", without_fractions)) >= 3:
            return "многошаговый расчёт"
        if re.search(r"\d{2,}(?:[.,]\d+)?\s*[×x*/:÷·⋅]\s*\d{2,}", text):
            return "громоздкий расчёт"                                 # 864 ÷ 24, 36 × 25
        if re.search(r"\d{4,}\s*[-+−]\s*\d{3,}|\d{3,}\s*[-+−]\s*\d{4,}", text):
            return "громоздкий расчёт"                                 # 4800 − 2756
        if len(set(re.findall(r"\b\d+/(\d+)\b", text))) > 1:
            return "дроби с разными знаменателями"
        if re.search(r"\d+[.,]\d+\s*[×x*/:÷·⋅]\s*\d+[.,]\d+", text):
            return "действия с десятичными дробями"
        return None
