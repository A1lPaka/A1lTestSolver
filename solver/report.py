"""Отчёт об ответах, журнал прогонов и полный лог."""
import logging
import os
import re
import sys
import time

from .config import HISTORY_FILE, LOG_DIR
from .text import short


def build_report(history, answers_log: list[dict] | None = None) -> tuple[str, str]:
    """(короткий отчёт по вопросам — в консоль, полный — в файл)."""
    names = {"single": "один", "multi": "несколько", "text": "ввод", "select": "список",
             "match": "сопост.", "order": "порядок", "match_drag": "сопост.", "pairs": "пары"}
    rows = []
    for i, e in enumerate(answers_log or [], start=1):
        flags = []
        if e["searched"]:
            flags.append("искал в интернете")
        if "сам" in e["nav"]:
            flags.append("автопереход")
        elif "нажал" in e["nav"]:
            flags.append("нажата «Далее»")
        q = e["question"].lstrip("…")
        q = short(q)
        rows.append(f"{i:>2}. [{names.get(e['type'], e['type'])}] {q}\n    ОТВЕТ: {' | '.join(e['answer'])}"
                    + (f"   ({', '.join(flags)})" if flags else ""))
    steps = []
    if history is not None:
        steps = [
            f"Шаг {i}: {mem}"
            for i, thought in enumerate(history.model_thoughts(), start=1)
            if (mem := getattr(thought, "memory", None))
        ]
        final = history.final_result()
        if final:
            rows.append(f"Итог: {final}")
    summary = "\n".join(rows) or "Ответов нет."
    full = summary + ("\n\n===== ХОД РЕШЕНИЯ ПО ШАГАМ =====\n\n" + "\n\n".join(steps) if steps else "")
    return summary, full


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class _PlainFormatter(logging.Formatter):
    def format(self, record):
        return _ANSI_RE.sub("", super().format(record))


class _Tee:
    """Всё, что печатается в консоль (print, input), — ещё и в файл лога."""
    def __init__(self, stream, fh):
        self.stream, self.fh = stream, fh

    def write(self, s):
        self.stream.write(s)
        try:
            self.fh.write(_ANSI_RE.sub("", s))
            self.fh.flush()
        except Exception:
            pass
        return len(s)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


_LOG_HANDLER: logging.Handler | None = None


def attach_full_log() -> None:
    """Подключает файл лога ко всем логгерам (в т.ч. browser-use, созданным позже)."""
    if _LOG_HANDLER is None:
        return
    targets = [logging.getLogger()] + [
        lg for lg in logging.root.manager.loggerDict.values()
        if isinstance(lg, logging.Logger) and not lg.propagate
    ]
    for lg in targets:
        if _LOG_HANDLER not in lg.handlers:
            lg.addHandler(_LOG_HANDLER)


_HIST_COLS = ["Дата", "Время", "Тест", "Ссылка", "Результат", "Ответов", "Длительность, с", "Лог"]


def _history_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), HISTORY_FILE)


def _url_key(url: str) -> str:
    """Ссылка без хвоста (#, utm-метки) — чтобы один тест узнавался при повторном запуске."""
    url = (url or "").split("#")[0]
    url = re.sub(r"[?&](utm_[^=&]+|yclid|gclid|fbclid)=[^&]*", "", url)
    return url.rstrip("/?&").lower()


def history_runs(url: str) -> list[dict]:
    """Прошлые прогоны этого теста из журнала."""
    import csv
    path = _history_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return [r for r in csv.DictReader(f, delimiter=";") if _url_key(r.get("Ссылка", "")) == _url_key(url)]
    except Exception:
        return []


def history_add(row: dict) -> None:
    import csv
    path = _history_path()
    new = not os.path.exists(path)
    try:
        with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_HIST_COLS, delimiter=";")
            if new:
                w.writeheader()
            w.writerow({k: row.get(k, "") for k in _HIST_COLS})
    except Exception as e:
        print(f"Не удалось записать журнал прогонов ({e}).")


def setup_full_log() -> str:
    global _LOG_HANDLER
    folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), LOG_DIR)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("run_%Y-%m-%d_%H-%M-%S.log"))
    fh = open(path, "a", encoding="utf-8", buffering=1)
    _LOG_HANDLER = logging.StreamHandler(fh)
    _LOG_HANDLER.setFormatter(_PlainFormatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s", "%H:%M:%S"))
    _LOG_HANDLER.setLevel(logging.DEBUG if os.environ.get("TESTOBOT_DEBUG") else logging.INFO)
    attach_full_log()
    sys.stdout = _Tee(sys.stdout, fh)
    sys.stderr = _Tee(sys.stderr, fh)
    return path
