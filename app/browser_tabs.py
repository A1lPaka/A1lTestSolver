"""Вкладки браузера в том виде, в каком их показывает окно."""
from solver.sources import Chrome
from ui.choices import TabRow


class BrowserTabs:
    """Спрашивает у Chrome список вкладок."""

    def __init__(self, chrome: Chrome) -> None:
        self._chrome = chrome

    def look(self) -> list[TabRow] | None:
        """None — браузер закрыт."""
        if not self._chrome.is_open():
            return None
        return [TabRow(tab.id, tab.name) for tab in self._chrome.tabs()]
