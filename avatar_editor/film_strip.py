"""Лента кадров, как в Pixelorama: картинки в одну строку, их можно перетаскивать мышью."""
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPixmap, QWheelEvent

from ui.area import Area, Size
from ui.avatar.avatar_files import Steps
from ui.canvas import Canvas, TextAlign
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme
from ui.widgets import ScrollBar

CELL_MIN_WIDTH = 56    # кадры чуть расширяются, чтобы заполнить ленту без пустого края
PICTURE_HEIGHT = 36
NUMBER_WIDTH = 15     # угол картинки, где написан номер кадра
DRAG_START = 3        # на сколько точек сдвинуть мышь, чтобы щелчок стал перетаскиванием
EDGE = 12             # потащили к самому краю — лента едет сама
EDGE_SCROLL_MS = 150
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
        self._scroll = ScrollBar(self, is_horizontal=True)
        self._scroll.moved.connect(self.update)
        self._mouse_x = 0
        self._edge_scroll = QTimer(self, interval=EDGE_SCROLL_MS)
        self._edge_scroll.timeout.connect(self._scroll_at_edge)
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
        sizes = self.theme.sizes
        return Size(200, PICTURE_HEIGHT + sizes.row_height + sizes.scroll_width + 2 * sizes.border)

    # --- где что находится ---

    def _inside(self) -> Area:
        """Место под кадры, без рамки и полосы прокрутки."""
        area = self.cells.shrink(self.theme.sizes.border)
        area.cut_bottom(self.theme.sizes.scroll_width)
        return area

    @property
    def _fits(self) -> int:
        """Сколько кадров видно сразу."""
        return max(1, self._inside().width // CELL_MIN_WIDTH)

    def arrange(self, area: Area) -> None:
        self._scroll.set_range(len(self._steps), self._fits)
        self._scroll.place(area.shrink(self.theme.sizes.border).cut_bottom(self.theme.sizes.scroll_width))

    def _cell(self, index: int) -> Area:
        inside = self._inside()
        width = inside.width // self._fits
        return Area(inside.x + (index - self._scroll.position) * width, inside.y, width, inside.height)

    def _shown(self) -> range:
        """Какие места сейчас видны."""
        first = self._scroll.position
        return range(first, min(len(self._steps), first + self._fits))

    def _index_at(self, x: int, y: int) -> int:
        return next((index for index in self._shown() if self._cell(index).contains(x, y)), NOWHERE)

    def _gap_at(self, x: int) -> int:
        """Между какими кадрами мышь. Левая половина кадра — перед ним, правая — после."""
        shown = self._shown()
        middle = self._cell(0).width // 2
        return next((index for index in shown if x < self._cell(index).x + middle), shown.stop)

    def _show_current(self) -> None:
        """Прокручивает ровно настолько, чтобы выбранный кадр стал виден."""
        if self._current != NOWHERE:
            self._scroll.scroll_to(min(self._current, max(self._scroll.position, self._current - self._fits + 1)))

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
        cell, inside = self._cell(self._gap), self._inside()
        return Area(min(max(inside.x, cell.x - 1), inside.right - 2), cell.y, 2, cell.height)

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
        if self._gap != NOWHERE or max(abs(x - self._pressed_at[0]), abs(y - self._pressed_at[1])) >= DRAG_START:
            self._mouse_x = x
            self._gap = self._gap_at(x)
            self.update()
            if not self._edge_scroll.isActive():
                self._edge_scroll.start()

    def _scroll_at_edge(self) -> None:
        inside = self._inside()
        if self._mouse_x < inside.x + EDGE:
            self._scroll.scroll_to(self._scroll.position - 1)
        elif self._mouse_x >= inside.right - EDGE:
            self._scroll.scroll_to(self._scroll.position + 1)
        self._gap = self._gap_at(self._mouse_x)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        gap, self._gap, self._pressed_at = self._gap, NOWHERE, None
        self._edge_scroll.stop()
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
        steps = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}
        if event.key() in steps:
            self.select(self._current + steps[event.key()])
        elif event.key() == Qt.Key.Key_Delete:
            self.delete_pressed.emit()
        else:
            super().keyPressEvent(event)
