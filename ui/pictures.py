"""Маленькие рисунки из точек: значки на кнопках и временные иконки.

Каждая буква — одна точка, пробел или точка «.» — прозрачно.
"""
from PySide6.QtGui import QColor, QImage

Rows = tuple[str, ...]

MINIMIZE: Rows = (
    "........",
    "........",
    "........",
    "........",
    "........",
    "........",
    ".######.",
    ".######.",
)

CLOSE: Rows = (
    "##....##",
    ".##..##.",
    "..####..",
    "...##...",
    "..####..",
    ".##..##.",
    "##....##",
)

CHECK: Rows = (
    "......#",
    ".....##",
    "#...###",
    "##.###.",
    "#####..",
    ".###...",
    "..#....",
)

ARROW_UP: Rows = (
    "...#...",
    "..###..",
    ".#####.",
    "#######",
)

ARROW_DOWN: Rows = tuple(reversed(ARROW_UP))

# Заглушка: настоящую иконку браузера нарисует A1lPaka.
BROWSER_STUB: Rows = (
    ".....######.....",
    "...##wwwwww##...",
    "..#wwwwwwwwww#..",
    ".#wwwwwwwwwwww#.",
    ".#wwwwwwwwwwww#.",
    "#wwwwwbbbbwwwww#",
    "#wwwwbbbbbbwwww#",
    "#wwwwbbbbbbwwww#",
    "#wwwwbbbbbbwwww#",
    "#wwwwbbbbbbwwww#",
    "#wwwwwbbbbwwwww#",
    ".#wwwwwwwwwwww#.",
    ".#wwwwwwwwwwww#.",
    "..#wwwwwwwwww#..",
    "...##wwwwww##...",
    ".....######.....",
)
STUB_PALETTE = {"#": "#000000", "w": "#ffffff", "b": "#1084d0"}


def picture_from_rows(rows: Rows, palette: dict[str, str]) -> QImage:
    """Превращает строки в картинку. Букв, которых нет в palette, не видно."""
    image = QImage(len(rows[0]), len(rows), QImage.Format.Format_ARGB32)
    image.fill(0)
    for y, row in enumerate(rows):
        for x, letter in enumerate(row):
            if letter in palette:
                image.setPixelColor(x, y, QColor(palette[letter]))
    return image


def browser_stub() -> QImage:
    return picture_from_rows(BROWSER_STUB, STUB_PALETTE)
