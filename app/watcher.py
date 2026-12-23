"""Наблюдатель: раз в секунду-другую смотрит, что изменилось, и сообщает окну."""
import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal

_NOT_SEEN = object()


class Watcher(QThread):
    """Работает в своём потоке: закрытый Chrome или Ollama отвечают не сразу, и окно бы подвисало."""
    changed = Signal(object)    # что увидел look; приходит, только когда оно стало другим

    def __init__(self, look: Callable[[], Any], period: float) -> None:
        super().__init__()
        self._look = look
        self._period = period    # секунд между взглядами
        self._last: Any = _NOT_SEEN
        self._is_failing = False
        self._stopping = threading.Event()

    def run(self) -> None:
        while not self._stopping.is_set():
            self._look_once()
            self._stopping.wait(self._period)

    def stop(self) -> None:
        """Просит закончить и ждёт. Вызвать перед выходом из программы."""
        self._stopping.set()
        self.wait()

    def _look_once(self) -> None:
        try:
            seen = self._look()
            self._is_failing = False
        except Exception:
            if not self._is_failing:    # не писать в лог одно и то же каждую секунду
                logging.exception("Не удалось узнать, что изменилось")
            self._is_failing = True
            if self._last is not _NOT_SEEN:
                return    # разовый сбой: остаётся то, что видели раньше
            seen = None
        if self._last is _NOT_SEEN or seen != self._last:
            self._last = seen
            self.changed.emit(seen)
