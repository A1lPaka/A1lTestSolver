"""Системы линейных уравнений."""
import re
from fractions import Fraction

from .base import FactSolver
from .matrix import Matrix

# «x₁», «x_1», «x», русские «х» и «у» → один вид
_ONE_SPELLING = str.maketrans("₀₁₂₃₄₅₆₇₈₉−–хуХУXYZ", "0123456789--xyxyxyz")
_VARIABLE = r"(?<![A-Za-zА-Яа-яё_])(?:x_?\d|[xyz])(?![A-Za-zА-Яа-яё_\d²³^(])"
_NUMBER = r"\d+(?:[.,]\d+)?(?:/\d+)?"
_TERM = rf"(?:{_NUMBER})?\s*[·*]?\s*{_VARIABLE}"
_EQUATION_RE = re.compile(
    rf"[-+]?\s*{_TERM}(?:\s*[-+]\s*{_TERM})*\s*=\s*([-+]?\s*{_NUMBER})(?!\d|\s*[·*/]|[xyz])")
_TERM_PARTS_RE = re.compile(rf"([-+]?)\s*({_NUMBER})?\s*[·*]?\s*({_VARIABLE})")
_BETWEEN_RE = re.compile(r"[\s;,.|\\{}\[\]]*(?:и\s+)?")
# «тогда x₂ = …» — это вопрос, а «x² + y = 3» — уравнение, которое разобрать не вышло
_MISSED_EQUATION_RE = re.compile(rf"{_VARIABLE}[^=;{{}}]{{0,25}}=(?!\s*(?:[….?_]|$))")
# «Решите систему и найдите y»: спрашивают ровно одно неизвестное
_ONE_UNKNOWN_RE = re.compile(
    rf"\W*(?:(?:решите|дана|для)\s+систем\w+(?:\s+(?:линейных\s+)?уравнений)?\W*(?:и\s+)?)?"
    rf"(?:найдите|чему\s+равн\w+|вычислите|укажите|тогда)?\s*(?:значение\s+)?({_VARIABLE})\s*=?\W*", re.I)

_Rows = list[list[Fraction]]


def _rank(rows: _Rows) -> int:
    """Ранг матрицы методом Гаусса."""
    rows, rank = [list(row) for row in rows], 0
    for column in range(len(rows[0])):
        pivot = next((i for i in range(rank, len(rows)) if rows[i][column]), None)
        if pivot is None:
            continue
        rows[rank], rows[pivot] = rows[pivot], rows[rank]
        for i in range(rank + 1, len(rows)):
            factor = rows[i][column] / rows[rank][column]
            rows[i] = [value - factor * top for value, top in zip(rows[i], rows[rank])]
        rank += 1
    return rank


class LinearSystem:
    """Система линейных уравнений с точными коэффициентами."""

    def __init__(self, names: list[str], rows: _Rows, right: list[Fraction]) -> None:
        self.names = names
        self.rows = rows
        self._right = right

    @classmethod
    def parse(cls, text: str) -> "LinearSystem | None":
        """None — системы нет или хоть одно уравнение прочиталось не целиком: неполную считать нельзя."""
        text = text.translate(_ONE_SPELLING).replace("&", " ")
        found = list(_EQUATION_RE.finditer(text))
        if not 2 <= len(found) <= 4 or not cls._is_whole(text, found):
            return None
        try:
            left = [cls._coefficients(match[0].split("=")[0]) for match in found]
            right = [cls._number(match[1]) for match in found]
        except (ValueError, ZeroDivisionError):
            return None
        names = cls._names(left)
        return cls(names, [[row.get(name, Fraction(0)) for name in names] for row in left], right)

    @staticmethod
    def _is_whole(text: str, found: list[re.Match]) -> bool:
        """Уравнения идут подряд, и вокруг них не осталось непрочитанных кусков."""
        if not all(_BETWEEN_RE.fullmatch(text[a.end():b.start()]) for a, b in zip(found, found[1:])):
            return False
        first = found[0]
        start = first.end() - len(first[0].lstrip())
        before, after = text[:start], text[found[-1].end():].lstrip()
        if before[-1:].isalnum() or re.search(r"[-+·*/^=)]$", before.rstrip()) or re.match(r"[-+·*/^]", after):
            return False
        if text[start] in "+-" and re.search(r"[\dA-Za-z²³)]$", before.rstrip()):
            return False   # «x² + y = 3»: взялся только хвост уравнения
        return not _MISSED_EQUATION_RE.search(_EQUATION_RE.sub(" ", text))

    @staticmethod
    def _number(text: str) -> Fraction:
        return Fraction(text.replace(" ", "").replace(",", "."))

    @classmethod
    def _coefficients(cls, left: str) -> dict[str, Fraction]:
        row: dict[str, Fraction] = {}
        for sign, number, name in _TERM_PARTS_RE.findall(left):
            name = name.replace("_", "")
            row[name] = row.get(name, Fraction(0)) + (-1 if sign == "-" else 1) * cls._number(number or "1")
        return row

    @staticmethod
    def _names(rows: list[dict[str, Fraction]]) -> list[str]:
        names = sorted({name for row in rows for name in row})
        if all(len(name) > 1 for name in names):
            return [f"x{i}" for i in range(1, max(int(name[1:]) for name in names) + 1)]   # x2 может не встретиться
        return names

    @property
    def is_square(self) -> bool:
        return len(self.rows) == len(self.names)

    def determinant(self) -> Fraction:
        return Matrix(self.rows).determinant()

    def cramer_determinants(self) -> list[Fraction]:
        """|A1|, |A2|, …: столбец с этим номером заменён свободными членами."""
        return [Matrix([row[:j] + [value] + row[j + 1:] for row, value in zip(self.rows, self._right)]).determinant()
                for j in range(len(self.names))]

    def solution(self) -> list[Fraction] | None:
        """Единственное решение квадратной системы или None."""
        main = self.determinant() if self.is_square else 0
        return [value / main for value in self.cramer_determinants()] if main else None

    def count_solutions(self) -> str:
        rank = _rank(self.rows)
        if _rank([[*row, value] for row, value in zip(self.rows, self._right)]) > rank:
            return "решений нет"
        if rank == len(self.names):
            return "решение единственное"
        return "решений бесконечно много; вариант с числами проверь подстановкой во все уравнения"


class LinearSystemSolver(FactSolver):
    """Определители Крамера и решение системы: модель путает знаки и столбцы."""

    intro = "🧮 Посчитано скриптом точно (не пересчитывай, бери отсюда): "

    def recognizes(self, text: str) -> bool:
        return LinearSystem.parse(text) is not None

    def is_solved(self, text: str) -> bool:
        """Решение найдено полностью: думать модели больше не над чем."""
        system = LinearSystem.parse(text)
        return system is not None and system.solution() is not None

    def exact_number(self, text: str) -> Fraction | None:
        system = LinearSystem.parse(text)
        solution = system.solution() if system else None
        rest = _EQUATION_RE.sub(" ", text.translate(_ONE_SPELLING).replace("&", " "))
        asked = _ONE_UNKNOWN_RE.fullmatch(" ".join(rest.split()))
        if not solution or not asked:
            return None
        return dict(zip(system.names, solution)).get(asked[1].replace("_", ""))

    def facts(self, text: str) -> str:
        system = LinearSystem.parse(text)
        if not system:
            return ""
        facts = [f"система: уравнений {len(system.rows)}, неизвестных {len(system.names)}"]
        if system.is_square:
            facts.append(f"определитель |A| = {system.determinant()}")
            facts.append(", ".join(f"|A{j}| = {value}" for j, value in enumerate(system.cramer_determinants(), 1))
                         + " (столбец с этим номером заменён свободными членами)")
        solution = system.solution()
        if solution:
            facts.append("решение единственное: "
                         + ", ".join(f"{name} = {value}" for name, value in zip(system.names, solution)))
        else:
            facts.append(system.count_solutions())
        return "; ".join(facts)
