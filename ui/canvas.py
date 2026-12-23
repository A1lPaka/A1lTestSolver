"""Холст: рисует рамки, текст и значки Windows 98 точками рисунка.

Рисунок маленький, до экрана его увеличивает PixelWidget. Поэтому точка везде одного размера.
"""
from enum import Enum

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QImage, QLinearGradient, QPainter

from ui.area import Area
from ui.pictures import Rows, picture_from_rows
from ui.theme import Win98Theme


class TextAlign(Enum):
    LEFT = "слева"
    CENTER = "посередине"


class Canvas:
    """Рисует на картинке, пока его не закроют методом finish()."""

    def __init__(self, image: QImage, theme: Win98Theme) -> None:
        self._theme = theme
        self._line = theme.sizes.line
        self._painter = QPainter(image)

    def finish(self) -> None:
        self._painter.end()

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

    # --- текст и картинки ---

    def text(self, area: Area, text: str, color: str,
             align: TextAlign = TextAlign.LEFT, is_title: bool = False) -> None:
        """Одна строка, по высоте посередине. Не помещается — в конце ставится многоточие."""
        font = self._theme.font(is_title)
        metrics = QFontMetrics(font)
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, area.width)
        shift = (area.width - metrics.horizontalAdvance(shown)) // 2 if align is TextAlign.CENTER else 0
        baseline = area.y + (area.height + metrics.capHeight()) // 2
        self._painter.setFont(font)
        self._painter.setPen(QColor(color))
        self._painter.drawText(QPoint(area.x + shift, baseline), shown)

    def disabled_text(self, area: Area, text: str, align: TextAlign = TextAlign.LEFT) -> None:
        """Неактивный текст: серый с белой тенью, будто выдавлен."""
        self.text(area.moved(1, 1), text, self._theme.colors.white, align)
        self.text(area, text, self._theme.colors.shadow, align)

    def glyph(self, area: Area, rows: Rows, color: str) -> None:
        """Одноцветный значок посередине."""
        self.picture(area, picture_from_rows(rows, {"#": color}))

    def picture(self, area: Area, image: QImage) -> None:
        """Картинка посередине, точка в точку."""
        place = area.centered(image.width(), image.height())
        self._painter.drawImage(QPoint(place.x, place.y), image)

    # --- внутреннее ---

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
