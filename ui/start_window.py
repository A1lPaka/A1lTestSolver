"""Начальное окно: одна кнопка «Запустить браузер», как на макете design/01_zapustit_brauzer.png."""
from PySide6.QtCore import Signal

from ui.area import Area, Size
from ui.pictures import browser_stub
from ui.theme import Win98Theme
from ui.widgets import Win98Button
from ui.window import Win98Window

CONTENT_WIDTH = 346    # при обычных системных буквах


class StartWindow(Win98Window):
    """Видно, только пока браузер не запущен. Сам браузер не запускает, а сообщает, что кнопку нажали."""
    launch_clicked = Signal()

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._launch = Win98Button(self, "Запустить браузер", browser_stub())
        self._launch.clicked.connect(self.launch_clicked)
        self.fit_to_content()

    def padding(self) -> int:
        """На макете кнопка стоит почти вплотную к рамке."""
        return self.theme.sizes.tight_padding

    def content_size(self) -> Size:
        return Size(self.theme.scaled(CONTENT_WIDTH), self._launch.preferred_size().height)

    def arrange_content(self, area: Area) -> None:
        self._launch.place(area)
