"""Вкладки браузера в том виде, в каком их показывает окно."""
import ctypes

from solver.sources import Chrome
from ui.choices import TabRow


_ANY_PROGRAM = -1


class BrowserTabs:
    """Спрашивает у Chrome список вкладок."""

    def __init__(self, chrome: Chrome) -> None:
        self._chrome = chrome

    def show(self, tab_id: str) -> None:
        """Выводит вкладку на передний план. Вкладку уже закрыли — будет ошибка."""
        tab = next((tab for tab in self._chrome.tabs() if tab.id == tab_id), None)
        if tab is None:
            raise LookupError("вкладка уже закрыта")
        # Windows не даёт программе вылезти вперёд самой: разрешение передаёт та, по которой только что щёлкнули
        ctypes.windll.user32.AllowSetForegroundWindow(_ANY_PROGRAM)
        self._chrome.show(tab)

    def look(self) -> list[TabRow] | None:
        """None — браузер закрыт."""
        if not self._chrome.is_open():
            return None
        return [TabRow(tab.id, tab.name) for tab in self._chrome.tabs()]
