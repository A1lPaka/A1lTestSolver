"""Крест из кнопок: двигает аватара влево, вправо, вверх и вниз."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pictures import ARROW_DOWN, ARROW_LEFT, ARROW_RIGHT, ARROW_UP, DOT
from ui.pixel_widget import PixelWidget

BUTTON = 16              # такие же квадратные, как «-» и «+» у чисел
FIRST_REPEAT_MS = 300
NEXT_REPEAT_MS = 40

CENTER = (0, 0)
BUTTONS = {(0, -1): ARROW_UP, (-1, 0): ARROW_LEFT, CENTER: DOT, (1, 0): ARROW_RIGHT, (0, 1): ARROW_DOWN}


class MovePad(PixelWidget):
    """Стрелку можно держать, тогда движение продолжается. Кнопка в центре возвращает на середину."""
    moved = Signal(int, int)    # на сколько точек вправо и вниз
    centered = Signal()

    def __init__(self, parent: PixelWidget) -> None:
        super().__init__(parent)
        self._held: tuple[int, int] | None = None
        self._repeat = QTimer(self)
        self._repeat.timeout.connect(self._repeat_step)

    def preferred_size(self) -> Size:
        return Size(3 * BUTTON, 3 * BUTTON)

    def _place(self, direction: tuple[int, int]) -> Area:
        return Area((direction[0] + 1) * BUTTON, (direction[1] + 1) * BUTTON, BUTTON, BUTTON)

    def draw(self, canvas: Canvas) -> None:
        colors = self.theme.colors
        for direction, glyph in BUTTONS.items():
            place = self._place(direction)
            if direction == self._held:
                canvas.pressed(place)
            else:
                canvas.raised(place)
            canvas.glyph(place, glyph, colors.text if self.isEnabled() else colors.shadow)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x, y = self.mouse_cell(event)
        self._held = next((direction for direction in BUTTONS if self._place(direction).contains(x, y)), None)
        if self._held == CENTER:
            self.centered.emit()
        elif self._held:
            self.moved.emit(*self._held)
            self._repeat.start(FIRST_REPEAT_MS)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._held = None
        self._repeat.stop()
        self.update()

    def _repeat_step(self) -> None:
        self._repeat.setInterval(NEXT_REPEAT_MS)
        self.moved.emit(*self._held)
