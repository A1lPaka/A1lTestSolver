"""Окно хода теста: этап, номер вопроса, последний ответ и «Стоп». После теста остаётся, пока его не закроют."""
from functools import partial
from itertools import zip_longest

from PySide6.QtCore import Signal

from ui.area import Area
from ui.theme import Win98Theme
from ui.widgets import Label, TextBox, Win98Button
from ui.window import Win98Window

ANSWER_ROWS = 4
MAX_CHOICES = 2    # больше кнопок рядом со «Стоп» не помещается
STOP = "Стоп"
BACK = "На главную"


class RunWindow(Win98Window):
    """Показывает, что ему сказали. Сам тест не останавливает, а сообщает, что кнопку нажали."""
    stop_clicked = Signal()
    choice_clicked = Signal(int)    # какую из кнопок просьбы нажали, с нуля
    back_clicked = Signal()    # тест завершён, и на той же кнопке написано «На главную»

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._stage = Label(self)
        self._question = Label(self)
        self._answer_label = Label(self)
        self._answer = TextBox(self, rows=ANSWER_ROWS)
        self._stop = Win98Button(self, STOP)
        self._stop.clicked.connect(self._press_button)
        self._choices = [Win98Button(self, "") for _ in range(MAX_CHOICES)]    # видны, только пока ждём решения
        for index, button in enumerate(self._choices):
            button.hide()
            button.clicked.connect(partial(self.choice_clicked.emit, index))
        self._choice_count = 0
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
        self._show_choices(())

    def show_request(self, text: str, choices: tuple[str, ...] = ()) -> None:
        """Работа стоит и ждёт человека: что от него нужно — на месте последнего ответа.
        choices — надписи на кнопках рядом со «Стоп», если человек должен что-то решить."""
        self.show_stage("жду вас")
        self._answer_label.set_text("Нужна ваша помощь")
        self._answer.set_text(text)
        self._show_choices(choices)

    def _show_choices(self, names: tuple[str, ...]) -> None:
        """Пусто — «Стоп» снова один во всю ширину."""
        for button, name in zip_longest(self._choices, names):
            button.set_text(name or "")
            button.setVisible(name is not None)
        self._choice_count = len(names)
        self.arrange(self.cells)

    def show_work(self, is_on: bool) -> None:
        """Решает ли агент тест. True приходит каждый раз, когда что-то произошло. Видно это только по аватару."""

    def show_search(self, is_on: bool) -> None:
        """Ищет ли агент сейчас в интернете. Видно по аватару."""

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
        self._show_choices(())

    def show_finished(self, heading: str, text: str) -> None:
        """Тест закончился сам или прервался. text — чем кончилось и что теперь делать человеку. Ответы есть в логе."""
        self._is_finished = True
        self.show_stage(heading.lower())
        self._answer_label.set_text(heading)
        self._answer.set_text(text)
        self._show_choices(())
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
            place = area.cut_top(part.preferred_size().height, gap)
            if part is self._stop:
                self._place_buttons(place)
            else:
                part.place(place)

    def _place_buttons(self, area: Area) -> None:
        """Кнопки в одну строку: у кого надпись длиннее, та и шире."""
        buttons = [*self._choices[:self._choice_count], self._stop]
        widths = [button.preferred_size().width for button in buttons]
        for button, place in zip(buttons, area.columns(*widths, gap=self.theme.sizes.gap)):
            button.place(place)
