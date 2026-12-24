"""Окно без системной рамки: рамку и заголовок рисуем сами."""
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QApplication

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.growth import WindowGrowth
from ui.pixel_widget import PixelWidget
from ui.screen_fit import fit_to_screen
from ui.theme import Win98Theme
from ui.widgets.title_bar import TitleBar

FOCUS_CHECK_MS = 50


class Win98Window(PixelWidget):
    """Пустое окно. Наследник говорит, сколько места нужно (content_height), и расставляет детали (arrange_content)."""
    focus_lost = Signal()    # человек перешёл в другое окно

    def __init__(self, theme: Win98Theme, title: str) -> None:
        super().__init__(None, theme)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(title)
        self._zoomed_for = self.screen()    # под какой монитор подобран размер
        self._growth = WindowGrowth(self)
        self._growth.finished.connect(self._finish_growth)
        self._title_bar = TitleBar(self, title)
        self._title_bar.close_clicked.connect(self.close)

    # --- что пишут наследники ---

    def content_height(self) -> int:
        """Высота содержимого, без рамки, заголовка и полей. Ширина у всех окон одна."""
        return 100

    def arrange_content(self, area: Area) -> None:
        """Расставляет детали. area — место внутри полей."""

    def padding(self) -> int:
        """Отступ от рамки окна до содержимого."""
        return self.theme.sizes.content_padding

    # --- размеры ---

    def preferred_size(self) -> Size:
        sizes = self.theme.sizes
        edge = sizes.border + sizes.window_padding
        return Size(sizes.window_width,
                    edge + sizes.title_height + self.content_height() + 2 * self.padding() + sizes.border)

    def fit_to_content(self) -> None:
        """Подгоняет окно под содержимое. Вызвать, когда все детали созданы."""
        size = self.preferred_size()
        self.setFixedSize(size.width * self.theme.zoom, size.height * self.theme.zoom)

    def apply_theme(self, theme: Win98Theme) -> None:
        super().apply_theme(theme)
        self.fit_to_content()

    # --- показать ---

    def bring_to_front(self) -> None:
        """Показывает окно над треем и поверх других, даже если оно спрятано."""
        self._move_above_tray()
        self.showNormal()
        self._move_above_tray()    # при показе размер мог подстроиться под монитор
        self.raise_()
        self.activateWindow()

    def open_instead_of(self, other: "Win98Window") -> None:
        """Сменяет другое окно. Низ у всех окон на одном месте, поэтому новое вырастает вверх."""
        start, end = other.height(), self.height()
        is_growing = other.isVisible() and start < end
        if is_growing:
            self.setMinimumHeight(start)
            self.resize(self.width(), start)    # открыться сразу маленьким, иначе окно мигнёт во весь рост
        self.bring_to_front()    # сначала открыть: если закрыть единственное окно, витрина завершится
        if is_growing:
            self._growth.grow(start, end)
        other.close()

    def _finish_growth(self) -> None:
        self.fit_to_content()
        self._move_above_tray()

    def _move_above_tray(self) -> None:
        """Правый нижний угол главного монитора, где часы. Место панели задач Windows уже вычла."""
        free = QApplication.primaryScreen().availableGeometry()
        margin = self.theme.sizes.screen_margin * self.theme.zoom
        self.move(free.x() + free.width() - self.width() - margin,
                  max(free.y(), free.y() + free.height() - self.height() - margin))

    def _fit_to_screen(self) -> None:
        """Окно открылось на другом мониторе: размеры и рамки подбираются заново."""
        if self.screen() is not self._zoomed_for:
            self._zoomed_for = self.screen()
            self.apply_theme(fit_to_screen(self.theme, self.screen()))

    # --- вид ---

    def arrange(self, area: Area) -> None:
        sizes = self.theme.sizes
        # Пока окно растёт, детали уже стоят на своих местах, а не сплющены: окно их только открывает.
        area = Area(area.x, area.y, area.width, max(area.height, self.preferred_size().height))
        edge = sizes.border + sizes.window_padding
        self._title_bar.place(area.shrink(edge).cut_top(sizes.title_height))
        inside = area.shrink(sizes.border)
        inside.cut_top(sizes.window_padding + sizes.title_height)
        self.arrange_content(inside.shrink(self.padding()))

    def draw(self, canvas: Canvas) -> None:
        canvas.raised(self.cells)

    def showEvent(self, event: QShowEvent) -> None:
        """Окно могли открыть не на том мониторе, для которого оно создано."""
        super().showEvent(event)
        self._fit_to_screen()

    def hideEvent(self, event: QHideEvent) -> None:
        """Спрятали, пока окно росло: в следующий раз оно откроется уже целым."""
        super().hideEvent(event)
        if self._growth.is_running:
            self._growth.stop()
            self._finish_growth()

    def changeEvent(self, event: QEvent) -> None:
        """Окно стало активным или наоборот: заголовок меняет цвет."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            self._title_bar.update()
            if not self.isActiveWindow():
                QTimer.singleShot(FOCUS_CHECK_MS, self, self._check_focus)

    def _check_focus(self) -> None:
        """Проверяет чуть позже: фокус мог сразу вернуться. Открыто наше же меню — ждём, пока закроется."""
        if not self.isVisible() or self.isActiveWindow():
            return
        if QApplication.activePopupWidget() is not None:
            QTimer.singleShot(FOCUS_CHECK_MS, self, self._check_focus)
        else:
            self.focus_lost.emit()
