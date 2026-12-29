"""Число с подписью: его можно напечатать или менять кнопками «-» и «+»."""
from PySide6.QtCore import Signal

from ui.area import Area, Size
from ui.pixel_widget import PixelWidget
from ui.widgets.button import Win98Button
from ui.widgets.label import Label
from ui.widgets.text_field import TextField

FIELD_WIDTH = 34
BUTTON_WIDTH = 16


class NumberField(PixelWidget):
    """Сигнал changed приходит, только когда в поле подходящее число. Недопечатанное и слишком большое не считается."""
    changed = Signal(float)

    def __init__(self, parent: PixelWidget, text: str, limits: tuple[float, float], step: float = 0) -> None:
        """step — на сколько меняют кнопки. 0 — кнопок нет."""
        super().__init__(parent)
        self._limits = limits
        self._step = step
        self._value = limits[0]
        self._label = Label(self, text)
        self._field = TextField(self)
        self._field.edited.connect(self._read)
        self._less = Win98Button(self, "-")
        self._less.clicked.connect(lambda: self._move(-1))
        self._more = Win98Button(self, "+")
        self._more.clicked.connect(lambda: self._move(1))
        for button in (self._less, self._more):
            button.setVisible(bool(step))

    @property
    def value(self) -> float:
        return self._value

    def show_value(self, value: float) -> None:
        """Сигнала changed не будет."""
        self._value = value
        self._field.set_text(f"{value:g}".replace(".", ","))

    def _read(self, text: str) -> None:
        try:
            value = float(text.replace(",", "."))
        except ValueError:
            return
        if self._limits[0] <= value <= self._limits[1] and value != self._value:
            self._value = value
            self.changed.emit(value)

    def _move(self, direction: int) -> None:
        value = min(self._limits[1], max(self._limits[0], round(self._value + direction * self._step, 3)))
        if value != self._value:
            self.show_value(value)
            self.changed.emit(value)

    def preferred_size(self) -> Size:
        sizes = self.theme.sizes
        buttons = 2 * (BUTTON_WIDTH + 1) if self._step else 0
        return Size(self._label.preferred_size().width + sizes.gap + FIELD_WIDTH + buttons,
                    max(sizes.text_field_height, sizes.button_height if self._step else 0))

    def arrange(self, area: Area) -> None:
        if self._step:
            self._more.place(area.cut_right(BUTTON_WIDTH, gap=1))
            self._less.place(area.cut_right(BUTTON_WIDTH, gap=1))
        self._field.place(area.cut_right(FIELD_WIDTH, gap=self.theme.sizes.gap))
        self._label.place(area)
