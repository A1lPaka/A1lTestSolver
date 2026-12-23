"""Запуск Qt: общие настройки для любого нашего окна."""
import os
import sys

from PySide6.QtWidgets import QApplication


def create_application() -> QApplication:
    """Создаёт приложение Qt. Вызвать один раз, до первого окна.

    Масштаб Windows отключён нарочно: при 125 % или 150 % картинка стала бы мыльной.
    Вместо него fit_to_screen() из screen_fit.py подбирает целое увеличение.
    """
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    return QApplication(sys.argv)
