"""Кнопки: обычная с текстом и маленькая в заголовке окна."""
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from ui.area import Area, Size
from ui.canvas import Canvas, TextAlign
from ui.pictures import Rows
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Sizes
from ui.widgets.clickable import Clickable


class Win98Button(Clickable):
    """Кнопка с текстом. С иконкой становится выше, а текст прижимается влево, как на макете."""

    def __init__(self, parent: PixelWidget, text: str, icon: Callable[[int], QImage] | None = None) -> None:
        """icon — функция, которая по размеру отдаёт картинку: при смене масштаба иконка нужна новая."""
        super().__init__(parent)
        self._text = text
        self._icon = icon

    def preferred_size(self) -> Size:
        sizes = self.theme.sizes
        width = self.theme.text_width(self._text) + 2 * sizes.button_padding
        if self._icon is None:
            return Size(width, sizes.button_height)
        return Size(width + sizes.icon + sizes.icon_gap, sizes.big_button_height)

    def draw(self, canvas: Canvas) -> None:
        inside = self.cells.shrink(self.theme.sizes.border)
        if self.is_down:
            canvas.pressed(self.cells)
            inside = inside.moved(1, 1)    # содержимое сдвигается вместе с кнопкой
        else:
            canvas.raised(self.cells)
        if self._icon is None:
            self._draw_text(canvas, inside, TextAlign.CENTER)
        else:
            self._draw_icon_and_text(canvas, inside)
        if self.hasFocus():
            canvas.focus(self.cells.shrink(self.theme.sizes.border + 1))

    def _draw_icon_and_text(self, canvas: Canvas, inside: Area) -> None:
        sizes = self.theme.sizes
        row = inside.shrink(sizes.button_padding - sizes.border, 0)
        canvas.picture(row.cut_left(sizes.icon, gap=sizes.icon_gap), self._icon(sizes.icon))
        self._draw_text(canvas, row, TextAlign.LEFT)

    def _draw_text(self, canvas: Canvas, area: Area, align: TextAlign) -> None:
        if self.isEnabled():
            canvas.text(area, self._text, self.theme.colors.text, align)
        else:
            canvas.disabled_text(area, self._text, align)


class TitleButton(Clickable):
    """Кнопка со значком в заголовке: «минус» или «крестик». Клавиатура на неё не переходит."""

    def __init__(self, parent: PixelWidget, glyph: Callable[[Win98Sizes], Rows]) -> None:
        super().__init__(parent)
        self._glyph = glyph
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def preferred_size(self) -> Size:
        return Size(self.theme.sizes.title_button_width, self.theme.sizes.title_button_height)

    def draw(self, canvas: Canvas) -> None:
        area = self.cells
        if self.is_down:
            canvas.pressed(area)
            area = area.moved(1, 1)
        else:
            canvas.raised(area)
        canvas.glyph(area, self._glyph(self.theme.sizes), self.theme.colors.text)
