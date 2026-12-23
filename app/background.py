"""Мелкие дела вне потока окна: диск или запуск браузера могут задержаться, а окно не должно подвисать."""
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal

Work = Callable[[], None]


class Background(QObject):
    """Делает дела в одном отдельном потоке, строго по очереди: последнее сохранение настроек всегда остаётся последним."""
    _failed = Signal(object)    # что вызвать в потоке окна

    def __init__(self) -> None:
        super().__init__()
        self._worker = ThreadPoolExecutor(max_workers=1)
        self._failed.connect(self._call)

    def do(self, work: Work, on_error: Work | None = None) -> None:
        """Сразу возвращается. on_error вызывается уже в потоке окна: трогать детали окна можно только из него."""
        self._worker.submit(self._try, work, on_error)

    def stop(self) -> None:
        """Ждёт, пока начатое закончится. Вызвать перед выходом из программы."""
        self._worker.shutdown()

    def _try(self, work: Work, on_error: Work | None) -> None:
        try:
            work()
        except Exception:
            logging.exception("Не удалось дело в фоне")
            if on_error is not None:
                self._failed.emit(on_error)

    def _call(self, on_error: Work) -> None:
        on_error()
