"""Подгонка вида под экран: размер букв как во всей Windows, толщина рамок — по разрешению."""
from dataclasses import replace

from PySide6.QtGui import QScreen
from PySide6.QtWidgets import QApplication

from ui.theme import Win98Sizes, Win98Theme

NORMAL_TEXT = 12    # системный шрифт при масштабе Windows 100 %, под него подобраны размеры в Win98Sizes

# Толщина линии рамки в пикселях: (короткая сторона экрана не меньше, толщина). От больших экранов к маленьким.
LINES = (
    (2000, 6),    # 4К
    (1300, 3),    # 2К
    (900, 2),     # Full HD
    (0, 1),       # 1366x768
)


def line_pixels(screen_side: int, text_pixels: int) -> int:
    """Толщина линии. Не толще четверти буквы: иначе рамка съест маленькие кнопки целиком."""
    line = next(line for min_side, line in LINES if screen_side >= min_side)
    return min(line, max(1, text_pixels // 4))


def fit_theme(theme: Win98Theme, screen_side: int, text_pixels: int) -> Win98Theme:
    """Тот же вид для экрана с такой короткой стороной и такими системными буквами.

    Если буквы в системе вдвое больше обычных, увеличивается готовая картинка: так видны чёткие пиксели.
    Дробная часть масштаба (125 %, 150 %) достаётся размерам деталей, потому что дробное увеличение даёт мыло.
    """
    zoom = max(1, text_pixels // NORMAL_TEXT)
    sizes = Win98Sizes().scaled(text_pixels / zoom / NORMAL_TEXT)
    line = max(1, line_pixels(screen_side, text_pixels) // zoom)
    return replace(theme, zoom=zoom, sizes=replace(sizes, line=line))


def system_text_pixels(screen: QScreen) -> int:
    """Высота шрифта, которым сама Windows пишет в окнах. Учитывает масштаб экрана."""
    return round(QApplication.font().pointSizeF() * screen.logicalDotsPerInch() / 72)


def fit_to_screen(theme: Win98Theme, screen: QScreen) -> Win98Theme:
    side = min(screen.size().width(), screen.size().height())    # экран могли повернуть боком
    return fit_theme(theme, side, system_text_pixels(screen))
