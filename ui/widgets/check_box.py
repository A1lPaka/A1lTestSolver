"""Галочка с подписью."""
from PySide6.QtCore import Signal

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pictures import check_glyph
from ui.pixel_widget import PixelWidget
from ui.widgets.clickable import Clickable


class CheckBox(Clickable):
    """Включается и выключается нажатием на квадратик или на подпись."""
    toggled = Signal(bool)

    def __init__(self, parent: PixelWidget, text: str, is_checked: bool = False) -> None:
        super().__init__(parent)
        self._text = text
        self._is_checked = is_checked
        self.clicked.connect(self._toggle)

    @property
    def is_checked(self) -> bool:
        return self._is_checked

    def set_checked(self, is_checked: bool) -> None:
        if is_checked != self._is_checked:
            self._is_checked = is_checked
            self.update()
            self.toggled.emit(is_checked)

    def _toggle(self) -> None:
        self.set_checked(not self._is_checked)

    def preferred_size(self) -> Size:
        sizes = self.theme.sizes
        # Два лишних зазора по бокам текста — место для пунктира.
        return Size(sizes.check_box + sizes.icon_gap + self.theme.text_width(self._text) + 4, sizes.check_box + 2)

    def draw(self, canvas: Canvas) -> None:
        sizes = self.theme.sizes
        row = self.cells
        self._draw_box(canvas, row.cut_left(sizes.check_box, gap=sizes.icon_gap - 2)
                       .centered(sizes.check_box, sizes.check_box))
        label = row.shrink(2, 0)
        if self.isEnabled():
            canvas.text(label, self._text, self.theme.colors.text)
        else:
            canvas.disabled_text(label, self._text)
        if self.hasFocus():
            canvas.focus(row)

    def _draw_box(self, canvas: Canvas, box: Area) -> None:
        colors, sizes = self.theme.colors, self.theme.sizes
        is_plain = self.isEnabled() and not self.is_down
        canvas.fill(box, colors.field if is_plain else colors.face)
        canvas.sunken(box)
        if self._is_checked:
            canvas.glyph(box, check_glyph(sizes), colors.text if self.isEnabled() else colors.shadow)
