"""Вид окна: все цвета и размеры в одном месте. Хочешь поправить внешний вид — начинай отсюда.

Размеры указаны для обычных системных букв в 12 точек. Под настоящий экран их подгоняет screen_fit.py.
"""
from dataclasses import dataclass, field, fields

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
    content_padding: int = 6         # от рамки окна до содержимого
    tight_padding: int = 3           # то же в начальном окне, где только одна кнопка
    gap: int = 8                     # между соседними деталями
    font: int = 13                   # стандартные 8 pt (11 точек), умноженные на 1,2
    title_font: int = 17             # название: 11 точек, умноженные на 1,5; при 16 шрифт теряет жирность
    title_height: int = 28
    title_button_width: int = 30
    title_button_height: int = 26
    title_padding: int = 1           # от края заголовка до текста и кнопок
    button_height: int = 32
    big_button_height: int = 42      # кнопка с иконкой, как «Запустить браузер»
    button_padding: int = 14         # от края кнопки до текста
    icon_gap: int = 7                # от иконки до текста
    row_height: int = 18             # строка списка
    row_padding: int = 4
    scroll_width: int = 22           # ширина полосы прокрутки и высота её стрелок
    scroll_thumb_min: int = 20
    check_box: int = 21
    progress_height: int = 26
    progress_block: int = 9          # ширина одного кубика полосы хода
    progress_gap: int = 2

    @property
    def border(self) -> int:
        """Толщина всей рамки: она из двух линий."""
        return 2 * self.line

    def scaled(self, factor: float) -> "Win98Sizes":
        """Все размеры крупнее или мельче в factor раз."""
        return Win98Sizes(**{item.name: max(1, round(getattr(self, item.name) * factor)) for item in fields(self)})


@dataclass(frozen=True)
class Win98Theme:
    """Весь вид целиком. zoom — во сколько раз увеличена готовая картинка, только целое число: иначе мыло."""
    zoom: int = 1
    font_family: str = "Microsoft Sans Serif"   # есть в каждой Windows, знает русские буквы
    colors: Win98Colors = field(default_factory=Win98Colors)
    sizes: Win98Sizes = field(default_factory=Win98Sizes)

    def scaled(self, length: int) -> int:
        """Для размеров, которых нет в Win98Sizes, например ширины одного окна: растут вместе с буквами."""
        return round(length * self.sizes.font / Win98Sizes().font)

    def font(self, is_title: bool = False) -> QFont:
        """Обычный шрифт или шрифт заголовка: он крупнее и жирный."""
        font = QFont(self.font_family)
        font.setPixelSize(self.sizes.title_font if is_title else self.sizes.font)
        font.setBold(is_title)
        font.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
        font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        return font

    def text_width(self, text: str) -> int:
        return QFontMetrics(self.font()).horizontalAdvance(text)
