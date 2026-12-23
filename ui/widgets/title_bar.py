"""Заголовок окна: за него окно перетаскивают."""
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QMouseEvent

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pictures import CLOSE, MINIMIZE
from ui.pixel_widget import PixelWidget
from ui.widgets.button import TitleButton


class TitleBar(PixelWidget):
    """Название, «минус» и «крестик». Что делать по кнопкам, решает окно."""
    minimize_clicked = Signal()
    close_clicked = Signal()
    dropped = Signal()    # окно перетащили и отпустили

    def __init__(self, parent: PixelWidget, text: str) -> None:
        super().__init__(parent)
        self._text = text
        self._grab: QPoint | None = None    # где внутри окна взялись мышью
        self._minimize = TitleButton(self, MINIMIZE)
        self._minimize.clicked.connect(self.minimize_clicked)
        self._close = TitleButton(self, CLOSE)
        self._close.clicked.connect(self.close_clicked)

    def preferred_size(self) -> Size:
        return Size(self.theme.scaled(100), self.theme.sizes.title_height)

    def arrange(self, area: Area) -> None:
        for button in (self._close, self._minimize):
            size = button.preferred_size()
            piece = area.cut_right(size.width + self.theme.sizes.title_padding)
            button.place(Area(piece.x, piece.y + (piece.height - size.height) // 2, size.width, size.height))

    def draw(self, canvas: Canvas) -> None:
        colors = self.theme.colors
        area = self.cells
        is_active = self.isActiveWindow()
        if is_active:
            canvas.gradient(area, colors.title_start, colors.title_end)
        else:
            canvas.gradient(area, colors.idle_title_start, colors.idle_title_end)
        area.cut_right(2 * (self._minimize.preferred_size().width + self.theme.sizes.title_padding))
        canvas.text(area.shrink(self.theme.sizes.title_padding + 2, 0), self._text,
                    colors.title_text if is_active else colors.idle_title_text, is_title=True)

    # --- перетаскивание ---

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._grab = event.globalPosition().toPoint() - self.window().pos()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._grab is not None:
            self.window().move(event.globalPosition().toPoint() - self._grab)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._grab is not None:
            self._grab = None
            self.dropped.emit()
