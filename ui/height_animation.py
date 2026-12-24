"""Анимация высоты: окно вырастает из трея или из прежнего окна и сжимается обратно в трей."""
from PySide6.QtCore import QEasingCurve, QRect, QVariantAnimation
from PySide6.QtWidgets import QWidget

DURATION_MS = 150


class HeightAnimation(QVariantAnimation):
    """Меняет высоту окна, низ стоит на месте. Когда закончит сама, придёт сигнал finished, а после stop() — нет."""

    def __init__(self, window: QWidget) -> None:
        super().__init__()
        self._window = window
        self.setDuration(DURATION_MS)

    @property
    def is_running(self) -> bool:
        return self.state() is QVariantAnimation.State.Running

    def play(self, start: int, end: int) -> None:
        """Высоты в пикселях экрана."""
        self.stop()    # крестик могли нажать, пока окно ещё росло
        # Растёт быстро и мягко останавливается, а уменьшается ровно наоборот, как запись задом наперёд.
        self.setEasingCurve(QEasingCurve.Type.OutCubic if end > start else QEasingCurve.Type.InCubic)
        self.setStartValue(start)
        self.setEndValue(end)
        self.start()

    def updateCurrentValue(self, height: int) -> None:
        """Qt вызывает это на каждом кадре. Место и высота меняются одним действием, иначе нижний край дрожал бы."""
        if not self.is_running:    # Qt зовёт и заранее, когда задают начало и конец
            return
        now = self._window.geometry()
        self._window.setGeometry(QRect(now.x(), now.y() + now.height() - height, now.width(), height))
