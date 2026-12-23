"""Запуск Qt: общие настройки для любого нашего окна."""
import os
import sys

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication

from ui.theme import Win98Theme

SCREEN_SIDE_PER_ZOOM = 720    # на каждые 720 пикселей высоты экрана картинка увеличивается ещё в раз


def create_application() -> QApplication:
    """Создаёт приложение Qt. Вызвать один раз, до первого окна.

    Масштаб Windows отключён нарочно: при 125 % или 150 % картинка стала бы мыльной.
    Вместо него screen_zoom() подбирает целое увеличение.
    """
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    return QApplication(sys.argv)


def screen_zoom(screen: QSize) -> int:
    """Во сколько раз увеличить картинку, чтобы окно занимало похожую долю любого монитора.

    1366x768 — 1, Full HD и 2К — 2, 4К — 3. Число всегда целое: только так пиксели чёткие.
    """
    side = min(screen.width(), screen.height())
    return max(1, int(side / SCREEN_SIDE_PER_ZOOM + 0.5))


def screen_theme(application: QApplication) -> Win98Theme:
    return Win98Theme(zoom=screen_zoom(application.primaryScreen().size()))
