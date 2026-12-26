"""Определители и миноры матриц."""
import re
from fractions import Fraction

from .base import FactSolver

_MATRIX_TOPIC_RE = re.compile(r"определител|минор|алгебраическ\w* дополнен|детерминант|\bdet\b", re.I)
_MATRIX_RE = re.compile(r"(?:\b([A-ZА-Я])\s*=\s*)?\[\s*(\[[^\[\]]+\](?:\s*,?\s*\[[^\[\]]+\])+)\s*\]")
_MINOR_SUM_RE = re.compile(r"M_?\d\d(?:\s*[-+−–]\s*M_?\d\d)+")

# Спрашивают ровно определитель этой матрицы. «Определитель 2A», «обратной матрицы», «при каком k» сюда не подходят
_ONLY_DETERMINANT_RE = re.compile(
    r"\W*(?:(?:найдите|вычислите|посчитайте|определите|чему равен|каков|укажите)\s+)?(?:определитель|детерминант|det)"
    r"(?:\s+(?:данной\s+|этой\s+)?(?:матрицы|матрица))?\s*(?:\b[A-ZА-Я]\b)?\W*", re.I)


class Matrix:
    """Квадратная матрица из точных дробей."""

    def __init__(self, rows: list[list[Fraction]]) -> None:
        self._rows = rows

    @classmethod
    def parse(cls, text: str) -> "Matrix | None":
        """«[2, 3], [4, -5]» → матрица. None — не квадратная, слишком большая или в ней буквы."""
        try:
            rows = [[Fraction(re.sub(r"[−–]", "-", cell.strip()).replace(" ", "")) for cell in row.split(",")]
                    for row in re.findall(r"\[([^\[\]]+)\]", text)]
        except ValueError:
            return None
        size = len(rows)
        return cls(rows) if 2 <= size <= 4 and all(len(row) == size for row in rows) else None

    def determinant(self) -> Fraction:
        first = self._rows[0]
        if len(first) == 1:
            return first[0]
        return sum((-1) ** j * first[j] * self._without(0, j).determinant() for j in range(len(first)))

    def minors(self) -> dict[tuple[int, int], Fraction]:
        """(строка, столбец) → минор; счёт с единицы, как в учебнике."""
        size = range(len(self._rows))
        return {(i + 1, j + 1): self._without(i, j).determinant() for i in size for j in size}

    def _without(self, row: int, column: int) -> "Matrix":
        return Matrix([line[:column] + line[column + 1:] for i, line in enumerate(self._rows) if i != row])


class MatrixSolver(FactSolver):
    """Находит в вопросе матрицы вида [[2, 3], [4, -5]] и считает их точно: модель путает знаки."""

    intro = "🧮 Посчитано скриптом точно (не пересчитывай, бери отсюда): "

    def recognizes(self, text: str) -> bool:
        return bool(_MATRIX_TOPIC_RE.search(text))

    def facts(self, text: str) -> str:
        if not self.recognizes(text):
            return ""
        found = [(name, Matrix.parse(rows)) for name, rows in _MATRIX_RE.findall(text)]
        return "; ".join(self._describe(name, matrix, text) for name, matrix in found if matrix)

    def exact_number(self, text: str) -> Fraction | None:
        found = _MATRIX_RE.findall(text)
        if len(found) != 1 or not _ONLY_DETERMINANT_RE.fullmatch(_MATRIX_RE.sub(" ", text)):
            return None
        matrix = Matrix.parse(found[0][1])
        return matrix.determinant() if matrix else None

    def _describe(self, name: str, matrix: Matrix, text: str) -> str:
        facts = [f"матрица {name}: определитель = {matrix.determinant()} (у транспонированной такой же)"]
        if re.search(r"минор|дополнен", text, re.I):
            minors = matrix.minors()
            ranked = sorted(minors.items(), key=lambda item: -item[1])
            facts.append("миноры по убыванию: " + ", ".join(f"M{i}{j} = {value}" for (i, j), value in ranked))
            facts += self._minor_sums(text, minors)
            if re.search(r"дополнен", text, re.I):
                facts.append("алгебраические дополнения: "
                             + ", ".join(f"A{i}{j} = {(-1) ** (i + j) * value}" for (i, j), value in minors.items()))
        return "; ".join(facts)

    @staticmethod
    def _minor_sums(text: str, minors: dict[tuple[int, int], Fraction]) -> list[str]:
        """«Сумма миноров M_13 + M_31»: считаем и само выражение."""
        sums = []
        for expression in _MINOR_SUM_RE.findall(text):
            parts = [(sign, (int(i), int(j))) for sign, i, j in re.findall(r"([-+−–]?)\s*M_?(\d)(\d)", expression)]
            if all(place in minors for _, place in parts):
                total = sum((1 if sign in ("", "+") else -1) * minors[place] for sign, place in parts)
                sums.append(f"{expression} = {total}")
        return sums
