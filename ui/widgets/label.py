"""Надпись."""
from ui.area import Size
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget


class Label(PixelWidget):
    """Одна строка текста на сером фоне."""

    def __init__(self, parent: PixelWidget, text: str = "") -> None:
        super().__init__(parent)
        self._text = text

    def set_text(self, text: str) -> None:
        self._text = text
        self.update()

    def preferred_size(self) -> Size:
        return Size(self.theme.text_width(self._text), self.theme.sizes.row_height)

    def draw(self, canvas: Canvas) -> None:
        canvas.text(self.cells, self._text, self.theme.colors.text)
