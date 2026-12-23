"""Полоса хода из синих кубиков."""
from ui.area import Size
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget


class ProgressBar(PixelWidget):
    """Показывает, сколько сделано: value из total."""

    def __init__(self, parent: PixelWidget, total: int = 100) -> None:
        super().__init__(parent)
        self._total = max(1, total)
        self._value = 0

    @property
    def value(self) -> int:
        return self._value

    def set_progress(self, value: int, total: int | None = None) -> None:
        if total is not None:
            self._total = max(1, total)
        self._value = max(0, min(value, self._total))
        self.update()

    def preferred_size(self) -> Size:
        return Size(self.theme.scaled(100), self.theme.sizes.progress_height)

    def draw(self, canvas: Canvas) -> None:
        sizes = self.theme.sizes
        canvas.sunken(self.cells)
        track = self.cells.shrink(sizes.border + 1)
        for _ in range(self._blocks(track.width)):
            canvas.fill(track.cut_left(sizes.progress_block, gap=sizes.progress_gap), self.theme.colors.selection)

    def _blocks(self, width: int) -> int:
        """Сколько кубиков закрасить. Начатый кубик виден целиком, поэтому округление вверх."""
        step = self.theme.sizes.progress_block + self.theme.sizes.progress_gap
        fitting = -(-width // step)
        return -(-fitting * self._value // self._total)
