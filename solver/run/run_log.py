"""Полный лог запуска: по нему ищем ошибки, поэтому в файл попадает всё, что было на экране."""
import logging
import re
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from .settings import Settings

_COLORS_RE = re.compile(r"\x1b\[[0-9;]*m")   # цвета консоли: в файле это мусор


class _PlainFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _COLORS_RE.sub("", super().format(record))


class _ConsoleCopy:
    """Всё, что печатается в консоль (print, input), — ещё и в файл лога. У программы с окном консоли нет (None):
    тогда только в файл."""

    def __init__(self, console: TextIO | None, file: TextIO) -> None:
        self._console, self._file = console, file

    def write(self, text: str) -> int:
        if self._console is not None:
            self._console.write(text)
        try:
            self._file.write(_COLORS_RE.sub("", text))
            self._file.flush()
        except Exception:
            pass
        return len(text)

    def flush(self) -> None:
        if self._console is not None:
            self._console.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._file if self._console is None else self._console, name)


class RunLog:
    """Файл logs/run_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.log, свой у каждого запуска."""

    def __init__(self, settings: Settings) -> None:
        self._level = logging.DEBUG if settings.is_debug_log else logging.INFO
        self.path: Path = settings.log_dir / time.strftime("run_%Y-%m-%d_%H-%M-%S.log")
        self._handler: logging.Handler | None = None

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = open(self.path, "a", encoding="utf-8", buffering=1)
        self._handler = logging.StreamHandler(file)
        self._handler.setFormatter(_PlainFormatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s", "%H:%M:%S"))
        self._handler.setLevel(self._level)
        self.attach()
        sys.stdout = _ConsoleCopy(sys.stdout, file)
        sys.stderr = _ConsoleCopy(sys.stderr, file)

    def attach(self) -> None:
        """Подключает файл ко всем логам программы. Повторить после создания агента: browser-use заводит новые."""
        if self._handler is None:
            return
        separate = [logger for logger in logging.root.manager.loggerDict.values()
                    if isinstance(logger, logging.Logger) and not logger.propagate]
        for logger in [logging.getLogger(), *separate]:
            if self._handler not in logger.handlers:
                logger.addHandler(self._handler)
