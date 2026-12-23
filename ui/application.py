"""Запуск Qt: общие настройки для любого нашего окна."""
import os
import sys

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from ui.pictures import program_icon
from ui.theme import Win98Colors


def create_application() -> QApplication:
    """Создаёт приложение Qt. Вызвать один раз, до первого окна.

    Масштаб Windows отключён нарочно: при 125 % или 150 % картинка стала бы мыльной.
    Вместо него fit_to_screen() из screen_fit.py сама подбирает размеры.
    """
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    application = QApplication(sys.argv)
    application.setStyle("Windows")    # меню и поле ввода рисует Qt, этот стиль — как в Windows 98
    application.setPalette(_palette(Win98Colors()))
    application.setWindowIcon(program_icon())
    return application


def _palette(colors: Win98Colors) -> QPalette:
    """Наши цвета для того, что рисует Qt. Без них в тёмной теме Windows поле ввода стало бы чёрным."""
    palette = QPalette(QColor(colors.face))
    roles = {QPalette.ColorRole.Base: colors.field, QPalette.ColorRole.Text: colors.text,
             QPalette.ColorRole.WindowText: colors.text, QPalette.ColorRole.ButtonText: colors.text,
             QPalette.ColorRole.Highlight: colors.selection, QPalette.ColorRole.HighlightedText: colors.selection_text,
             QPalette.ColorRole.PlaceholderText: colors.shadow}
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor(colors.face))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(colors.shadow))
    return palette
