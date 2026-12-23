"""Значок программы возле часов."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ui.pictures import program_icon
from ui.theme import Win98Theme


class TrayIcon(QSystemTrayIcon):
    """Щелчок открывает окно, правый щелчок — меню. Выйти из программы можно только отсюда."""
    open_clicked = Signal()
    quit_clicked = Signal()

    def __init__(self, theme: Win98Theme) -> None:
        super().__init__(program_icon())
        self.setToolTip("A1lTestSolver")
        self._menu = QMenu()    # значок меню не хранит, поэтому его держим мы
        self._menu.setFont(theme.font.font_for(self._menu))
        self._menu.addAction("Открыть", self.open_clicked.emit)
        self._menu.addAction("Выход", self.quit_clicked.emit)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)

    def notify(self, title: str, text: str) -> None:
        """Обычное уведомление Windows. Щёлкнули по нему — придёт сигнал самого Qt, messageClicked."""
        self.showMessage(title, text, self.icon())

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason is QSystemTrayIcon.ActivationReason.Trigger:
            self.open_clicked.emit()
