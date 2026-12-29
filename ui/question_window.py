"""Окошко с вопросом и двумя кнопками."""
from PySide6.QtCore import Signal

from ui.area import Area
from ui.theme import Win98Theme
from ui.widgets import Row, TextBox, Win98Button
from ui.window import Win98Window

TEXT_ROWS = 3


class QuestionWindow(Win98Window):
    """Крестик — то же, что отказ."""
    answered = Signal(bool)    # True — нажали первую кнопку

    def __init__(self, theme: Win98Theme, text: str, yes: str, no: str = "") -> None:
        """no пусто — это не вопрос, а сообщение: кнопка одна."""
        super().__init__(theme, "A1lTestSolver")
        self._text = TextBox(self, rows=TEXT_ROWS)
        self._text.set_text(text)
        self._buttons = Row(self)
        names = {True: yes, False: no}
        buttons = []
        for answer, name in names.items():
            if name:
                button = Win98Button(self._buttons, name)
                button.clicked.connect(lambda answer=answer: self.answered.emit(answer))
                buttons.append(button)
        self._buttons.put(*buttons)
        self.fit_to_content()

    def collapse(self) -> None:
        self.answered.emit(False)

    # --- расстановка ---

    def content_height(self) -> int:
        return self._text.preferred_size().height + self.theme.sizes.gap + self._buttons.preferred_size().height

    def arrange_content(self, area: Area) -> None:
        self._text.place(area.cut_top(self._text.preferred_size().height, self.theme.sizes.gap))
        self._buttons.place(area.cut_top(self._buttons.preferred_size().height))
