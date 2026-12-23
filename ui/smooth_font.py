"""Шрифт MS W98 UI, который лежит в самой программе: буквы Windows 98 в современном файле .ttf.

Нарисован так же, как на сайте авторов: со сглаживанием, без него линии выходят разной толщины.
Авторы шрифта — в tests/pages/IMAGE_CREDITS.md.
"""
import math
from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPaintDevice, QPainter

FONTS_FOLDER = Path(__file__).parent / "fonts"
ELLIPSIS = "..."
POINTS_PER_INCH = 72
DOTS_PER_METER = 3780        # обычная плотность, 96 точек на дюйм
LETTER_SPACING = 0.02        # промежуток между буквами, доля от размера шрифта: как на сайте


class SmoothFont:
    """Гладкий шрифт одного размера из папки fonts. Все размеры — в пикселях экрана."""

    def __init__(self, family: str, size: float, is_bold: bool = False, stretch: int = 100) -> None:
        """size — размер в пикселях, можно дробный. stretch — ширина букв в процентах, высота не меняется."""
        self._family = family
        self._size = size
        self._is_bold = is_bold
        self._stretch = stretch
        ruler = self._ruler()
        self._metrics = QFontMetricsF(self.font_for(ruler), ruler)
        self._baseline = round(self._metrics.ascent()) + 1     # строка, на которой стоят буквы
        self.capital_height = round(self._metrics.capHeight())
        self.top_gap = self._baseline - self.capital_height    # пусто над заглавной буквой

    def width(self, text: str) -> int:
        return math.ceil(self._metrics.horizontalAdvance(text))

    def shorten(self, text: str, width: int) -> str:
        """Текст, который помещается в width. Если обрезан, в конце многоточие."""
        if self.width(text) <= width:
            return text
        while text and self.width(text + ELLIPSIS) > width:
            text = text[:-1]
        return text.rstrip() + ELLIPSIS

    def wrap(self, text: str, width: int) -> list[str]:
        """Режет текст на строки не шире width: между словами, а слишком длинное слово — где придётся."""
        return [row for line in text.split("\n") for row in self._wrap_line(line, width)]

    def _wrap_line(self, line: str, width: int) -> list[str]:
        rows = []
        while self.width(line) > width and len(line) > 1:
            fits = next(end for end in range(1, len(line)) if self.width(line[:end + 1]) > width)
            space = line.rfind(" ", 0, fits + 1)
            has_word = space > 0 and line[:space].strip()    # отступ в начале строки — не место для разреза
            end = space if has_word else fits
            rows.append(line[:end])
            line = line[end:].lstrip()
        return [*rows, line] if line or not rows else rows

    def draw(self, painter: QPainter, x: int, y: int, text: str, color: str) -> None:
        """Пишет строку. x, y — её левый верхний угол."""
        painter.setFont(self.font_for(painter.device()))
        painter.setPen(QColor(color))
        painter.drawText(x, y + self._baseline, text)

    def font_for(self, device: QPaintDevice) -> QFont:
        """Дробный размер Qt принимает только в пунктах, а сколько в пункте пикселей, зависит от монитора."""
        font = QFont(self._family)
        font.setPointSizeF(self._size * POINTS_PER_INCH / device.logicalDpiY())
        font.setBold(self._is_bold)
        font.setStretch(self._stretch)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self._size * LETTER_SPACING)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        return font

    @staticmethod
    def _ruler() -> QImage:
        """Пустая картинка, на которой измеряются буквы: так размеры одинаковы на всех мониторах."""
        image = QImage(1, 1, QImage.Format.Format_RGB32)
        image.setDotsPerMeterX(DOTS_PER_METER)
        image.setDotsPerMeterY(DOTS_PER_METER)
        return image


@lru_cache
def load_smooth_font(file_name: str, size: float, is_bold: bool = False, stretch: int = 100) -> SmoothFont:
    """Шрифт нужного размера из папки fonts. Прочитанное запоминается."""
    return SmoothFont(_family(file_name), size, is_bold, stretch)


@lru_cache
def _family(file_name: str) -> str:
    """Отдаёт файл Qt и узнаёт имя шрифта. В саму Windows ничего не устанавливается."""
    number = QFontDatabase.addApplicationFont(str(FONTS_FOLDER / file_name))
    if number < 0:
        raise FileNotFoundError(f"Не открылся шрифт {FONTS_FOLDER / file_name}")
    return QFontDatabase.applicationFontFamilies(number)[0]
