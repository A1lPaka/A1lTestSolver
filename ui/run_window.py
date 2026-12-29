"""Окно хода теста: этап, номер вопроса, последний ответ и «Стоп». После теста остаётся, пока его не закроют."""
from PySide6.QtCore import Signal

from ui.area import Area
from ui.theme import Win98Theme
from ui.widgets import Label, TextBox, Win98Button
from ui.window import Win98Window

ANSWER_ROWS = 4
STOP = "Стоп"
BACK = "На главную"


class RunWindow(Win98Window):
    """Показывает, что ему сказали. Сам тест не останавливает, а сообщает, что кнопку нажали."""
    stop_clicked = Signal()
    back_clicked = Signal()    # тест завершён, и на той же кнопке написано «На главную»

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._stage = Label(self)
        self._question = Label(self)
        self._answer_label = Label(self)
        self._answer = TextBox(self, rows=ANSWER_ROWS)
        self._stop = Win98Button(self, STOP)
        self._stop.clicked.connect(self._press_button)
        self._is_finished = False
        self.create_extra()
        self.show_start()
        self.fit_to_content()

    def create_extra(self) -> None:
        """Наследник создаёт здесь свои детали: до того, как окно посчитает размер."""

    # --- что происходит ---

    def show_start(self) -> None:
        """Новый тест: всё от прошлого убрать."""
        self.show_stage("запуск")
        self._question.set_text("Вопросов пока нет")
        self.show_answer("", "")
        self._is_finished = False
        self._stop.set_text(STOP)
        self._stop.setEnabled(True)

    def show_stage(self, name: str) -> None:
        self._stage.set_text(f"Этап: {name}")

    def show_question(self, number: str) -> None:
        self._question.set_text(f"Вопрос {number}")

    def show_answer(self, number: str, answer: str) -> None:
        """number — на какой вопрос ответ; пусто — номер неизвестен."""
        self._answer_label.set_text(f"Последний ответ, вопрос {number}" if number else "Последний ответ")
        self._answer.set_text(answer)

    def show_request(self, text: str) -> None:
        """Работа стоит и ждёт человека: что от него нужно — на месте последнего ответа."""
        self.show_stage("жду вас")
        self._answer_label.set_text("Нужна ваша помощь")
        self._answer.set_text(text)

    def show_search(self, is_on: bool) -> None:
        """Идёт ли поиск в интернете. В обычном окне этого не видно, показывает аватар."""

    def show_thinking(self, is_on: bool) -> None:
        """Думает ли ИИ над ответом. Тоже видно только по аватару."""

    def show_call(self, is_on: bool) -> None:
        """Ждём ли человека. Аватар машет ему рукой, а что нужно сделать, написано в окне: см. show_request."""

    def show_done(self) -> None:
        """Тест завершён. Это тоже видно только по аватару."""

    def show_broken(self) -> None:
        """Тест прервался ошибкой. Аватар показывает это сам, а что случилось, написано в окне: см. show_finished."""

    def show_stopping(self) -> None:
        """Остановка занимает до 20 секунд: надо выгрузить модель. Второй раз нажимать незачем."""
        self._stop.set_text("Останавливаю...")
        self._stop.setEnabled(False)

    def show_finished(self, heading: str, text: str) -> None:
        """Тест закончился сам или прервался. text — чем кончилось и что теперь делать человеку. Ответы есть в логе."""
        self._is_finished = True
        self.show_stage(heading.lower())
        self._answer_label.set_text(heading)
        self._answer.set_text(text)
        self._stop.set_text(BACK)
        self._stop.setEnabled(True)    # «Стоп» могли нажать в последний момент

    def _press_button(self) -> None:
        (self.back_clicked if self._is_finished else self.stop_clicked).emit()

    # --- расстановка ---

    def _rows(self) -> list[tuple[Label | TextBox | Win98Button, int]]:
        """Детали сверху вниз и пустота под каждой."""
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        return [(self._stage, near), (self._question, gap), (self._answer_label, near), (self._answer, gap),
                (self._stop, 0)]

    def content_height(self) -> int:
        return sum(part.preferred_size().height + gap for part, gap in self._rows())

    def arrange_content(self, area: Area) -> None:
        for part, gap in self._rows():
            part.place(area.cut_top(part.preferred_size().height, gap))
