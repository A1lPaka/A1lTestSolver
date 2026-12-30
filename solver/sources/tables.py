"""Таблицы конспекта словами: без этого в отрывке остаётся «Степной серый 12 7», и чьё это число, уже не понять."""
from itertools import groupby

_MIN_ROWS = 3   # заголовок и хотя бы две строки


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.split("\t")]


def _spell(rows: list[list[str]]) -> list[str]:
    """«Вид: Степной; Цвет: серый; Скорость, км/ч: 12»."""
    head = rows[0]
    return ["; ".join(f"{name}: {cell}" if name else cell for name, cell in zip(head, row) if cell) + "." for row in rows[1:]]


def spell_tables(text: str) -> str:
    """Браузер отдаёт строку таблицы как ячейки через табуляцию. Подряд идущие строки с одинаковым числом ячеек — таблица."""
    lines: list[str] = []
    for count, group in groupby((line for line in text.split("\n") if line.strip() or "\t" not in line), key=lambda line: line.count("\t")):
        rows = list(group)
        is_table = count > 0 and len(rows) >= _MIN_ROWS and all(_cells(rows[0])[1:])
        lines += _spell([_cells(row) for row in rows]) if is_table else rows
    return "\n".join(lines)
