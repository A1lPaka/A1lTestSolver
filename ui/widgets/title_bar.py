"""Заголовок окна. Перетащить за него окно нельзя: оно всегда стоит над треем."""
from PySide6.QtCore import Signal

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pictures import CLOSE
from ui.pixel_widget import PixelWidget
from ui.widgets.button import TitleButton


class TitleBar(PixelWidget):
    """Название и «крестик». Что делать по нажатию, решает окно."""
    close_clicked = Signal()

    def __init__(self, parent: PixelWidget, text: str) -> None:
        super().__init__(parent)
        self._text = text
        self._close = TitleButton(self, CLOSE)
        self._close.clicked.connect(self.close_clicked)

    def preferred_size(self) -> Size:
        return Size(100, self.theme.sizes.title_height)

    def arrange(self, area: Area) -> None:
        size = self._close.preferred_size()
        piece = area.cut_right(size.width + self.theme.sizes.title_padding)
        self._close.place(Area(piece.x, piece.y + (piece.height - size.height) // 2, size.width, size.height))

    def draw(self, canvas: Canvas) -> None:
        colors = self.theme.colors
        area = self.cells
        is_active = self.isActiveWindow()
        if is_active:
            canvas.gradient(area, colors.title_start, colors.title_end)
        else:
            canvas.gradient(area, colors.idle_title_start, colors.idle_title_end)
        area.cut_right(self._close.preferred_size().width + self.theme.sizes.title_padding)
        area.cut_left(self.theme.sizes.title_indent)
        canvas.title(area, self._text, colors.title_text if is_active else colors.idle_title_text)
