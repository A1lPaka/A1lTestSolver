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
            self._write_to_console(text)
        try:
            self._file.write(_COLORS_RE.sub("", text))
            self._file.flush()
        except Exception:
            pass
        return len(text)

    def _write_to_console(self, text: str) -> None:
        """Вывод, перенаправленный в файл или другую программу, часто не знает значков вроде 🙋: ставим вместо них «?»."""
        try:
            self._console.write(text)
        except UnicodeEncodeError:
            encoding = self._console.encoding
            self._console.write(text.encode(encoding, "replace").decode(encoding))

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
        self._file: TextIO | None = None
        self._console: tuple[Any, Any] = (None, None)   # stdout и stderr, какими они были до start

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self.path, "a", encoding="utf-8", buffering=1)
        self._handler = logging.StreamHandler(self._file)
        self._handler.setFormatter(_PlainFormatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s", "%H:%M:%S"))
        self._handler.setLevel(self._level)
        self.attach()
        self._console = sys.stdout, sys.stderr
        sys.stdout = _ConsoleCopy(sys.stdout, self._file)
        sys.stderr = _ConsoleCopy(sys.stderr, self._file)

    def stop(self) -> None:
        """Закрывает файл. Нужно окну: оно проводит несколько тестов подряд, и у каждого должен быть свой лог."""
        if self._file is None:
            return
        sys.stdout, sys.stderr = self._console
        for logger in self._loggers():
            logger.removeHandler(self._handler)
        self._file.close()
        self._file = self._handler = None

    def add_line(self, text: str) -> None:
        """Дописывает строку в уже закрытый лог."""
        with open(self.path, "a", encoding="utf-8") as file:
            file.write(f"{time.strftime('%H:%M:%S')} {text}\n")

    def attach(self) -> None:
        """Подключает файл ко всем логам программы. Повторить после создания агента: browser-use заводит новые."""
        if self._handler is None:
            return
        for logger in self._loggers():
            if self._handler not in logger.handlers and (logger is logging.root or not logger.propagate):
                logger.addHandler(self._handler)

    @staticmethod
    def _loggers() -> list[logging.Logger]:
        named = logging.root.manager.loggerDict.values()
        return [logging.root, *(logger for logger in named if isinstance(logger, logging.Logger))]
