"""Список, в котором выбирают одну строку."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget
from ui.widgets.scroll_bar import ScrollBar

WHEEL_ROWS = 3
NOTHING_SELECTED = -1


class ListBox(PixelWidget):
    """Белое вдавленное поле со строками. Полоса прокрутки появляется, когда строки не помещаются."""
    selected = Signal(int)
    pressed_again = Signal()    # щёлкнули по строке, которая уже выбрана

    def __init__(self, parent: PixelWidget, items: list[str] | None = None, rows: int = 5,
                 can_clear: bool = False) -> None:
        """rows — сколько строк видно сразу. can_clear — щелчок по выбранной строке снимает выбор."""
        super().__init__(parent)
        self._shown_rows = rows
        self._can_clear = can_clear
        self._items: list[str] = list(items or [])
        self._current = NOTHING_SELECTED
        self._scroll = ScrollBar(self)
        self._scroll.moved.connect(self.update)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def current(self) -> int:
        """Номер выбранной строки с нуля, -1 — ничего не выбрано."""
        return self._current

    @property
    def items(self) -> list[str]:
        return list(self._items)

    def set_items(self, items: list[str], current: int | None = None) -> None:
        """Заменяет строки. Выбор остаётся на той же надписи, если она никуда не делась.

        Надписи могут повторяться — тогда номер выбранной строки передают в current. Сигнала selected не будет.
        """
        chosen = self._items[self._current] if self._current != NOTHING_SELECTED else None
        self._items = list(items)
        if current is None:
            current = self._items.index(chosen) if chosen in self._items else NOTHING_SELECTED
        self._current = current
        self.arrange(self.cells)
        if current != NOTHING_SELECTED and self._items[current] != chosen:
            self._show_row(current)
        self.update()

    def select(self, index: int) -> None:
        if not 0 <= index < len(self._items):
            return
        self._show_row(index)
        if index != self._current:
            self._current = index
            self.update()
            self.selected.emit(index)

    def clear(self) -> None:
        """Снимает выбор. Сигнал selected придёт с NOTHING_SELECTED."""
        if self._current != NOTHING_SELECTED:
            self._current = NOTHING_SELECTED
            self.update()
            self.selected.emit(NOTHING_SELECTED)

    def preferred_size(self) -> Size:
        sizes = self.theme.sizes
        return Size(150, self._shown_rows * self._row_height + 2 * sizes.border)

    # --- расстановка и вид ---

    @property
    def _row_height(self) -> int:
        return self.theme.sizes.row_height

    def arrange(self, area: Area) -> None:
        inside = area.shrink(self.theme.sizes.border)
        self._scroll.set_range(len(self._items), self._visible_rows())
        self._scroll.place(inside.cut_right(self.theme.sizes.scroll_width))
        self._scroll.setVisible(self._scroll.is_needed)

    def draw(self, canvas: Canvas) -> None:
        canvas.fill(self.cells, self.theme.colors.field)
        canvas.sunken(self.cells)
        rows = self._rows_area()
        last = min(len(self._items), self._scroll.position + self._visible_rows())
        for index in range(self._scroll.position, last):
            self._draw_row(canvas, rows.cut_top(self._row_height), index)

    def _draw_row(self, canvas: Canvas, area: Area, index: int) -> None:
        colors = self.theme.colors
        is_current = index == self._current
        if is_current:
            canvas.fill(area, colors.selection)
        canvas.text(area.shrink(self.theme.sizes.row_padding, 0), self._items[index],
                    colors.selection_text if is_current else colors.text)

    def _rows_area(self) -> Area:
        """Место под строки, без рамки и полосы прокрутки."""
        area = self.cells.shrink(self.theme.sizes.border)
        if self._scroll.is_needed:
            area.cut_right(self.theme.sizes.scroll_width)
        return area

    def _visible_rows(self) -> int:
        inside = self.cells.shrink(self.theme.sizes.border)
        return max(1, inside.height // self._row_height)

    def _show_row(self, index: int) -> None:
        """Прокручивает ровно настолько, чтобы строка стала видна."""
        first = self._scroll.position
        if index < first:
            self._scroll.scroll_to(index)
        elif index >= first + self._visible_rows():
            self._scroll.scroll_to(index - self._visible_rows() + 1)

    # --- мышь и клавиатура ---

    def mousePressEvent(self, event: QMouseEvent) -> None:
        x, y = self.mouse_cell(event)
        rows = self._rows_area()
        row = (y - rows.y) // self._row_height
        if event.button() == Qt.MouseButton.LeftButton and rows.contains(x, y) and row < self._visible_rows():
            self._click_row(self._scroll.position + row)

    def _click_row(self, index: int) -> None:
        """Что делает щелчок по строке. Ниже последней строки index больше числа строк."""
        if self._can_clear and index == self._current:
            self.clear()
        elif index == self._current:
            self.pressed_again.emit()
        else:
            self.select(index)

    def wheelEvent(self, event: QWheelEvent) -> None:
        turn = event.angleDelta().y()
        if turn:
            self._scroll.scroll_to(self._scroll.position + (-WHEEL_ROWS if turn > 0 else WHEEL_ROWS))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Down:
            self.select(self._current + 1)
        elif event.key() == Qt.Key.Key_Up:
            self.select(self._current - 1)
        else:
            super().keyPressEvent(event)
