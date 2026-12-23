"""Холст: рисует рамки, текст и значки Windows 98 точками рисунка.

Рамки и значки увеличиваются в theme.zoom раз, а буквы приходят из шрифта уже нужного размера.
"""
from enum import Enum

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter

from ui.area import Area
from ui.pictures import CHECK, Rows, picture_from_rows
from ui.smooth_font import SmoothFont
from ui.theme import Win98Theme


class TextAlign(Enum):
    LEFT = "слева"
    CENTER = "посередине"


class Canvas:
    """Рисует на детали окна. Координаты — в точках рисунка."""

    def __init__(self, painter: QPainter, theme: Win98Theme) -> None:
        self._theme = theme
        self._line = theme.sizes.line
        self._painter = painter
        self._painter.scale(theme.zoom, theme.zoom)

    # --- заливка ---

    def fill(self, area: Area, color: str) -> None:
        self._painter.fillRect(self._rect(area), QColor(color))

    def gradient(self, area: Area, start: str, end: str) -> None:
        """Плавный переход слева направо."""
        colors = QLinearGradient(area.x, 0, area.right, 0)
        colors.setColorAt(0, QColor(start))
        colors.setColorAt(1, QColor(end))
        self._painter.fillRect(self._rect(area), colors)

    def checkered(self, area: Area, first: str, second: str) -> None:
        """Мелкая шахматка: так в Windows 98 выглядит дорожка прокрутки."""
        self.fill(area, first)
        self._painter.fillRect(self._rect(area), QBrush(QColor(second), Qt.BrushStyle.Dense4Pattern))

    # --- рамки ---

    def raised(self, area: Area) -> None:
        """Выпуклая рамка: свет сверху и слева."""
        colors = self._theme.colors
        self._edges(area, colors.light, colors.dark)
        self._edges(area.shrink(self._line), colors.white, colors.shadow)

    def sunken(self, area: Area) -> None:
        """Вдавленная рамка: тень сверху и слева."""
        colors = self._theme.colors
        self._edges(area, colors.shadow, colors.white)
        self._edges(area.shrink(self._line), colors.dark, colors.light)

    def pressed(self, area: Area) -> None:
        """Нажатая кнопка: рамка вдавлена неглубоко, на одну линию вместо двух."""
        self._edges(area, self._theme.colors.shadow, self._theme.colors.white)

    def focus(self, area: Area) -> None:
        """Пунктир вокруг детали, которой сейчас управляет клавиатура."""
        color = QColor(self._theme.colors.text)
        for x in range(area.x, area.right, 2):
            self._painter.fillRect(x, area.y, 1, 1, color)
            self._painter.fillRect(x, area.bottom - 1, 1, 1, color)
        for y in range(area.y, area.bottom, 2):
            self._painter.fillRect(area.x, y, 1, 1, color)
            self._painter.fillRect(area.right - 1, y, 1, 1, color)

    def check_box(self, box: Area, is_checked: bool, is_plain: bool = True, is_enabled: bool = True) -> None:
        """Квадратик с галочкой. is_plain=False — он нажат или неактивен, поле серое."""
        colors = self._theme.colors
        self.fill(box, colors.field if is_plain else colors.face)
        self.sunken(box)
        if is_checked:
            self.glyph(box, CHECK, colors.text if is_enabled else colors.shadow)

    # --- текст и картинки ---

    def text(self, area: Area, text: str, color: str, align: TextAlign = TextAlign.LEFT) -> None:
        """Одна строка обычного текста, по высоте посередине."""
        self._write(area, text, color, self._theme.font, align)

    def disabled_text(self, area: Area, text: str, align: TextAlign = TextAlign.LEFT) -> None:
        """Неактивный текст: серый с белой тенью, будто выдавлен."""
        self._write(area, text, self._theme.colors.white, self._theme.font, align, shift=1)
        self.text(area, text, self._theme.colors.shadow, align)

    def title(self, area: Area, text: str, color: str) -> None:
        """Название в заголовке: тот же шрифт, но жирный."""
        self._write(area, text, color, self._theme.title_font, TextAlign.LEFT)

    def glyph(self, area: Area, rows: Rows, color: str) -> None:
        """Одноцветный значок посередине."""
        self.picture(area, picture_from_rows(rows, {"#": color}))

    def picture(self, area: Area, image: QImage) -> None:
        """Картинка посередине, точка в точку."""
        place = area.centered(image.width(), image.height())
        self._painter.drawImage(QPoint(place.x, place.y), image)

    # --- внутреннее ---

    def _write(self, area: Area, text: str, color: str, font: SmoothFont, align: TextAlign, shift: int = 0) -> None:
        """Пишет в пикселях экрана. Не помещается — в конце многоточие. shift — сдвиг вправо и вниз для тени."""
        zoom = self._theme.zoom
        width, height = area.width * zoom, area.height * zoom
        shown = font.shorten(text, width)
        x = (width - font.width(shown)) // 2 if align is TextAlign.CENTER else 0
        y = (height - font.capital_height) // 2 - font.top_gap
        self._painter.save()
        self._painter.resetTransform()
        font.draw(self._painter, area.x * zoom + x + shift, area.y * zoom + y + shift, shown, color)
        self._painter.restore()

    def _edges(self, area: Area, top_left: str, bottom_right: str) -> None:
        """Одна линия рамки. В углах, где свет встречается с тенью, стык идёт ступенькой."""
        for step in range(self._line):
            ring = area.shrink(step)
            self.fill(Area(ring.x, ring.y, ring.width, 1), top_left)
            self.fill(Area(ring.x, ring.y, 1, ring.height), top_left)
            self.fill(Area(ring.x, ring.bottom - 1, ring.width, 1), bottom_right)
            self.fill(Area(ring.right - 1, ring.y, 1, ring.height), bottom_right)

    @staticmethod
    def _rect(area: Area) -> QRect:
        return QRect(area.x, area.y, area.width, area.height)
