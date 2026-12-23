"""Окно без системной рамки: рамку и заголовок рисуем сами."""
from dataclasses import replace

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QShowEvent

from ui.application import screen_zoom
from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme
from ui.widgets.title_bar import TitleBar


class Win98Window(PixelWidget):
    """Пустое окно. Наследник говорит, сколько места нужно (content_size), и расставляет детали (arrange_content)."""

    def __init__(self, theme: Win98Theme, title: str) -> None:
        super().__init__(None, theme)
        # Подсказка про «минус» нужна, чтобы окно сворачивалось и щелчком по панели задач.
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowMinimizeButtonHint)
        self.setWindowTitle(title)
        self._zoomed_for = self.screen()    # под какой монитор подобран размер
        self._title_bar = TitleBar(self, title)
        self._title_bar.minimize_clicked.connect(self.showMinimized)
        self._title_bar.close_clicked.connect(self.close)
        self._title_bar.dropped.connect(self._fit_to_screen)

    # --- что пишут наследники ---

    def content_size(self) -> Size:
        """Размер содержимого, без рамки, заголовка и полей."""
        return Size(200, 100)

    def arrange_content(self, area: Area) -> None:
        """Расставляет детали. area — место внутри полей."""

    def padding(self) -> int:
        """Отступ от края окна до содержимого."""
        return self.theme.sizes.content_padding

    # --- размеры ---

    def preferred_size(self) -> Size:
        sizes = self.theme.sizes
        content = self.content_size()
        edge = sizes.border + sizes.window_padding
        return Size(content.width + 2 * self.padding(),
                    edge + sizes.title_height + content.height + 2 * self.padding())

    def fit_to_content(self) -> None:
        """Подгоняет окно под содержимое. Вызвать, когда все детали созданы."""
        size = self.preferred_size()
        self.setFixedSize(size.width * self.theme.zoom, size.height * self.theme.zoom)

    def apply_theme(self, theme: Win98Theme) -> None:
        super().apply_theme(theme)
        self.fit_to_content()

    def _fit_to_screen(self) -> None:
        """Окно перетащили на другой монитор: увеличение подбирается заново."""
        if self.screen() is not self._zoomed_for:
            self._zoomed_for = self.screen()
            self.apply_theme(replace(self.theme, zoom=screen_zoom(self.screen().size())))

    # --- вид ---

    def arrange(self, area: Area) -> None:
        sizes = self.theme.sizes
        edge = sizes.border + sizes.window_padding
        self._title_bar.place(area.shrink(edge).cut_top(sizes.title_height))
        area.cut_top(edge + sizes.title_height)
        self.arrange_content(area.shrink(self.padding()))

    def draw(self, canvas: Canvas) -> None:
        canvas.raised(self.cells)

    def showEvent(self, event: QShowEvent) -> None:
        """Окно могли открыть не на том мониторе, для которого оно создано."""
        super().showEvent(event)
        self._fit_to_screen()

    def changeEvent(self, event: QEvent) -> None:
        """Окно стало активным или наоборот: заголовок меняет цвет."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            self._title_bar.update()
