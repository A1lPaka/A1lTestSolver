"""Полный лог запуска: по нему ищем ошибки, поэтому в файл попадает всё, что было на экране.

Каждая запись начинается одинаково: время до тысячных и кто действует — «20:17:31.123 [СКРИПТ] …». Остальные её строки
идут с отступом.
"""
import logging
import re
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from .settings import Settings

_COLORS_RE = re.compile(r"\x1b\[[0-9;]*m")   # цвета консоли: в файле это мусор


_SCRIPT = "СКРИПТ"
_LIBRARY = "BROWSER-USE"
_MODEL_LINE_RE = re.compile(r"^\s*(?:🧠|▶️|🎯 Next goal|\S+ Eval:)")   # это browser-use пересказывает ответ модели
_LEVELS = {logging.WARNING: "ВНИМАНИЕ: ", logging.ERROR: "ОШИБКА: ", logging.CRITICAL: "ОШИБКА: "}
_INDENT = " " * 4


def _entry(who: str, text: str, moment: float | None = None) -> str:
    """Запись лога: подпись в первой строке, у остальных отступ."""
    moment = time.time() if moment is None else moment
    start = f"{time.strftime('%H:%M:%S', time.localtime(moment))}.{int(moment * 1000) % 1000:03d} [{who}] "
    first, *rest = text.split("\n")
    return "\n".join([start + first, *(_INDENT + line if line.strip() else "" for line in rest)])


class _Secrets:
    """Имя и школа из настроек: лог показывают другим, чтобы найти ошибку."""

    def __init__(self, settings: Settings) -> None:
        words = [word.strip() for word in (settings.registration_name, settings.registration_school) if word.strip()]
        self._re = re.compile("|".join(map(re.escape, words)), re.I) if words else None

    def hide(self, text: str) -> str:
        return self._re.sub("***", text) if self._re else text


class _SignedFormatter(logging.Formatter):
    """Ставит время и подпись."""

    def __init__(self, secrets: _Secrets) -> None:
        super().__init__("%(message)s")
        self._secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        text = _COLORS_RE.sub("", super().format(record)).strip("\n")
        return _entry(self._who(record, text), _LEVELS.get(record.levelno, "") + self._secrets.hide(text), record.created)

    @staticmethod
    def _who(record: logging.LogRecord, text: str) -> str:
        if record.name == "root":
            return _SCRIPT
        # по файлу, а не по имени: обработчик консоли browser-use переименовывает записи
        if "browser_use" in record.pathname:
            return "МОДЕЛЬ" if _MODEL_LINE_RE.match(text) else _LIBRARY
        return record.name


def _has_text(record: logging.LogRecord) -> bool:
    """browser-use отделяет шаги пустыми записями."""
    return bool(record.getMessage().strip() or record.exc_info)


class _ConsoleCopy:
    """Всё, что печатается в консоль (print, input), — ещё и в файл лога. У программы с окном консоли нет (None):
    тогда только в файл."""

    def __init__(self, console: TextIO | None, file: TextIO, secrets: _Secrets) -> None:
        self._console, self._file, self._secrets = console, file, secrets
        self._is_line_start = True

    def write(self, text: str) -> int:
        if self._console is not None:
            self._write_to_console(text)
        try:
            self._file.write(self._signed(self._secrets.hide(_COLORS_RE.sub("", text))))
            self._file.flush()
        except Exception:
            pass
        return len(text)

    def _signed(self, text: str) -> str:
        """print пишет текст и конец строки по отдельности, поэтому подпись — только в начале строки."""
        body = text.lstrip("\n")
        if not body:
            self._is_line_start = self._is_line_start or bool(text)
            return text
        blank = text[:len(text) - len(body)]
        is_start = self._is_line_start or bool(blank)
        self._is_line_start = body.endswith("\n")
        return blank + (_entry(_SCRIPT, body) if is_start else body)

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
        self._secrets = _Secrets(settings)
        self._handler: logging.Handler | None = None
        self._file: TextIO | None = None
        self._console: tuple[Any, Any] = (None, None)   # stdout и stderr, какими они были до start

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self.path, "a", encoding="utf-8", buffering=1)
        self._handler = logging.StreamHandler(self._file)
        self._handler.setFormatter(_SignedFormatter(self._secrets))
        self._handler.addFilter(_has_text)
        self._handler.setLevel(self._level)
        self.attach()
        self._console = sys.stdout, sys.stderr
        sys.stdout = _ConsoleCopy(sys.stdout, self._file, self._secrets)
        sys.stderr = _ConsoleCopy(sys.stderr, self._file, self._secrets)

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
            file.write(_entry(_SCRIPT, text) + "\n")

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
