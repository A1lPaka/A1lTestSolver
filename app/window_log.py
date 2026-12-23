"""Лог самого окна. У программы нет консоли, и без него ошибки окна терялись бы."""
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType

_MAX_BYTES = 500_000


def start_window_log(folder: Path) -> None:
    """Пишет предупреждения и ошибки в logs/window.log. Ход теста — в отдельных файлах run_*.log, см. RunLog."""
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(folder / "window.log", maxBytes=_MAX_BYTES, backupCount=1, encoding="utf-8")
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s"))
    logging.root.addHandler(handler)
    sys.excepthook = _log_error


def _log_error(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    """Сюда попадает всё, что никто не поймал, в том числе ошибки в нажатиях кнопок."""
    logging.critical("Ошибка в окне", exc_info=(kind, error, trace))
