"""Значки на кнопках и временные иконки. Рисуются точками под нужный размер, поэтому чёткие при любом масштабе.

Значок — это строки: «#» — точка, «.» — пусто.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

from ui.theme import Win98Sizes

Rows = tuple[str, ...]


def minimize_glyph(sizes: Win98Sizes) -> Rows:
    """Черта внизу. Пустые строки сверху опускают её к нижнему краю кнопки."""
    empty = "." * sizes.dash_glyph
    return (empty,) * (sizes.cross_glyph - sizes.glyph_stroke) + ("#" * sizes.dash_glyph,) * sizes.glyph_stroke


def close_glyph(sizes: Win98Sizes) -> Rows:
    """Крестик: две черты наискосок, каждая строка сдвинута на точку."""
    width, stroke = sizes.cross_glyph, sizes.glyph_stroke
    last = width - stroke
    rows = []
    for y in range(last + 1):
        filled = {*range(y, y + stroke), *range(last - y, last - y + stroke)}
        rows.append(_row(width, filled))
    return tuple(rows)


def check_glyph(sizes: Win98Sizes) -> Rows:
    """Галочка: столбики спускаются до излома, потом поднимаются до верха."""
    size = sizes.check_glyph
    turn = (size - 1) // 3
    thickness = turn + 1
    tops = [size - thickness - abs(x - turn) for x in range(size)]
    return tuple(_row(size, {x for x in range(size) if tops[x] <= y < tops[x] + thickness}) for y in range(size))


def arrow_up_glyph(sizes: Win98Sizes) -> Rows:
    height = sizes.arrow_glyph
    middle = height - 1
    return tuple(_row(2 * height - 1, set(range(middle - y, middle + y + 1))) for y in range(height))


def arrow_down_glyph(sizes: Win98Sizes) -> Rows:
    return tuple(reversed(arrow_up_glyph(sizes)))


def _row(width: int, filled: set[int]) -> str:
    return "".join("#" if x in filled else "." for x in range(width))


def picture_from_rows(rows: Rows, color: str) -> QImage:
    """Превращает значок в картинку с прозрачным фоном."""
    image = QImage(len(rows[0]), len(rows), QImage.Format.Format_ARGB32)
    image.fill(0)
    for y, row in enumerate(rows):
        for x, letter in enumerate(row):
            if letter == "#":
                image.setPixelColor(x, y, QColor(color))
    return image


def browser_stub(size: int) -> QImage:
    """Заглушка: настоящую иконку браузера нарисует A1lPaka."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setPen(QColor("#000000"))
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(0, 0, size - 1, size - 1)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#1084d0"))
    edge = size * 5 // 16
    painter.drawEllipse(edge, edge, size - 2 * edge, size - 2 * edge)
    painter.end()
    return image
