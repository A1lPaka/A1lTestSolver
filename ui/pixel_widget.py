"""Общая основа всех деталей окна: крупные точки, расстановка и смена вида."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import QWidget

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.theme import Win98Theme


class PixelWidget(QWidget):
    """Деталь окна. Наследник пишет draw() — как выглядит, и arrange() — где стоят детали внутри.

    Все размеры и координаты в точках рисунка. В пиксели экрана их переводит только этот класс.
    """

    def __init__(self, parent: "PixelWidget | None", theme: Win98Theme | None = None) -> None:
        super().__init__(parent)
        self.theme: Win98Theme = theme or (parent.theme if parent else Win98Theme())
        # Деталь закрашивает себя целиком, поэтому Qt незачем перерисовывать под ней окно.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    # --- что пишут наследники ---

    def draw(self, canvas: Canvas) -> None:
        """Рисует деталь. Фон уже закрашен серым."""

    def arrange(self, area: Area) -> None:
        """Расставляет детали внутри. Вызывается при каждом изменении размера."""

    def preferred_size(self) -> Size:
        """Какой размер детали удобен. Нужен тому, кто её ставит."""
        return Size(0, 0)

    # --- чем пользуются снаружи ---

    @property
    def cells(self) -> Area:
        """Вся деталь, начало координат в её левом верхнем углу."""
        return Area(0, 0, self.width() // self.theme.pixel, self.height() // self.theme.pixel)

    def place(self, area: Area) -> None:
        """Ставит деталь на место внутри родителя."""
        pixel = self.theme.pixel
        self.setGeometry(area.x * pixel, area.y * pixel, area.width * pixel, area.height * pixel)

    def apply_theme(self, theme: Win98Theme) -> None:
        """Меняет вид на ходу, вместе со всеми деталями внутри."""
        self.theme = theme
        for child in self.children():
            if isinstance(child, PixelWidget):
                child.apply_theme(theme)
        self.arrange(self.cells)
        self.update()

    def mouse_cell(self, event: QMouseEvent) -> tuple[int, int]:
        """На какой точке рисунка мышь."""
        position = event.position()
        return int(position.x() // self.theme.pixel), int(position.y() // self.theme.pixel)

    # --- события Qt ---

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.arrange(self.cells)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Рисует маленькую картинку и увеличивает её без сглаживания."""
        cells = self.cells
        if not cells.width or not cells.height:
            return
        image = QImage(cells.width, cells.height, QImage.Format.Format_RGB32)
        image.fill(self.theme.colors.face)
        canvas = Canvas(image, self.theme)
        self.draw(canvas)
        canvas.finish()
        painter = QPainter(self)
        painter.drawImage(self.rect(), image)
        painter.end()
