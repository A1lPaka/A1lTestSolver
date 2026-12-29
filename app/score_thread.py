"""Ожидание балла в своём потоке: тест завершён, окно открыто, человек сдаёт тест сам."""
import asyncio

from PySide6.QtCore import QThread, Signal

from solver.run.score_watch import ScoreWatch


class ScoreThread(QThread):
    """Один объект — один тест."""
    found = Signal(str)    # балл; не дождались — сигнала не будет

    def __init__(self, watch: ScoreWatch) -> None:
        super().__init__()
        self._watch = watch

    def run(self) -> None:
        """Это выполняется в отдельном потоке."""
        score = asyncio.run(self._watch.run())
        if score:
            self.found.emit(score)

    def stop(self) -> None:
        """Просит перестать и не ждёт: отключение от Chrome занимает доли секунды."""
        self._watch.stop()
