"""Отчёт об ответах."""
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..questions import QuestionType
from ..session import AnswerRecord
from ..sources import ChromeTab
from ..text import short

_TYPE_NAMES = {
    QuestionType.SINGLE: "один", QuestionType.MULTI: "несколько", QuestionType.TEXT: "ввод", QuestionType.SELECT: "список",
    QuestionType.MATCH: "сопост.", QuestionType.ORDER: "порядок", QuestionType.MATCH_DRAG: "сопост.", QuestionType.PAIRS: "пары",
}


@dataclass(frozen=True)
class Report:
    """Чем кончился прогон. summary — коротко, для консоли; text — полностью, для файла."""
    tab: ChromeTab                 # вкладка с тестом
    answers: list[AnswerRecord]
    steps: Any                     # журнал шагов browser-use (AgentHistoryList) или None
    score: str                     # результат на странице; '' — не найден
    seconds: float
    finished_at: time.struct_time = field(default_factory=time.localtime)

    @property
    def shown_score(self) -> str:
        return self.score or "не найден"

    @property
    def summary(self) -> str:
        """Ответы по вопросам."""
        rows = [self._answer_row(number, record) for number, record in enumerate(self.answers, 1)]
        final = self.steps.final_result() if self.steps is not None else None
        if final:
            rows.append(f"Итог: {final}")
        return "\n".join(rows) or "Ответов нет."

    @property
    def text(self) -> str:
        """Всё: тест, результат, ответы и что модель писала на каждом шаге."""
        header = (f"Тест: {self.tab.title}\nСсылка: {self.tab.url}\n"
                  f"Дата: {time.strftime('%d.%m.%Y %H:%M', self.finished_at)}\nРезультат на странице: {self.shown_score}\n\n")
        steps = self._step_rows()
        return header + self.summary + ("\n\n===== ХОД РЕШЕНИЯ ПО ШАГАМ =====\n\n" + "\n\n".join(steps) if steps else "")

    def save(self, path: Path) -> None:
        path.write_text(self.text, encoding="utf-8")

    @staticmethod
    def _answer_row(number: int, record: AnswerRecord) -> str:
        notes = []
        if record.was_searched:
            notes.append("искал в интернете")
        if "сам" in record.after:
            notes.append("автопереход")
        elif "нажал" in record.after:
            notes.append("нажата «Далее»")
        name = _TYPE_NAMES.get(record.type, record.type.value)
        return (f"{number:>2}. [{name}] {short(record.question)}\n    ОТВЕТ: {' | '.join(record.values)}"
                + (f"   ({', '.join(notes)})" if notes else ""))

    def _step_rows(self) -> list[str]:
        if self.steps is None:
            return []
        return [f"Шаг {number}: {memory}" for number, thought in enumerate(self.steps.model_thoughts(), 1)
                if (memory := getattr(thought, "memory", None))]
