"""Анимация: новое окно вырастает из прежнего."""
from PySide6.QtCore import QEasingCurve, QRect, QVariantAnimation
from PySide6.QtWidgets import QWidget

DURATION_MS = 150


class WindowGrowth(QVariantAnimation):
    """Растит окно вверх: низ стоит на месте, меняется только высота. Когда закончит, придёт сигнал finished."""

    def __init__(self, window: QWidget) -> None:
        super().__init__()
        self._window = window
        self.setDuration(DURATION_MS)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)    # быстро начинает и мягко останавливается

    @property
    def is_running(self) -> bool:
        return self.state() is QVariantAnimation.State.Running

    def grow(self, start: int, end: int) -> None:
        """Высоты в пикселях экрана."""
        self.setStartValue(start)
        self.setEndValue(end)
        self.start()

    def updateCurrentValue(self, height: int) -> None:
        """Qt вызывает это на каждом кадре. Место и высота меняются одним действием, иначе нижний край дрожал бы."""
        if not self.is_running:    # Qt зовёт и заранее, когда задают начало и конец
            return
        now = self._window.geometry()
        self._window.setGeometry(QRect(now.x(), now.y() + now.height() - height, now.width(), height))
