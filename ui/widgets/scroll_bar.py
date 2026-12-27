"""Полоса прокрутки: стоячая для списка или лежачая для ленты."""
from enum import Enum, auto

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pictures import ARROW_DOWN, ARROW_LEFT, ARROW_RIGHT, ARROW_UP, Rows
from ui.pixel_widget import PixelWidget

FIRST_REPEAT_MS = 300
NEXT_REPEAT_MS = 50


class Part(Enum):
    """За какую часть полосы взялись мышью."""
    NOTHING = auto()
    UP = auto()
    DOWN = auto()
    PAGE_UP = auto()
    PAGE_DOWN = auto()
    THUMB = auto()


class ScrollBar(PixelWidget):
    """Две стрелки и ползунок. Считает в строках: position — какая строка сейчас верхняя.

    Лежачая считает всё так же, будто стоит, а поворачивается только при рисовании и под мышью.
    """
    moved = Signal(int)

    def __init__(self, parent: PixelWidget, is_horizontal: bool = False) -> None:
        super().__init__(parent)
        self._is_horizontal = is_horizontal
        self._total = 0
        self._visible = 0
        self._position = 0
        self._held = Part.NOTHING
        self._grab = 0          # за какую точку ползунка держат
        self._repeat = QTimer(self)
        self._repeat.timeout.connect(self._repeat_step)

    @property
    def position(self) -> int:
        return self._position

    @property
    def is_needed(self) -> bool:
        return self._total > self._visible

    def set_range(self, total: int, visible: int) -> None:
        """Сколько строк всего и сколько из них помещается."""
        self._total = total
        self._visible = visible
        self.scroll_to(self._position)
        self.update()

    def scroll_to(self, position: int) -> None:
        position = max(0, min(position, self._total - self._visible))
        if position != self._position:
            self._position = position
            self.update()
            self.moved.emit(position)

    def preferred_size(self) -> Size:
        width = self.theme.sizes.scroll_width
        return Size(3 * width, width) if self._is_horizontal else Size(width, 3 * width)

    # --- вид ---

    def draw(self, canvas: Canvas) -> None:
        colors = self.theme.colors
        canvas.checkered(self.cells, colors.face, colors.white)
        up, _, down = self._parts()
        first, last = (ARROW_LEFT, ARROW_RIGHT) if self._is_horizontal else (ARROW_UP, ARROW_DOWN)
        self._draw_arrow(canvas, self._turned(up), first, self._held is Part.UP)
        self._draw_arrow(canvas, self._turned(down), last, self._held is Part.DOWN)
        if self.is_needed:
            thumb = self._turned(self._thumb())
            canvas.fill(thumb, colors.face)
            canvas.raised(thumb)

    def _draw_arrow(self, canvas: Canvas, area: Area, glyph: Rows, is_down: bool) -> None:
        canvas.fill(area, self.theme.colors.face)
        if is_down:
            canvas.pressed(area)
        else:
            canvas.raised(area)
        canvas.glyph(area, glyph, self.theme.colors.text if self.is_needed else self.theme.colors.shadow)

    # --- где что находится ---

    def _turned(self, area: Area) -> Area:
        """Из стоячей полосы в лежачую и обратно."""
        return Area(area.y, area.x, area.height, area.width) if self._is_horizontal else area

    def _mouse(self, event: QMouseEvent) -> tuple[int, int]:
        x, y = self.mouse_cell(event)
        return (y, x) if self._is_horizontal else (x, y)

    def _parts(self) -> tuple[Area, Area, Area]:
        """Верхняя стрелка, дорожка, нижняя стрелка."""
        track = self._turned(self.cells)
        arrow = min(self.theme.sizes.scroll_width, track.height // 2)
        up = track.cut_top(arrow)
        down = track.cut_bottom(arrow)
        return up, track, down

    def _thumb(self) -> Area:
        _, track, _ = self._parts()
        height = max(self.theme.sizes.scroll_thumb_min, track.height * self._visible // self._total)
        height = min(height, track.height)
        shift = (track.height - height) * self._position // (self._total - self._visible)
        return Area(track.x, track.y + shift, track.width, height)

    def _part_at(self, x: int, y: int) -> Part:
        up, _, down = self._parts()
        if not self.is_needed or not self._turned(self.cells).contains(x, y):
            return Part.NOTHING
        if up.contains(x, y):
            return Part.UP
        if down.contains(x, y):
            return Part.DOWN
        thumb = self._thumb()
        if thumb.contains(x, y):
            return Part.THUMB
        return Part.PAGE_UP if y < thumb.y else Part.PAGE_DOWN

    # --- мышь ---

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x, y = self._mouse(event)
        self._held = self._part_at(x, y)
        if self._held is Part.THUMB:
            self._grab = y - self._thumb().y
        elif self._held is not Part.NOTHING:
            self._step()
            self._repeat.start(FIRST_REPEAT_MS)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._held is Part.THUMB:
            self._drag_thumb(self._mouse(event)[1])

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._held = Part.NOTHING
        self._repeat.stop()
        self.update()

    def _drag_thumb(self, mouse_y: int) -> None:
        _, track, _ = self._parts()
        free = track.height - self._thumb().height
        if free > 0:
            shift = mouse_y - self._grab - track.y
            self.scroll_to(round(shift * (self._total - self._visible) / free))

    def _repeat_step(self) -> None:
        """Стрелку держат: прокрутка продолжается."""
        self._repeat.setInterval(NEXT_REPEAT_MS)
        self._step()

    def _step(self) -> None:
        page = max(1, self._visible - 1)
        steps = {Part.UP: -1, Part.DOWN: 1, Part.PAGE_UP: -page, Part.PAGE_DOWN: page}
        self.scroll_to(self._position + steps.get(self._held, 0))
