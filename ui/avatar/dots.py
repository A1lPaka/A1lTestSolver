"""Мягкая сеточка из точек: так Windows 98 показывала картинки, когда ей хватало только 256 цветов.

Чужие цвета набираются узором из ближайших цветов палитры. Узор смешан с рисунком пополам, поэтому мягкий.
"""
from PySide6.QtGui import QImage

STEP = 51    # в той палитре у каждого из трёх цветов шесть ступеней: 0, 51, 102 ... 255
PATTERN = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))    # порядок, в котором точки темнеют


def _dotted(value: int, place: int) -> int:
    shifted = value / STEP + place / 16 - 0.47
    nearest = max(0, min(5, round(shifted))) * STEP
    return round((value + nearest) / 2)


# Для каждого места узора заранее посчитано, во что превратится любой цвет: так кадр готов за миллисекунды.
TABLES = [bytes(_dotted(value, place) for value in range(256)) for place in range(16)]


def with_dots(image: QImage) -> QImage:
    """Возвращает новую картинку. Прозрачность не меняется."""
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    points = bytearray(image.constBits())
    line = width * 4
    for y in range(height):
        end = (y + 1) * line
        for x, place in enumerate(PATTERN[y % 4][:width]):
            for channel in range(3):
                every_fourth = slice(y * line + x * 4 + channel, end, 16)
                points[every_fourth] = points[every_fourth].translate(TABLES[place])
    return QImage(bytes(points), width, height, line, QImage.Format.Format_RGBA8888).copy()
