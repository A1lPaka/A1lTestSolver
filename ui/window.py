"""Окно без системной рамки: рамку и заголовок рисуем сами."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QHideEvent, QScreen, QShowEvent
from PySide6.QtWidgets import QApplication

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.height_animation import HeightAnimation
from ui.pixel_widget import PixelWidget
from ui.screen_fit import fit_to_screen
from ui.theme import Win98Theme
from ui.widgets.title_bar import TitleBar

FLAT_HEIGHT = 1    # до какой высоты сплющивается окно, в пикселях


class Win98Window(PixelWidget):
    """Пустое окно. Наследник говорит, сколько места нужно (content_height), и расставляет детали (arrange_content)."""

    def __init__(self, theme: Win98Theme, title: str) -> None:
        super().__init__(None, theme)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(title)
        self._zoomed_for = self._look_at_screen()    # под какой экран подобран размер
        self._watched: QScreen | None = None         # за чьим масштабом следит, пока открыто
        self._animation = HeightAnimation(self)
        self._animation.finished.connect(self._on_animation_end)
        self._is_collapsing = False
        self._title_bar = TitleBar(self, title)
        self._title_bar.close_clicked.connect(self.collapse)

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

    def change_height(self) -> None:
        """Содержимого стало больше или меньше: открытое окно плавно растёт вверх или опускается, низ на месте."""
        if not self.isVisible():
            self.fit_to_content()
        elif not self._is_collapsing:    # сжимается в трей: размер ему вернёт следующее открытие
            self._animation.stop()
            start, end = self.height(), self.preferred_size().height * self.theme.zoom
            self.setMinimumHeight(min(start, end))
            self.setMaximumHeight(max(start, end))
            self.arrange(self.cells)
            self._animation.play(start, end)

    # --- показать ---

    def bring_to_front(self) -> None:
        """Показывает окно над треем и поверх других. Из трея оно вырастает, а открытое просто выходит вперёд."""
        if not self.isVisible():
            self._appear(FLAT_HEIGHT)
        elif self._is_collapsing:    # передумали: щёлкнули по значку, пока окно сжималось
            self._appear(self.height())
        else:
            self._show_above_tray()

    def open_instead_of(self, other: "Win98Window") -> None:
        """Сменяет другое окно. Низ у всех окон на одном месте, поэтому новое вырастает вверх из прежнего."""
        self._appear(other.height() if other.isVisible() else FLAT_HEIGHT)
        other.close()    # сначала открыть новое: если закрыть единственное окно, витрина завершится

    def _appear(self, start: int) -> None:
        """Открывает окно высотой start и растит до полной. Если полная меньше, расти некуда: сразу целое."""
        self._make_whole()
        if start < self.height():
            self.setMinimumHeight(start)
            self.resize(self.width(), start)    # открыться сразу маленьким, иначе окно мигнёт во весь рост
        self._show_above_tray()
        full = self.maximumHeight()    # после показа: размер мог подстроиться под монитор
        if start < full:
            self.setMinimumHeight(start)
            self._animation.play(start, full)

    def _show_above_tray(self) -> None:
        self._move_above_tray()
        self.showNormal()
        self._move_above_tray()    # при показе размер мог подстроиться под монитор
        self.raise_()
        self.activateWindow()

    def collapse(self) -> None:
        """Та же анимация, что при появлении, только обратно: верх опускается к трею, и окно прячется."""
        if not self._is_collapsing:
            self._is_collapsing = True
            self.setMinimumHeight(FLAT_HEIGHT)
            self._animation.play(self.height(), FLAT_HEIGHT)

    def _on_animation_end(self) -> None:
        if self._is_collapsing:
            self.close()
        else:
            self._make_whole()
            self._move_above_tray()

    def _make_whole(self) -> None:
        """Останавливает анимацию и возвращает окну полный размер."""
        self._stop_animation()
        self.fit_to_content()

    def _stop_animation(self) -> None:
        self._animation.stop()
        self._is_collapsing = False

    def _move_above_tray(self) -> None:
        """Правый нижний угол главного монитора, где часы. Место панели задач Windows уже вычла."""
        free = QApplication.primaryScreen().availableGeometry()
        margin = self.theme.sizes.screen_margin * self.theme.zoom
        self.move(free.x() + free.width() - self.width() - margin,
                  max(free.y(), free.y() + free.height() - self.height() - margin))

    def _look_at_screen(self) -> tuple[QScreen, float, int]:
        """Всё, от чего зависит размер окна: монитор, масштаб Windows и свободная высота."""
        screen = self.screen()
        return screen, screen.logicalDotsPerInch(), screen.availableGeometry().height()

    def _fit_to_screen(self) -> None:
        """Другой монитор, другой масштаб или окно не помещается: размеры и рамки подбираются заново."""
        now, height = self._look_at_screen(), self.preferred_size().height
        is_too_tall = (height + self.theme.sizes.screen_margin) * self.theme.zoom > now[2]
        if now != self._zoomed_for or is_too_tall:
            self._zoomed_for = now
            theme = fit_to_screen(self.theme, self.screen(), height)
            if theme.zoom != self.theme.zoom:
                self.apply_theme(theme)

    def _watch_screen(self) -> None:
        """Масштаб Windows могут поменять, пока окно открыто."""
        screen = self.screen()
        if screen is not self._watched:
            self._watched = screen
            screen.logicalDotsPerInchChanged.connect(self._on_screen_change)
            screen.availableGeometryChanged.connect(self._on_screen_change)

    def _on_screen_change(self) -> None:
        """Спрятанное окно подстроится, когда его откроют."""
        if self.isVisible() and not self._is_collapsing and self._look_at_screen() != self._zoomed_for:
            self._make_whole()
            self._fit_to_screen()
            self._move_above_tray()

    # --- вид ---

    def arrange(self, area: Area) -> None:
        sizes = self.theme.sizes
        # Пока высота меняется, детали стоят на своих местах: окно их только открывает или закрывает.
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
        self._watch_screen()
        self._fit_to_screen()

    def hideEvent(self, event: QHideEvent) -> None:
        """Размер здесь не вернуть: Qt потом откроет окно не на том месте. Его возвращает следующее открытие."""
        super().hideEvent(event)
        self._stop_animation()
