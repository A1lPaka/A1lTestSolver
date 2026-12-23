"""Начальное окно: одна кнопка «Запустить браузер», как на макете design/01_zapustit_brauzer.png."""
from PySide6.QtCore import Signal

from ui.area import Area
from ui.pictures import browser_stub
from ui.theme import Win98Theme
from ui.widgets import Win98Button
from ui.window import Win98Window

LAUNCH = "Запустить браузер"


class StartWindow(Win98Window):
    """Видно, только пока браузер не запущен. Сам браузер не запускает, а сообщает, что кнопку нажали."""
    launch_clicked = Signal()

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._launch = Win98Button(self, LAUNCH, browser_stub())
        self._launch.clicked.connect(self.launch_clicked)
        self.fit_to_content()

    # --- что сейчас с браузером ---

    def show_ready(self) -> None:
        self._show(LAUNCH, is_enabled=True)

    def show_launching(self) -> None:
        """Пока браузер открывается, второй раз нажать нельзя."""
        self._show("Запускаю...", is_enabled=False)

    def show_failed(self, reason: str) -> None:
        """Причина видна прямо на кнопке, нажать можно ещё раз."""
        self._show(reason, is_enabled=True)

    def _show(self, text: str, is_enabled: bool) -> None:
        self._launch.set_text(text)
        self._launch.setEnabled(is_enabled)

    # --- расстановка ---

    def padding(self) -> int:
        """На макете кнопка стоит почти вплотную к рамке."""
        return self.theme.sizes.tight_padding

    def content_height(self) -> int:
        return self._launch.preferred_size().height

    def arrange_content(self, area: Area) -> None:
        self._launch.place(area)
