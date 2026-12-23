"""Ожидание в проверках окна: пока ждём, сигналы из других потоков доходят."""
import time
from collections.abc import Callable

from PySide6.QtTest import QTest


def wait_for(is_ready: Callable[[], bool], seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while not is_ready() and time.monotonic() < deadline:
        QTest.qWait(10)
    return is_ready()
