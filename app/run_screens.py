"""Окна одного теста: ход, итог и ответы остановленного теста."""
from PySide6.QtCore import QObject, Signal

from solver.events import (
    AnswerGiven, ErrorHappened, Event, Finished, HelpNeeded, HumanDone, HumanNeeded, Outcome, QuestionShown, StageStarted,
)
from ui.report_window import ReportWindow
from ui.run_window import RunWindow
from ui.theme import Win98Theme
from ui.window import Win98Window

REMINDER = "Проверьте и сами нажмите «Сдать тест»"
UNKNOWN_ERROR = "Неизвестная ошибка, подробности в папке logs."


class RunScreens(QObject):
    """Переводит события агента в то, что видит человек, и решает, какое из этих окон сейчас нужно."""
    left = Signal()    # итог посмотрели, можно вернуться к настройкам

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__()
        self.progress = RunWindow(theme)
        self.progress.back_clicked.connect(self.left)
        self.answers = ReportWindow(theme, REMINDER)
        self.answers.back_clicked.connect(self.left)
        self.notice = "", ""    # чем кончился тест: заголовок и текст, одинаковые в окне и в уведомлении Windows
        self._current: Win98Window | None = None
        self._forget()

    @property
    def current(self) -> Win98Window | None:
        """Окно, которое сейчас нужно. None — теста нет, и показывать здесь нечего."""
        return self._current

    def begin(self) -> None:
        self._forget()
        self.progress.show_start()
        self._current = self.progress

    def close_report(self) -> None:
        self._current = None

    def show_event(self, event: Event) -> None:
        match event:
            case StageStarted(stage):
                self._stage = stage.value
                self.progress.show_stage(self._stage)
            case QuestionShown(number, text):
                self._numbers[text] = number
                self.progress.show_question(number)
            case AnswerGiven(question, values):
                self._answer = self._numbers.get(question, ""), "\n".join(values)
                self.progress.show_answer(*self._answer)
            case HumanNeeded(text):
                self.progress.show_request(text)
            case HumanDone():
                self.progress.show_stage(self._stage)
                self.progress.show_answer(*self._answer)
            case HelpNeeded(text):
                self._warnings.append(text)
            case ErrorHappened(text):
                self._errors.append(text)
            case Finished():
                self._show_report(event)

    def _forget(self) -> None:
        """Новый тест: от прошлого ничего не остаётся."""
        self._numbers: dict[str, str] = {}    # номер вопроса по его тексту: в событии с ответом номера нет
        self._stage = ""
        self._answer = "", ""               # номер вопроса и последний ответ: вернуть их после просьбы о помощи
        self._warnings: list[str] = []
        self._errors: list[str] = []

    def _show_report(self, event: Finished) -> None:
        if event.outcome is Outcome.FAILED:
            self._show_end("Ошибка", "Тест прерван ошибкой", self._errors or [UNKNOWN_ERROR])
        elif event.outcome is Outcome.DONE:
            self._show_end("Готово", "Тест завершён", [*self._warnings, f"{REMINDER}."])
        elif event.summary:
            self.answers.show_text("\n\n".join(self._answer_parts(event)))
            self._current = self.answers
        else:
            self._current = None    # остановили до первого вопроса: ответов нет, сразу к настройкам

    def _show_end(self, heading: str, title: str, lines: list[str]) -> None:
        """Окно хода остаётся на месте и говорит, чем всё кончилось."""
        self.notice = title, "\n".join(lines)
        self.progress.show_finished(heading, "\n".join([f"{title}.", *lines]))

    def _answer_parts(self, event: Finished) -> list[str]:
        if not event.summary:
            return []
        score = [f"Результат на странице: {event.score}"] if event.score else []
        return score + self._warnings + [event.summary]
