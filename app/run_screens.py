"""Окна одного теста: ход, итог и ответы остановленного теста."""
from PySide6.QtCore import QObject, Signal

from solver.events import (
    AnswerGiven, ErrorHappened, Event, Finished, HelpNeeded, HumanChoice, HumanDone, HumanNeeded, Outcome, QuestionShown,
    SearchDone, SearchStarted, Stage, StageStarted, ThinkingDone, ThinkingStarted,
)
from ui.avatar import Avatar
from ui.avatar_window import AvatarWindow
from ui.report_window import ReportWindow
from ui.run_window import RunWindow
from ui.theme import Win98Theme
from ui.window import Win98Window

REMINDER = "Проверьте и сами нажмите «Сдать тест»"
UNKNOWN_ERROR = "Неизвестная ошибка, подробности в папке logs."


class RunScreens(QObject):
    """Переводит события агента в то, что видит человек, и решает, какое из этих окон сейчас нужно."""
    stop_clicked = Signal()
    choice_made = Signal(object)    # HumanChoice: что решил человек
    left = Signal()    # итог посмотрели, можно вернуться к настройкам

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__()
        self._plain = RunWindow(theme)
        self._with_avatar = AvatarWindow(theme)
        for window in (self._plain, self._with_avatar):
            window.stop_clicked.connect(self.stop_clicked)
            window.choice_clicked.connect(self._on_choice)
            window.back_clicked.connect(self.left)
        self.progress: RunWindow = self._plain    # какое из двух показываем, решает галочка «Аватар»
        self.answers = ReportWindow(theme, REMINDER)
        self.answers.back_clicked.connect(self.left)
        self.notice = "", ""    # чем кончился тест: заголовок и текст, одинаковые в окне и в уведомлении Windows
        self._current: Win98Window | None = None
        self._forget()

    @property
    def current(self) -> Win98Window | None:
        """Окно, которое сейчас нужно. None — теста нет, и показывать здесь нечего."""
        return self._current

    def begin(self, avatar: Avatar | None, is_google: bool = False) -> None:
        """avatar: None — без аватара, обычное окно хода. is_google — отвечает Google, а не модель."""
        self._forget()
        self.progress = self._with_avatar if avatar else self._plain
        if avatar:
            self._with_avatar.show_avatar(avatar, is_google)
        self.progress.show_start()
        self._current = self.progress

    def close_report(self) -> None:
        self._current = None

    def show_event(self, event: Event) -> None:
        match event:
            case StageStarted(stage):
                self._stage = stage.value
                self.progress.show_stage(self._stage)
                self._set_working(stage is Stage.SOLVING)
            case QuestionShown(number, text):
                self._numbers[text] = number
                self.progress.show_question(number)
                self._tell_news()
            case AnswerGiven(question, values):
                self._answer = self._numbers.get(question, ""), "\n".join(values)
                self.progress.show_answer(*self._answer)
                self._tell_news()
            case SearchStarted() | SearchDone():
                self.progress.show_search(isinstance(event, SearchStarted))
                self._tell_news()
            case ThinkingStarted() | ThinkingDone():
                self._tell_news()
            case HumanNeeded(text):
                self._choices = event.choices
                self.progress.show_request(text, tuple(choice.value for choice in event.choices))
                self._set_working(False)    # пока ждём человека, работа стоит
                self.progress.show_call(True)
            case HumanDone():
                self.progress.show_call(False)
                self._set_working(self._stage == Stage.SOLVING.value)    # о конспекте спрашивают ещё до решения
                self.progress.show_stage(self._stage)
                self.progress.show_answer(*self._answer)
            case HelpNeeded(text):
                self._warnings.append(text)
            case ErrorHappened(text):
                self._errors.append(text)
            case Finished():
                self._set_working(False)
                self._show_report(event)

    def _on_choice(self, index: int) -> None:
        self.choice_made.emit(self._choices[index])

    def _set_working(self, is_on: bool) -> None:
        self._is_working = is_on
        self.progress.show_work(is_on)

    def _tell_news(self) -> None:
        """Что-то произошло. Аватар по этому видит, что работа движется, а долгая тишина для него — раздумье."""
        if self._is_working:
            self.progress.show_work(True)

    def _forget(self) -> None:
        """Новый тест: от прошлого ничего не остаётся."""
        self._numbers: dict[str, str] = {}    # номер вопроса по его тексту: в событии с ответом номера нет
        self._stage = ""
        self._is_working = False
        self._answer = "", ""               # номер вопроса и последний ответ: вернуть их после просьбы о помощи
        self._choices: tuple[HumanChoice, ...] = ()    # какие кнопки сейчас предложены
        self._warnings: list[str] = []
        self._errors: list[str] = []

    def _show_report(self, event: Finished) -> None:
        if event.outcome is Outcome.FAILED:
            self._show_end("Ошибка", "Тест прерван ошибкой", self._errors or [UNKNOWN_ERROR])
            self.progress.show_broken()
        elif event.outcome is Outcome.DONE:
            score = [f"Результат: {event.score}"] if event.score else []
            self._show_end("Готово", "Тест завершён", [*score, *self._warnings, f"{REMINDER}."])
            self.progress.show_done()
        elif event.summary:
            self.answers.show_text("\n\n".join(self._answer_parts(event)))
            self._current = self.answers
        else:
            self._current = None    # остановили до первого вопроса: ответов нет, сразу к настройкам

    def show_score(self, score: str) -> None:
        """Человек сдал тест, и балл стал известен. Просить его сдать больше незачем."""
        self._show_end("Готово", "Тест завершён", [f"Результат: {score}", *self._warnings])

    def _show_end(self, heading: str, title: str, lines: list[str]) -> None:
        """Окно хода остаётся на месте и говорит, чем всё кончилось."""
        self.notice = title, "\n".join(lines)
        self.progress.show_finished(heading, "\n".join([f"{title}.", *lines]))

    def _answer_parts(self, event: Finished) -> list[str]:
        if not event.summary:
            return []
        score = [f"Результат на странице: {event.score}"] if event.score else []
        return score + self._warnings + [event.summary]
