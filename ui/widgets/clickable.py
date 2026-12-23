"""Общее поведение всего, что нажимается: кнопок и галочки."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent

from ui.pixel_widget import PixelWidget


class Clickable(PixelWidget):
    """Нажимается мышью и пробелом. Увёл мышь в сторону и отпустил — нажатия не было, как в Windows."""
    clicked = Signal()

    def __init__(self, parent: PixelWidget) -> None:
        super().__init__(parent)
        self._held = False       # кнопку мыши или пробел держат
        self._is_down = False    # деталь выглядит нажатой
        self._shows_focus = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def is_down(self) -> bool:
        return self._is_down

    @property
    def shows_focus(self) -> bool:
        """Рисовать ли пунктир. Только когда на деталь перешли клавишей Tab: при работе мышью он мешает."""
        return self._shows_focus

    def _set_down(self, is_down: bool) -> None:
        self._is_down = is_down
        self.update()

    def _release(self) -> None:
        was_down = self._is_down
        self._held = False
        self._set_down(False)
        if was_down:
            self.clicked.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._held = True
            self._set_down(True)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._held:
            self._set_down(self.rect().contains(event.position().toPoint()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._held:
            self._release()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() != Qt.Key.Key_Space:
            super().keyPressEvent(event)
        elif not event.isAutoRepeat():
            self._held = True
            self._set_down(True)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() != Qt.Key.Key_Space:
            super().keyReleaseEvent(event)
        elif self._held and not event.isAutoRepeat():
            self._release()

    def focusInEvent(self, event: QFocusEvent) -> None:
        self._shows_focus = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        """Ушли на другую деталь с зажатым пробелом: нажатие отменяется."""
        self._shows_focus = False
        self._held = False
        self._set_down(False)
