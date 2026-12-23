"""Запуск Qt: общие настройки для любого нашего окна."""
import os
import sys

from PySide6.QtWidgets import QApplication

from ui.theme import Win98Theme

NORMAL_DPI = 96         # масштаб экрана 100 %


def create_application() -> QApplication:
    """Создаёт приложение Qt. Вызвать один раз, до первого окна.

    Масштаб Windows отключён нарочно: он увеличил бы буквы сам, а нам нужны видимые пиксели.
    Вместо него screen_theme() сильнее увеличивает картинку.
    """
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    return QApplication(sys.argv)


def screen_theme(application: QApplication) -> Win98Theme:
    """Вид с увеличением под масштаб экрана: при 200 % картинка вдвое больше обычной."""
    screen_scale = application.primaryScreen().logicalDotsPerInch() / NORMAL_DPI
    return Win98Theme(zoom=Win98Theme().zoom * screen_scale)
