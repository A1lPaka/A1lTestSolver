"""Поле с длинным текстом: только читать."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent

from ui.area import Area
from ui.pixel_widget import PixelWidget
from ui.widgets.list_box import ListBox


class TextBox(ListBox):
    """Тот же список, но строки — это текст, разрезанный по ширине поля. Выбрать строку нельзя, прокрутить можно."""

    def __init__(self, parent: PixelWidget, rows: int = 5) -> None:
        super().__init__(parent, rows=rows)
        self._text = ""

    @property
    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> None:
        self._text = text
        self.arrange(self.cells)
        self._scroll.scroll_to(0)
        self.update()

    def arrange(self, area: Area) -> None:
        """Ширина или шрифт могли измениться, поэтому текст режется заново."""
        sizes = self.theme.sizes
        width = area.width - 2 * (sizes.border + sizes.row_padding) - sizes.scroll_width
        self._items = self.theme.font.wrap(self._text, max(1, width) * self.theme.zoom)
        super().arrange(area)

    def _click_row(self, index: int) -> None:
        """Выбирать здесь нечего."""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        steps = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1}
        if event.key() in steps:
            self._scroll.scroll_to(self._scroll.position + steps[event.key()])
        else:
            super().keyPressEvent(event)
