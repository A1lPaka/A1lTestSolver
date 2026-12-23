"""Вид окна: все цвета и размеры в одном месте. Хочешь поправить внешний вид — начинай отсюда.

Размеры указаны в точках рисунка, как в настоящей Windows 98. Окно рисуется в этом размере со шрифтом 8 pt,
а потом готовая картинка увеличивается в zoom раз, чтобы были видны пиксели.
"""
from dataclasses import dataclass, field

from PySide6.QtGui import QFont, QFontMetrics


@dataclass(frozen=True)
class Win98Colors:
    """Цвета. Серые взяты с макета design/01_zapustit_brauzer.png."""
    face: str = "#b8b8b8"            # фон окна и кнопок
    light: str = "#dadada"           # светлая грань, наружная линия
    white: str = "#ffffff"           # светлая грань, внутренняя линия
    shadow: str = "#757575"          # тёмная грань, внутренняя линия
    dark: str = "#0d0d0d"            # тёмная грань, наружная линия
    text: str = "#000000"
    field: str = "#ffffff"           # фон списка и галочки
    selection: str = "#000080"       # выбранная строка и полоса хода
    selection_text: str = "#ffffff"
    title_start: str = "#000080"
    title_end: str = "#1084d0"
    title_text: str = "#ffffff"
    idle_title_start: str = "#757575"   # заголовок, когда активно другое окно
    idle_title_end: str = "#b8b8b8"
    idle_title_text: str = "#dadada"


@dataclass(frozen=True)
class Win98Sizes:
    """Размеры в точках рисунка."""
    line: int = 2                    # толщина линии рамки; под экран её подбирает screen_fit.py
    window_padding: int = 1          # от рамки окна до заголовка
    content_padding: int = 4         # от рамки окна до содержимого
    tight_padding: int = 2           # то же в начальном окне, где только одна кнопка
    gap: int = 4                     # между соседними деталями
    font: int = 11                   # это 8 pt, стандартный шрифт Windows 98
    title_height: int = 20
    title_button_width: int = 20
    title_button_height: int = 18
    title_padding: int = 1           # от края заголовка до текста и кнопок
    button_height: int = 23
    big_button_height: int = 28      # кнопка с иконкой, как «Запустить браузер»
    button_padding: int = 9         # от края кнопки до текста
    icon_gap: int = 5                # от иконки до текста
    row_height: int = 13             # строка списка
    row_padding: int = 3
    scroll_width: int = 15           # ширина полосы прокрутки и высота её стрелок
    scroll_thumb_min: int = 12
    check_box: int = 15
    progress_height: int = 17
    progress_block: int = 6          # ширина одного кубика полосы хода
    progress_gap: int = 2

    @property
    def border(self) -> int:
        """Толщина всей рамки: она из двух линий."""
        return 2 * self.line


@dataclass(frozen=True)
class Win98Theme:
    """Весь вид целиком. zoom — во сколько раз увеличена готовая картинка, только целое число: иначе мыло."""
    zoom: int = 2
    font_family: str = "Microsoft Sans Serif"   # есть в каждой Windows, знает русские буквы
    colors: Win98Colors = field(default_factory=Win98Colors)
    sizes: Win98Sizes = field(default_factory=Win98Sizes)

    def font(self, bold: bool = False) -> QFont:
        font = QFont(self.font_family)
        font.setPixelSize(self.sizes.font)
        font.setBold(bold)
        font.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
        font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        return font

    def text_width(self, text: str, bold: bool = False) -> int:
        return QFontMetrics(self.font(bold)).horizontalAdvance(text)
