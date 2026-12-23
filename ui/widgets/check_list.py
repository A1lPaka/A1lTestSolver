"""Список с галочками: можно отметить несколько строк."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent

from ui.area import Area
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget
from ui.widgets.list_box import ListBox


class CheckList(ListBox):
    """Щелчок по строке ставит или снимает галочку. С клавиатуры: стрелки и пробел."""
    checks_changed = Signal()

    def __init__(self, parent: PixelWidget, rows: int = 5) -> None:
        super().__init__(parent, rows=rows)
        self._checked: set[int] = set()
        self._shows_current = False    # пунктир на строке нужен, только когда ходят стрелками

    @property
    def checked(self) -> list[int]:
        """Номера отмеченных строк по порядку."""
        return sorted(self._checked)

    def set_checks(self, items: list[str], checked: set[int]) -> None:
        """Заменяет строки вместе с галочками."""
        self._checked = set(checked)
        self.set_items(items)

    @property
    def _row_height(self) -> int:
        return self.theme.sizes.check_row_height

    def _draw_row(self, canvas: Canvas, area: Area, index: int) -> None:
        sizes = self.theme.sizes
        row = area.shrink(sizes.border, 0)
        box = row.cut_left(sizes.check_box, gap=sizes.icon_gap)
        canvas.check_box(box.centered(sizes.check_box, sizes.check_box), index in self._checked)
        canvas.text(row, self._items[index], self.theme.colors.text)
        if self._shows_current and index == self.current:
            canvas.focus(area)

    def _click_row(self, index: int) -> None:
        if not 0 <= index < len(self._items):
            return
        self.select(index)
        self._checked ^= {index}
        self.update()
        self.checks_changed.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._shows_current = False
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self._shows_current = True
        if event.key() == Qt.Key.Key_Space:
            self._click_row(self.current)
        else:
            super().keyPressEvent(event)
