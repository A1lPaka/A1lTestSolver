"""Окно после теста: одна строка о главном, под ней длинный текст и кнопка назад."""
from PySide6.QtCore import Signal

from ui.area import Area
from ui.theme import Win98Theme
from ui.widgets import Label, TextBox, Win98Button
from ui.window import Win98Window

TEXT_ROWS = 14


class ReportWindow(Win98Window):
    """Одно и то же окно для списка ответов и для ошибки: разные только слова."""
    back_clicked = Signal()

    def __init__(self, theme: Win98Theme, heading: str) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._heading = Label(self, heading)
        self._text = TextBox(self, rows=TEXT_ROWS)
        self._back = Win98Button(self, "К настройкам")
        self._back.clicked.connect(self.back_clicked)
        self.fit_to_content()

    def show_text(self, text: str) -> None:
        self._text.set_text(text)

    # --- расстановка ---

    def content_height(self) -> int:
        sizes = self.theme.sizes
        parts = (self._heading, self._text, self._back)
        return sum(part.preferred_size().height for part in parts) + sizes.label_gap + sizes.gap

    def arrange_content(self, area: Area) -> None:
        sizes = self.theme.sizes
        self._heading.place(area.cut_top(self._heading.preferred_size().height, sizes.label_gap))
        self._back.place(area.cut_bottom(self._back.preferred_size().height, sizes.gap))
        self._text.place(area)
