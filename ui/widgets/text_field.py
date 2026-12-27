"""Поле ввода в одну строку."""
from PySide6.QtCore import Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QLineEdit

from ui.area import Area, Size
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme

MAX_LETTERS = 300


class TextField(PixelWidget):
    """Рамка наша, а печатает внутри готовое поле Qt: в нём уже есть курсор, выделение и вставка."""
    edited = Signal(str)

    def __init__(self, parent: PixelWidget, text: str = "", hint: str = "") -> None:
        """hint — серая подсказка в пустом поле."""
        super().__init__(parent)
        self._edit = QLineEdit(text, self)
        self._edit.setPlaceholderText(hint)
        self._edit.setMaxLength(MAX_LETTERS)
        self._edit.setFrame(False)
        self._edit.setTextMargins(0, 0, 0, 0)
        self._edit.textEdited.connect(self.edited)
        self.setFocusProxy(self._edit)

    @property
    def text(self) -> str:
        return self._edit.text()

    def set_text(self, text: str) -> None:
        """Сигнала edited не будет: он только о том, что печатает человек."""
        self._edit.setText(text)

    def preferred_size(self) -> Size:
        return Size(100, self.theme.sizes.text_field_height)

    def arrange(self, area: Area) -> None:
        zoom = self.theme.zoom
        inside = area.shrink(self.theme.sizes.border)
        self._edit.setGeometry(inside.x * zoom, inside.y * zoom, inside.width * zoom, inside.height * zoom)

    def draw(self, canvas: Canvas) -> None:
        canvas.fill(self.cells, self.theme.colors.field if self.isEnabled() else self.theme.colors.face)
        canvas.sunken(self.cells)

    def apply_theme(self, theme: Win98Theme) -> None:
        super().apply_theme(theme)
        self._use_theme_font()

    def showEvent(self, event: QShowEvent) -> None:
        """Размер букв зависит от монитора, а он известен, только когда поле показали."""
        super().showEvent(event)
        self._use_theme_font()

    def _use_theme_font(self) -> None:
        self._edit.setFont(self.theme.font.font_for(self._edit))
