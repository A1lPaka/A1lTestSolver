"""Общая основа всех деталей окна: крупные точки, расстановка и смена вида."""
import math

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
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
        self._area: Area | None = None    # место внутри родителя; у самого окна его нет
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
        if self._area is not None:
            return Area(0, 0, self._area.width, self._area.height)
        return Area(0, 0, round(self.width() / self.theme.zoom), round(self.height() / self.theme.zoom))

    def place(self, area: Area) -> None:
        """Ставит деталь на место внутри родителя."""
        self._area = area.moved(0, 0)    # копия: чужой Area могут резать дальше
        zoom = self.theme.zoom
        start_x, start_y = self._offset()
        left, top = round(start_x * zoom), round(start_y * zoom)
        right, bottom = round((start_x + area.width) * zoom), round((start_y + area.height) * zoom)
        parent_x, parent_y = self.parentWidget()._offset()
        self.setGeometry(left - round(parent_x * zoom), top - round(parent_y * zoom), right - left, bottom - top)
        self.arrange(self.cells)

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
        picture = self._picture_place()
        position = event.position()
        return (int((position.x() - picture.x()) // self.theme.zoom),
                int((position.y() - picture.y()) // self.theme.zoom))

    # --- события Qt ---

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Окно изменило размер. Детали внутри расставляет place()."""
        super().resizeEvent(event)
        if self._area is None:
            self.arrange(self.cells)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Рисует маленькую картинку и увеличивает её."""
        cells = self.cells
        if not cells.width or not cells.height:
            return
        image = QImage(cells.width, cells.height, QImage.Format.Format_RGB32)
        image.fill(self.theme.colors.face)
        canvas = Canvas(image, self.theme)
        self.draw(canvas)
        canvas.finish()
        self._show_enlarged(image)

    # --- увеличение ---

    def _show_enlarged(self, image: QImage) -> None:
        """Увеличивает картинку так, чтобы все её точки вышли одинаковыми.

        В целое число раз это просто. При 1,5 точки стали бы шириной то в 1, то в 2 пикселя и буквы бы исказились.
        Поэтому картинка сначала увеличивается с запасом, а потом сжимается: края точек чуть мягче, зато они равные.
        """
        painter = QPainter(self)
        if self.theme.zoom != int(self.theme.zoom):
            reserve = math.ceil(self.theme.zoom)
            image = image.scaled(image.width() * reserve, image.height() * reserve)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            # По краям детали остаются половинки точек: под ними должен быть серый фон, иначе видны лишние линии.
            painter.fillRect(self.rect(), QColor(self.theme.colors.face))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.drawImage(self._picture_place(), image)
        painter.end()

    def _picture_place(self) -> QRectF:
        """Где лежит увеличенная картинка. Считается от угла окна, чтобы точки соседних деталей совпадали."""
        zoom = self.theme.zoom
        start_x, start_y = self._offset()
        cells = self.cells
        return QRectF(start_x * zoom - round(start_x * zoom), start_y * zoom - round(start_y * zoom),
                      cells.width * zoom, cells.height * zoom)

    def _offset(self) -> tuple[int, int]:
        """Расстояние от угла окна до детали в точках рисунка."""
        if self._area is None:
            return 0, 0
        parent_x, parent_y = self.parentWidget()._offset()
        return parent_x + self._area.x, parent_y + self._area.y
