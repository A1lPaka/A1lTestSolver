"""Подгонка вида под экран: точки рисунка растут вместе с системными буквами Windows."""
from dataclasses import replace

from PySide6.QtGui import QScreen
from PySide6.QtWidgets import QApplication

from ui.theme import Win98Theme

TEXT_PER_ZOOM = 6    # системный шрифт при масштабе Windows 100 % — 12 пикселей, точка рисунка тогда 2x2


def zoom_for_text(text_pixels: int) -> int:
    """Размер точки на экране: масштаб Windows 100 и 125 % — 2 пикселя, 150 и 175 % — 3, 200 % — 4.

    Число всегда целое: только так все точки одинаковые и нет мыла.
    """
    return max(1, text_pixels // TEXT_PER_ZOOM)


def system_text_pixels(screen: QScreen) -> int:
    """Высота шрифта, которым сама Windows пишет в окнах. Учитывает масштаб экрана."""
    return round(QApplication.font().pointSizeF() * screen.logicalDotsPerInch() / 72)


def fit_to_text(theme: Win98Theme, text_pixels: int) -> Win98Theme:
    """Вид для системы, где буквы такой высоты."""
    return replace(theme, zoom=zoom_for_text(text_pixels))


def fit_to_screen(theme: Win98Theme, screen: QScreen, window_height: int = 0) -> Win98Theme:
    """Как просит Windows, а если окна не поместятся, то мельче. Размер у всех окон один: они вырастают друг из друга.

    window_height — в точках рисунка, если окно выше обычных.
    """
    wanted = fit_to_text(theme, system_text_pixels(screen))
    needed = max(theme.sizes.tallest_window, window_height) + theme.sizes.screen_margin
    return replace(wanted, zoom=max(1, min(wanted.zoom, screen.availableGeometry().height() // needed)))
