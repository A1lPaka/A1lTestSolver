"""Окно видно, только пока оно в фокусе: щёлкнули мимо — прячется в трей."""
import time

from PySide6.QtCore import QObject, QTimer

from ui.window import Win98Window

JUST_NOW = 0.4             # сек: щелчок по значку сначала отнимает у окна фокус и только потом приходит сам
BROWSER_SETTLES_MS = 3000  # Chrome открывает порт раньше, чем своё окно, и окно ещё успеет забрать фокус


class AutoHide(QObject):
    """Прячет окна, потерявшие фокус. Пока открывается браузер, не мешает: фокус забирает он, а не человек."""

    def __init__(self, windows: list[Win98Window]) -> None:
        super().__init__()
        self._windows = windows
        self._is_paused = False
        self._hidden_at = float("-inf")
        self._resume_timer = QTimer(self, singleShot=True, interval=BROWSER_SETTLES_MS)
        self._resume_timer.timeout.connect(self._return_focus)
        for window in windows:
            window.focus_lost.connect(self._hide)

    @property
    def just_hid(self) -> bool:
        """Окно спряталось только что: значит, щёлкнули по значку, чтобы его закрыть, а не открыть."""
        return time.monotonic() - self._hidden_at < JUST_NOW

    def pause(self) -> None:
        self._resume_timer.stop()
        self._is_paused = True

    def resume(self) -> None:
        self._resume_timer.stop()
        self._is_paused = False

    def resume_when_browser_settles(self) -> None:
        """Браузер открылся: дать ему показать своё окно, потом вернуть фокус нашему."""
        if self._is_paused:
            self._resume_timer.start()

    def _return_focus(self) -> None:
        self.resume()
        for window in self._windows:
            if window.isVisible():
                window.bring_to_front()

    def _hide(self) -> None:
        if self._is_paused:
            return
        self._hidden_at = time.monotonic()
        for window in self._windows:
            window.close()
