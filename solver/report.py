"""Отчёт об ответах, журнал прогонов, полный лог и чтение балла со страницы."""
import asyncio
import logging
import os
import re
import sys
import time

from .config import HISTORY_FILE, LOG_DIR
from .page_js import _DEEP_ALLTEXT_JS, _DEEP_TEXT_JS
from .page_phrases import RESULT_PAGE_RE, SCORE_RE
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


async def read_score(driver) -> str:
    """Результат со страницы теста («64.29%», «19 баллов», «Правильных ответов: 9 из 14»), если он виден."""
    if not driver.ready:
        return ""
    for _ in range(6):  # после «Отправить» сайт может считать результат несколько секунд
        s = await _read_score_once(driver)
        if s:
            return s
        await asyncio.sleep(2)
    if driver.score_seen:
        return driver.score_seen   # страница после finish_test перезагрузилась — берём замеченный раньше
    try:   # в полный лог — начало страницы, чтобы было видно, как сайт пишет результат
        t = await asyncio.wait_for(driver.page.evaluate(
            "(l) => (" + _DEEP_TEXT_JS + ")(l) + ' ||| ' + (" + _DEEP_ALLTEXT_JS + ")(l)", 600), 3)
        logging.info("Результат не распознан. Начало страницы: %s", " ".join(t.split()))
    except Exception:
        pass
    return ""


async def _read_score_once(driver) -> str:
    for frame in ([driver._test_frame] if driver._test_frame else []) + driver._frames():
        try:
            if frame.is_detached():
                continue
            t = await asyncio.wait_for(frame.evaluate(_DEEP_TEXT_JS, 20000), 3)
            if not SCORE_RE.search(t) or not RESULT_PAGE_RE.search(t):
                t += "\n" + await asyncio.wait_for(frame.evaluate(_DEEP_ALLTEXT_JS, 40000), 3)
        except Exception:
            continue
        per_q = re.findall(r"балл\w*\s*:?\s*(\d+(?:[.,]\d+)?)\s*из\s*(\d+(?:[.,]\d+)?)", t, re.I)
        if not RESULT_PAGE_RE.search(t) and len(per_q) < 2:
            continue
        found = []
        # таблица итога: «Количество баллов (правильных ответов) 26 Максимально возможное количество баллов 28 Процент 92.86»
        flat = " ".join(t.split())
        tb = re.search(r"(?:набрано|количество)\s+баллов[^\d]{0,40}?(\d+(?:[.,]\d+)?)\D{0,30}?максимальн[^\d]{0,50}?(\d+(?:[.,]\d+)?)", flat, re.I)
        if tb:
            pc = re.search(r"процент\w*[^\d]{0,30}?(\d{1,3}(?:[.,]\d{1,2})?)", flat[tb.end():tb.end() + 80], re.I)
            return f"{tb.group(1)} из {tb.group(2)} баллов" + (f" ({pc.group(1)}%)" if pc else "")
        if len(per_q) >= 2:
            # разбор по вопросам («Баллов: 1 из 1», «Баллов: 0 из 1») без общего итога — складываем сами
            got = sum(float(a.replace(",", ".")) for a, _ in per_q)
            mx = sum(float(b.replace(",", ".")) for _, b in per_q)
            if 0 < mx and not any(re.search(r"\d+\s*из\s*\d+", s) and float(re.findall(r"из\s*(\d+)", s)[0]) >= mx
                                  for s in [" ".join(x.group(0).split()) for x in SCORE_RE.finditer(t)]):
                found.append(f"{got:g} из {mx:g} баллов (сумма по вопросам)")
        near, other = [], []
        for m in SCORE_RE.finditer(t):
            s = " ".join(m.group(0).split())
            if re.fullmatch(r"\d+\s*балл\w*\s*из\s*1", s) or s in found or s in near or s in other:
                continue   # «1 балл из 1» одного вопроса — не итог
            # на одностраничном тесте вопросы остаются на экране: «100%» в варианте ответа — не итог
            ctx = t[max(0, m.start() - 70):m.start()]
            (near if re.search(r"результат|правильн|верн|набрал|балл|ответил|итог|score", ctx + s, re.I) else other).append(s)
        found += near or other
        if found:
            return ", ".join(found[:3])
        if RESULT_PAGE_RE.search(t) or re.search(r"результат", t, re.I):
            # тест-личность: итог — не баллы, а текст («Ваша идеология — либерализм», «Ты — Блум», «Ваш тип: …»)
            for m in re.finditer(r"(?<!\w)(?:ваш[аеи]?|тво[йяеи]|вы|ты)\s+(?:[а-яё\-]+\s+){0,2}?[—:–-]\s*([^\n.!?|]{2,80})", t, re.I):
                if not re.search(r"имя|ответ|ошибк|email|почт|телефон|возраст|класс", m.group(0), re.I):
                    return " ".join(m.group(0).split())
            # заголовок «Результат» / «Ваш результат», а под ним — имя итога («Дафна») и описание
            lines = [x.strip() for x in t.splitlines() if x.strip()]
            for i, x in enumerate(lines[:-1]):
                if re.fullmatch(r"(?:ваш|твой)?\s*результат\s*:?", x, re.I):
                    name = lines[i + 1]
                    if 1 < len(name) <= 60 and not re.search(r"\d|показать|пройти|ответ|результат", name, re.I):
                        desc = lines[i + 2] if i + 2 < len(lines) else ""
                        desc = re.split(r"(?<=[.!?])\s", desc)[0][:120] if len(desc) > 20 else ""
                        return name + (f" — {desc}" if desc and not desc.startswith(name + " ") else
                                       f" — {desc[len(name):].lstrip(' -—–')}" if desc else "")
    return ""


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
