"""Вид окна: все цвета и размеры в одном месте. Хочешь поправить внешний вид — начинай отсюда.

Размеры записаны как в настоящей Windows 98, это 100 %. Насколько крупнее рисовать — Win98Theme.scale.
Линии рамок при этом остаются тонкими, а точка — везде одного размера.
"""
from dataclasses import dataclass, field, fields
from functools import cached_property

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
    """Размеры в точках рисунка при 100 %."""
    border: int = 2                  # толщина объёмной рамки
    window_padding: int = 1          # от рамки окна до заголовка
    content_padding: int = 6         # от края окна до содержимого
    tight_padding: int = 3           # то же в начальном окне, где только одна кнопка
    gap: int = 6                     # между соседними деталями
    font: int = 11                   # при 100 % это 8 pt, стандарт Windows 98
    title_height: int = 18
    title_button_width: int = 16
    title_button_height: int = 14
    title_padding: int = 2           # от края заголовка до текста и кнопок
    button_height: int = 23
    big_button_height: int = 27      # кнопка с иконкой, как «Запустить браузер»
    button_padding: int = 10         # от края кнопки до текста
    icon_gap: int = 5                # от иконки до текста
    row_height: int = 14             # строка списка
    row_padding: int = 3
    scroll_width: int = 16           # ширина полосы прокрутки и высота её стрелок
    scroll_thumb_min: int = 8
    check_box: int = 13
    progress_height: int = 16
    progress_block: int = 8          # ширина одного кубика полосы хода
    progress_gap: int = 2
    icon: int = 16
    cross_glyph: int = 8             # ширина крестика
    dash_glyph: int = 6              # ширина «минуса»
    glyph_stroke: int = 2            # толщина крестика и «минуса»
    check_glyph: int = 7
    arrow_glyph: int = 4             # высота стрелки прокрутки

    def scaled(self, percent: int) -> "Win98Sizes":
        """Те же размеры крупнее или мельче. Рамка не меняется: она всегда из двух линий."""
        values = {item.name: scale_length(getattr(self, item.name), percent) for item in fields(self)}
        values["border"] = self.border
        values["window_padding"] = self.window_padding
        return Win98Sizes(**values)


def scale_length(length: int, percent: int) -> int:
    return max(1, round(length * percent / 100))


@dataclass(frozen=True)
class Win98Theme:
    """Весь вид целиком."""
    scale: int = 150                 # размер деталей и букв в процентах от Windows 98
    pixel: int = 1                   # сколько пикселей экрана занимает точка рисунка
    font_family: str = "Microsoft Sans Serif"   # есть в каждой Windows, знает русские буквы
    colors: Win98Colors = field(default_factory=Win98Colors)
    base_sizes: Win98Sizes = field(default_factory=Win98Sizes)

    @cached_property
    def sizes(self) -> Win98Sizes:
        """Размеры с учётом scale: ими пользуются все детали."""
        return self.base_sizes.scaled(self.scale)

    def scaled(self, length: int) -> int:
        """Для размеров, которых нет в Win98Sizes: например, ширина одного окна."""
        return scale_length(length, self.scale)

    def font(self, bold: bool = False) -> QFont:
        font = QFont(self.font_family)
        font.setPixelSize(self.sizes.font)
        font.setBold(bold)
        font.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
        font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        return font

    def text_width(self, text: str, bold: bool = False) -> int:
        return QFontMetrics(self.font(bold)).horizontalAdvance(text)
