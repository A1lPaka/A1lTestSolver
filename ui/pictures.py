"""Маленькие рисунки из точек: значки на кнопках и временные иконки.

Каждая буква — одна точка, пробел или точка «.» — прозрачно.
"""
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap

Rows = tuple[str, ...]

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
    "....#",
    "...##",
    "#.##.",
    "###..",
    ".#...",
)

ARROW_UP: Rows = (
    "...#...",
    "..###..",
    ".#####.",
    "#######",
)

ARROW_DOWN: Rows = tuple(reversed(ARROW_UP))
ARROW_LEFT: Rows = tuple("".join(column) for column in zip(*ARROW_UP))    # та же стрелка, положенная набок
ARROW_RIGHT: Rows = tuple(row[::-1] for row in ARROW_LEFT)

DOT: Rows = (
    ".##.",
    "####",
    "####",
    ".##.",
)

# Хвостик облачка, как в комиксах: первые две строки лежат на рамке поля с текстом.
# Контур двойной, как рамки: «#» — наружная линия, «+» — внутренняя, «w» — белое внутри.
BUBBLE_TAIL: Rows = (
    "wwwwwwwwwwww..",
    "+wwwwwwwwwww+.",
    "#+wwwwwwwwww+#",
    ".#+wwwwwwwww+#",
    "..#+wwwwwwww+#",
    "...#+wwwwwww+#",
    "....#+wwwwww+#",
    ".....#+wwwww+#",
    "......#+wwww+#",
    ".......#+www+#",
    "........#+ww+#",
    ".........#+w+#",
    "..........#++#",
    "...........#+#",
    "............##",
)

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
# Заглушка: значок программы возле часов, лист с галочкой. Настоящий тоже нарисует A1lPaka.
PROGRAM_STUB: Rows = (
    "..############..",
    "..#wwwwwwwwww#..",
    "..#wwwwwwwwww#..",
    "..#wbbbbbbbbw#..",
    "..#wwwwwwwwww#..",
    "..#wbbbbbbbbw#..",
    "..#wwwwwwwwww#..",
    "..#wwwwwwwggw#..",
    "..#wwwwwwgggw#..",
    "..#wggwwgggww#..",
    "..#wgggggwwww#..",
    "..#wwgggwwwww#..",
    "..#wwwgwwwwww#..",
    "..#wwwwwwwwww#..",
    "..#wwwwwwwwww#..",
    "..############..",
)
ICON_ZOOMS = (1, 2, 3, 4)    # Windows сама выберет подходящий размер: 16, 32, 48 или 64 пикселя
STUB_PALETTE = {"#": "#000000", "w": "#ffffff", "b": "#1084d0", "g": "#008000"}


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


def program_icon() -> QIcon:
    image = picture_from_rows(PROGRAM_STUB, STUB_PALETTE)
    icon = QIcon()
    for zoom in ICON_ZOOMS:
        icon.addPixmap(QPixmap.fromImage(image.scaled(image.width() * zoom, image.height() * zoom)))
    return icon
