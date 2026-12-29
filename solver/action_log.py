"""Подписи в логе: кто действует. Обычный logging.info — это сам скрипт, у остальных свой журнал с именем.

RunLog ставит имя в начало строки: [СКРИПТ], [МОДЕЛЬ], [GOOGLE], [ПОИСК], [BROWSER-USE].
"""
import logging
import re

MODEL = logging.getLogger("МОДЕЛЬ")     # что думает и пишет модель
GOOGLE = logging.getLogger("GOOGLE")    # разговор с режимом ИИ
SEARCH = logging.getLogger("ПОИСК")     # обычный поиск и чтение сайтов

# Playwright пишет настоящую причину не в первой строке, а ниже, в журнале попыток
_REASON_RE = re.compile(r"intercepts pointer events|not visible|not enabled|not stable|outside of the viewport|"
                        r"not attached|detached|did not find|resolved to 0", re.I)


def why(error: BaseException) -> str:
    """Причина ошибки одной строкой."""
    lines = [line.strip(" -") for line in (str(error) or repr(error)).splitlines() if line.strip()]
    reason = next((line for line in lines[1:] if _REASON_RE.search(line)), "")
    return lines[0][:160] + (f" — {reason[:200]}" if reason else "")


def listed(texts: list[str], limit: int = 60) -> str:
    """«А» | «Б» | «В»; длинные обрезаются."""
    return " | ".join(f"«{text if len(text) <= limit else text[:limit] + '…'}»" for text in texts) or "—"


class ChangeLog:
    """Пишет, только если текст новый: страницу читают много раз в секунду, и повторы засорили бы лог."""

    def __init__(self) -> None:
        self._last = ""

    def tell(self, text: str) -> None:
        if text != self._last:
            self._last = text
            logging.info("%s", text)
