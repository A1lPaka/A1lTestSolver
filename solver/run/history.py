"""Журнал всех прогонов: дата, название и ссылка на тест, результат. Открывается в Excel."""
import csv
import re
from dataclasses import dataclass
from pathlib import Path

# поле записи → столбец в файле
_COLUMNS = {"date": "Дата", "time": "Время", "title": "Тест", "url": "Ссылка", "score": "Результат",
            "answers": "Ответов", "seconds": "Длительность, с", "log_name": "Лог"}


@dataclass(frozen=True)
class RunRecord:
    """Один прогон теста: строка журнала."""
    date: str
    time: str
    title: str
    url: str
    score: str
    answers: str
    seconds: str
    log_name: str


def _same_test_key(url: str | None) -> str:
    """Ссылка без хвоста (#, utm-метки) — чтобы один тест узнавался при повторном запуске."""
    url = (url or "").split("#")[0]
    url = re.sub(r"[?&](utm_[^=&]+|yclid|gclid|fbclid)=[^&]*", "", url)
    return url.rstrip("/?&").lower()


class RunHistory:
    """Читает и дописывает журнал."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def runs_of(self, url: str) -> list[RunRecord]:
        """Прошлые прогоны этого теста."""
        if not self._path.exists():
            return []
        try:
            with open(self._path, encoding="utf-8-sig", newline="") as file:
                rows = [row for row in csv.DictReader(file, delimiter=";")
                        if _same_test_key(row.get("Ссылка", "")) == _same_test_key(url)]
        except Exception:
            return []
        return [RunRecord(**{field: row.get(column) for field, column in _COLUMNS.items()}) for row in rows]

    def set_score(self, log_name: str, score: str) -> None:
        """Вписывает балл в уже готовую строку: его узнали позже. Файл занят (открыт в Excel) — будет ошибка."""
        with open(self._path, encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file, delimiter=";")
            rows, columns = list(reader), reader.fieldnames
        for row in rows:
            if row.get(_COLUMNS["log_name"]) == log_name:
                row[_COLUMNS["score"]] = score
        # сначала новый файл рядом: если запись прервётся, старый журнал останется целым
        fresh = self._path.with_name(self._path.name + ".new")
        with open(fresh, "w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=columns, delimiter=";")
            writer.writeheader()
            writer.writerows(rows)
        try:
            fresh.replace(self._path)
        except OSError:
            fresh.unlink(missing_ok=True)
            raise

    def add(self, record: RunRecord) -> None:
        """Дописывает прогон. Файл занят (открыт в Excel) — будет ошибка."""
        is_new = not self._path.exists()
        # utf-8-sig только в начале нового файла: по этой метке Excel узнаёт русские буквы
        with open(self._path, "a", encoding="utf-8-sig" if is_new else "utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(_COLUMNS.values()), delimiter=";")
            if is_new:
                writer.writeheader()
            writer.writerow({column: getattr(record, field) for field, column in _COLUMNS.items()})
