"""Запуск Qt: общие настройки для любого нашего окна."""
import os
import sys

from PySide6.QtWidgets import QApplication

from ui.theme import Win98Theme

NORMAL_DPI = 96         # масштаб экрана 100 %
NORMAL_PIXEL = 2        # во сколько раз увеличены точки при масштабе 100 %


def create_application() -> QApplication:
    """Создаёт приложение Qt. Вызвать один раз, до первого окна.

    Масштаб Windows отключён нарочно: при 125 % или 150 % точки вышли бы разной ширины.
    Вместо него screen_theme() подбирает целое увеличение.
    """
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    return QApplication(sys.argv)


def screen_theme(application: QApplication) -> Win98Theme:
    """Вид с увеличением под масштаб экрана: 100 % — 2, 150 % — 3, 200 % — 4."""
    scale = application.primaryScreen().logicalDotsPerInch() / NORMAL_DPI
    return Win98Theme(pixel=max(1, round(NORMAL_PIXEL * scale)))
