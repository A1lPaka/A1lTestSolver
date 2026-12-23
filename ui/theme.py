"""Вид окна: все цвета и размеры в одном месте. Хочешь поправить внешний вид — начинай отсюда.

Размеры указаны в точках рисунка. При обычном масштабе Windows одна точка — это 2x2 пикселя экрана,
при большем масштабе точка крупнее: её размер подбирает screen_fit.py.
"""
import math
from dataclasses import dataclass, field

from ui.bitmap_font import load_font
from ui.smooth_font import SmoothFont, load_smooth_font
from ui.text_font import TextFont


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
    line: int = 1                    # толщина линии рамки
    window_width: int = 203          # у всех окон одна ширина: они будут плавно вырастать одно из другого
    window_padding: int = 1          # от рамки окна до заголовка
    content_padding: int = 3         # от рамки окна до содержимого
    tight_padding: int = 2           # то же в начальном окне, где только одна кнопка
    gap: int = 4                     # между соседними деталями
    title_height: int = 16
    title_button_width: int = 15
    title_button_height: int = 14
    title_indent: int = 5            # от края заголовка до названия
    title_padding: int = 1           # от края заголовка до кнопок
    button_height: int = 16
    big_button_height: int = 22      # кнопка с иконкой, как «Запустить браузер»
    button_padding: int = 7         # от края кнопки до текста
    icon_gap: int = 4                # от иконки до текста
    row_height: int = 11             # строка списка
    row_padding: int = 3
    scroll_width: int = 11           # ширина полосы прокрутки и высота её стрелок
    scroll_thumb_min: int = 10
    check_box: int = 11
    progress_height: int = 13
    progress_block: int = 5          # ширина одного кубика полосы хода
    progress_gap: int = 1

    @property
    def border(self) -> int:
        """Толщина всей рамки: она из двух линий."""
        return 2 * self.line


@dataclass(frozen=True)
class Win98Theme:
    """Весь вид целиком. zoom — сколько пикселей экрана занимает точка рисунка, только целое число: иначе мыло."""
    zoom: int = 2
    font_file: str = "MSW98UI-Regular.ttf"    # шрифт текста, лежит в ui/fonts
    font_size: float = 8.372           # в точках рисунка: 16,7 пикселя при обычном масштабе, как на сайте шрифта
    title_file: str = "smaller.fon"    # Small Fonts: название в заголовке. Лежит в папке шрифтов Windows
    title_points: int = 7              # в файле есть 2-7
    spare_title_file: str = "MSW98UI-Bold.ttf"    # из ui/fonts: если в Windows нет title_file
    colors: Win98Colors = field(default_factory=Win98Colors)
    sizes: Win98Sizes = field(default_factory=Win98Sizes)

    @property
    def font(self) -> SmoothFont:
        return load_smooth_font(self.font_file, self.font_size * self.zoom)

    @property
    def title_font(self) -> TextFont:
        """Шрифт названия. На чужом компьютере нужного файла может не быть, тогда берётся запасной."""
        try:
            return load_font(self.title_file, self.title_points, self.zoom, thick=True)
        except OSError:
            return load_smooth_font(self.spare_title_file, self.font_size * self.zoom, is_bold=True)

    def text_width(self, text: str) -> int:
        """Сколько точек рисунка займёт обычный текст, с округлением вверх."""
        return math.ceil(self.font.width(text) / self.zoom)
