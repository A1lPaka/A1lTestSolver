"""Витрина: начальное окно, а после его кнопки — окно со всеми деталями. Без агента и без браузера.

Нужна, чтобы смотреть и править вид.

Запуск из папки A1lTestSolver: ..\\venv\\Scripts\\python.exe -m ui.showcase
"""
import sys

from ui.application import create_application
from ui.area import Area
from ui.screen_fit import TEXT_PER_ZOOM, fit_to_screen, fit_to_text
from ui.start_window import StartWindow
from ui.theme import Win98Theme
from ui.widgets import CheckBox, Label, ListBox, ProgressBar, Win98Button
from ui.window import Win98Window

SMALLEST_ZOOM = 2
LARGEST_ZOOM = 4
PROGRESS_TOTAL = 10
SAMPLE_TABS = [
    "Тест 1. Введение",
    "Конспект лекции 1",
    "Конспект лекции 2",
    "Очень длинное название вкладки, которое не помещается",
    "Почта",
    "Расписание",
    "Поиск",
    "Новая вкладка",
]


class ShowcaseWindow(Win98Window):
    """Показывает каждую деталь во всех состояниях."""

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._list = ListBox(self, SAMPLE_TABS)
        self._list.select(0)
        self._check_on = CheckBox(self, "Стоит", is_checked=True)
        self._check_off = CheckBox(self, "Не стоит")
        self._check_disabled = CheckBox(self, "Серая", is_checked=True)
        self._check_disabled.setEnabled(False)
        self._progress_label = Label(self)
        self._progress = ProgressBar(self, PROGRESS_TOTAL)
        self._next = Win98Button(self, "Дальше")
        self._next.clicked.connect(self._advance)
        self._disabled = Win98Button(self, "Неактивная")
        self._disabled.setEnabled(False)
        self._smaller = Win98Button(self, "Мельче")
        self._smaller.clicked.connect(lambda: self._change_zoom(-1))
        self._bigger = Win98Button(self, "Крупнее")
        self._bigger.clicked.connect(lambda: self._change_zoom(1))
        self._zoom_label = Label(self, self._zoom_text())
        self._show_progress(4)
        self.fit_to_content()

    def content_height(self) -> int:
        gap = self.theme.sizes.gap
        parts = (self._list, self._check_on, self._progress_label, self._progress, self._next,
                 self._zoom_label, self._smaller)
        return sum(part.preferred_size().height for part in parts) + gap * (len(parts) - 1)

    def arrange_content(self, area: Area) -> None:
        gap = self.theme.sizes.gap
        self._list.place(area.cut_top(self._list.preferred_size().height, gap))
        checks = area.cut_top(self._check_on.preferred_size().height, gap)
        for check in (self._check_on, self._check_off, self._check_disabled):
            check.place(checks.cut_left(check.preferred_size().width, gap))
        self._progress_label.place(area.cut_top(self._progress_label.preferred_size().height, gap))
        self._progress.place(area.cut_top(self._progress.preferred_size().height, gap))
        self._place_pair(area.cut_top(self._next.preferred_size().height, gap), self._next, self._disabled)
        self._zoom_label.place(area.cut_top(self._zoom_label.preferred_size().height, gap))
        self._place_pair(area.cut_top(self._smaller.preferred_size().height), self._smaller, self._bigger)

    def _place_pair(self, row: Area, left: Win98Button, right: Win98Button) -> None:
        for button, place in zip((left, right), row.columns(1, 1, gap=self.theme.sizes.gap)):
            button.place(place)

    def _advance(self) -> None:
        """После последнего вопроса начинает сначала."""
        self._show_progress((self._progress.value + 1) % (PROGRESS_TOTAL + 1))

    def _show_progress(self, value: int) -> None:
        self._progress.set_progress(value)
        self._progress_label.set_text(f"Вопрос {value} из {PROGRESS_TOTAL}")

    def _change_zoom(self, step: int) -> None:
        """Показывает, как окно выглядит при другом масштабе Windows."""
        zoom = max(SMALLEST_ZOOM, min(self.theme.zoom + step, LARGEST_ZOOM))
        self.apply_theme(fit_to_text(self.theme, zoom * TEXT_PER_ZOOM))
        self._zoom_label.set_text(self._zoom_text())

    def _zoom_text(self) -> str:
        return f"Масштаб Windows {self.theme.zoom * 50} %"


class Showcase:
    """Показывает окна по очереди, как это будет в программе."""

    def __init__(self, theme: Win98Theme) -> None:
        self.start = StartWindow(theme)
        self.parts = ShowcaseWindow(theme)
        self.start.launch_clicked.connect(self._open_parts)

    def _open_parts(self) -> None:
        """Сначала открывает второе окно: если закрыть единственное, программа завершится."""
        self.parts.show()
        # Низ остаётся на месте, окно вырастает вверх. Плавное движение появится позже.
        bottom = self.start.y() + self.start.height()
        self.parts.move(self.start.x(), bottom - self.parts.height())
        self.start.close()


def main() -> int:
    application = create_application()
    showcase = Showcase(fit_to_screen(Win98Theme(), application.primaryScreen()))
    showcase.start.show()
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
