"""Лента кадров, как в Pixelorama: картинки по порядку, их можно перетаскивать мышью."""
from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPixmap, QWheelEvent

from ui.area import Area, Size
from ui.avatar.avatar_files import Steps
from ui.canvas import Canvas, TextAlign
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme
from ui.widgets import ScrollBar

CELL_WIDTH = 56
PICTURE_HEIGHT = 34
NUMBER_WIDTH = 15     # угол картинки, где написан номер кадра
SHOWN_ROWS = 3
DRAG_START = 3        # на сколько точек сдвинуть мышь, чтобы щелчок стал перетаскиванием
NOWHERE = -1


class FilmStrip(PixelWidget):
    """Сама ленту не меняет: сообщает, что выбрали и что куда перетащили."""
    selected = Signal(int)
    moved = Signal(int, int)       # какое место взяли и каким по счёту оно станет
    delete_pressed = Signal()

    def __init__(self, parent: PixelWidget) -> None:
        super().__init__(parent)
        self._steps: Steps = ()
        self._images: dict[int, QImage] = {}
        self._small: dict[int, QPixmap] = {}    # уменьшенные кадры, готовятся по одному, когда их видно
        self._back = self.theme.colors.field
        self._current = NOWHERE
        self._pressed_at: tuple[int, int] | None = None
        self._gap = NOWHERE    # перед каким местом встанет кадр, который тащат
        self._scroll = ScrollBar(self)
        self._scroll.moved.connect(self.update)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def current(self) -> int:
        """Выбранное место с нуля, -1 — ничего не выбрано."""
        return self._current

    def set_images(self, images: dict[int, QImage]) -> None:
        self._images = images
        self._small = {}

    def show_steps(self, steps: Steps, current: int, back: str) -> None:
        """Сигнала selected не будет."""
        self._steps, self._back = steps, back
        self._current = min(current, len(steps) - 1)
        self.arrange(self.cells)
        self._show_current()
        self.update()

    def select(self, index: int) -> None:
        if 0 <= index < len(self._steps):
            self._current = index
            self._show_current()
            self.update()
            self.selected.emit(index)

    def apply_theme(self, theme: Win98Theme) -> None:
        self._small = {}
        super().apply_theme(theme)

    def preferred_size(self) -> Size:
        return Size(200, SHOWN_ROWS * self._cell_height + 2 * self.theme.sizes.border)

    # --- где что находится ---

    @property
    def _cell_height(self) -> int:
        return PICTURE_HEIGHT + self.theme.sizes.row_height

    def _inside(self) -> Area:
        """Место под кадры, без рамки и полосы прокрутки."""
        area = self.cells.shrink(self.theme.sizes.border)
        area.cut_right(self.theme.sizes.scroll_width)
        return area

    @property
    def _columns(self) -> int:
        return max(1, self._inside().width // CELL_WIDTH)

    def arrange(self, area: Area) -> None:
        rows = -(-len(self._steps) // self._columns)
        self._scroll.set_range(rows, max(1, self._inside().height // self._cell_height))
        self._scroll.place(area.shrink(self.theme.sizes.border).cut_right(self.theme.sizes.scroll_width))

    def _cell(self, index: int) -> Area:
        inside = self._inside()
        row, column = divmod(index, self._columns)
        return Area(inside.x + column * CELL_WIDTH, inside.y + (row - self._scroll.position) * self._cell_height,
                    CELL_WIDTH, self._cell_height)

    def _shown(self) -> list[int]:
        """Какие места сейчас видны."""
        inside = self._inside()
        return [index for index in range(len(self._steps))
                if inside.y <= self._cell(index).y and self._cell(index).bottom <= inside.bottom]

    def _index_at(self, x: int, y: int) -> int:
        return next((index for index in self._shown() if self._cell(index).contains(x, y)), NOWHERE)

    def _gap_at(self, x: int, y: int) -> int:
        """Между какими кадрами мышь. Левая половина кадра — перед ним, правая — после."""
        index = self._index_at(x, y)
        if index == NOWHERE:
            return len(self._steps) if self._inside().contains(x, y) else NOWHERE
        return index + (x >= self._cell(index).x + CELL_WIDTH // 2)

    def _show_current(self) -> None:
        if self._current == NOWHERE:
            return
        row = self._current // self._columns
        rows = max(1, self._inside().height // self._cell_height)
        self._scroll.scroll_to(min(row, max(self._scroll.position, row - rows + 1)))

    # --- вид ---

    def draw(self, canvas: Canvas) -> None:
        colors = self.theme.colors
        canvas.fill(self.cells, colors.field)
        canvas.sunken(self.cells)
        for index in self._shown():
            cell = self._cell(index)
            is_current = index == self._current
            if is_current:
                canvas.fill(cell, colors.selection)
            picture = cell.cut_top(PICTURE_HEIGHT)
            canvas.fill(picture.shrink(1), self._back)
            step = self._steps[index]
            canvas.text(cell, f"{step.ms}-{step.ms_to}" if step.is_random else str(step.ms),
                        colors.selection_text if is_current else colors.text, TextAlign.CENTER)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Поверх нашего рисунка: сами кадры в пикселях экрана, на них номера и черта, куда встанет кадр."""
        super().paintEvent(event)
        zoom, colors = self.theme.zoom, self.theme.colors
        painter = QPainter(self)
        for index in self._shown():
            place = self._cell(index).cut_top(PICTURE_HEIGHT).shrink(1)
            picture = self._small_picture(self._steps[index].frame, place)
            painter.drawPixmap(place.x * zoom + (place.width * zoom - picture.width()) // 2,
                               place.bottom * zoom - picture.height(), picture)
        canvas = Canvas(painter, self.theme)
        for index in self._shown():
            corner = self._cell(index).shrink(1).cut_top(self.theme.sizes.row_height - 1).cut_left(NUMBER_WIDTH)
            canvas.fill(corner, colors.face)
            canvas.text(corner, str(self._steps[index].frame), colors.text, TextAlign.CENTER)
        if self._gap != NOWHERE:
            canvas.fill(self._gap_line(), colors.selection)
        painter.end()

    def _gap_line(self) -> Area:
        """После последнего в ряду кадра черта стоит справа от него, а не в начале следующего ряда."""
        if self._gap in self._shown() and (self._gap % self._columns or self._gap == 0):
            cell = self._cell(self._gap)
            return Area(max(self._inside().x, cell.x - 1), cell.y, 2, cell.height)
        cell = self._cell(max(0, self._gap - 1))
        return Area(cell.right - 1, cell.y, 2, cell.height)

    def _small_picture(self, frame: int, place: Area) -> QPixmap:
        if frame not in self._small:
            zoom = self.theme.zoom
            image = self._images[frame].convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            self._small[frame] = QPixmap.fromImage(image.scaled(
                QRect(0, 0, place.width * zoom, place.height * zoom).size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        return self._small[frame]

    # --- мышь и клавиатура ---

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            x, y = self.mouse_cell(event)
            index = self._index_at(x, y)
            if index != NOWHERE:
                self._pressed_at = (x, y)
                self.select(index)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pressed_at is None:
            return
        x, y = self.mouse_cell(event)
        is_dragged = self._gap != NOWHERE or max(abs(x - self._pressed_at[0]), abs(y - self._pressed_at[1])) >= DRAG_START
        gap = self._gap_at(x, y) if is_dragged else NOWHERE
        if gap != self._gap:
            self._gap = gap
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        gap, self._gap, self._pressed_at = self._gap, NOWHERE, None
        self.update()
        if gap != NOWHERE:
            target = gap - (gap > self._current)    # сам кадр со старого места уйдёт, и всё после него сдвинется
            if target != self._current:
                self.moved.emit(self._current, target)

    def wheelEvent(self, event: QWheelEvent) -> None:
        turn = event.angleDelta().y()
        if turn:
            self._scroll.scroll_to(self._scroll.position + (-1 if turn > 0 else 1))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        steps = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -self._columns, Qt.Key.Key_Down: self._columns}
        if event.key() in steps:
            self.select(self._current + steps[event.key()])
        elif event.key() == Qt.Key.Key_Delete:
            self.delete_pressed.emit()
        else:
            super().keyPressEvent(event)
