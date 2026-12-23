"""Вся программа: какое окно сейчас показать и что делать по кнопкам."""
import logging

from PySide6.QtCore import QObject, QTimer, Signal

from app.auto_hide import AutoHide
from app.browser_tabs import BrowserTabs
from app.saved_choice import ChoiceFile, SavedChoice
from app.watcher import Watcher
from solver.model.installed_models import installed_models
from solver.sources import ChromeLauncher
from ui.choices import TabRow
from ui.settings_window import SettingsWindow
from ui.start_window import StartWindow
from ui.theme import Win98Theme
from ui.tray_icon import TrayIcon
from ui.window import Win98Window

TABS_PERIOD = 1.0       # сек
MODELS_PERIOD = 3.0
LAUNCH_TIMEOUT = 15     # сек: сколько ждать, пока браузер откроется


class Program(QObject):
    """Браузер закрыт — видно начальное окно, открыт — настройки. «Крестик» или щелчок мимо прячет окно в трей."""
    quit_asked = Signal()

    def __init__(self, theme: Win98Theme, launcher: ChromeLauncher, tabs: BrowserTabs, choice_file: ChoiceFile) -> None:
        super().__init__()
        self._launcher = launcher
        self._choice_file = choice_file
        self._is_browser_open: bool | None = None    # None — ещё не знаем
        self._create_windows(theme)
        self._auto_hide = AutoHide([self._start, self._settings])
        self._tray = TrayIcon(theme)
        self._tray.open_clicked.connect(self._on_tray_click)
        self._tray.quit_clicked.connect(self.quit_asked)
        self._tabs_watcher = Watcher(tabs.look, TABS_PERIOD)
        self._tabs_watcher.changed.connect(self.show_tabs)
        self._models_watcher = Watcher(installed_models, MODELS_PERIOD)
        self._models_watcher.changed.connect(self._settings.set_models)
        self._launch_timer = QTimer(self, singleShot=True, interval=LAUNCH_TIMEOUT * 1000)
        self._launch_timer.timeout.connect(self._on_launch_timeout)

    def _create_windows(self, theme: Win98Theme) -> None:
        self._start = StartWindow(theme)
        self._start.launch_clicked.connect(self._launch_browser)
        saved = self._choice_file.load()
        self._settings = SettingsWindow(theme, saved.model, saved.persona)
        self._settings.remembered_changed.connect(self._save_choice)
        # Этап 9: здесь подключится self._settings.start_clicked, пока «Старт» ничего не запускает.

    def start(self) -> None:
        """Окно появится, как только станет известно, открыт ли браузер: это доли секунды."""
        self._tray.show()
        self._tabs_watcher.start()
        self._models_watcher.start()

    def stop(self) -> None:
        self._tabs_watcher.stop()
        self._models_watcher.stop()
        self._tray.hide()

    # --- какое окно видно ---

    @property
    def _window(self) -> Win98Window:
        return self._settings if self._is_browser_open else self._start

    def open_window(self) -> None:
        self._window.bring_to_front()

    def _on_tray_click(self) -> None:
        """Второй щелчок по значку закрывает окно: оно уже спряталось само, открывать его снова не надо."""
        if not self._auto_hide.just_hid:
            self.open_window()

    def show_tabs(self, tabs: list[TabRow] | None) -> None:
        """Вкладки изменились. None — браузер закрыт."""
        if tabs is not None:
            self._settings.set_tabs(tabs)
        self._switch_window(tabs is not None)

    def _switch_window(self, is_browser_open: bool) -> None:
        if is_browser_open == self._is_browser_open:
            return
        is_first = self._is_browser_open is None
        old = self._window
        self._is_browser_open = is_browser_open
        self._launch_timer.stop()
        self._start.show_ready()
        if is_first:
            self.open_window()
        elif old.isVisible():    # спрятанное в трей окно само не выскакивает
            self._window.open_instead_of(old)
        self._auto_hide.resume_when_browser_settles()

    # --- кнопки ---

    def _launch_browser(self) -> None:
        self._auto_hide.pause()
        try:
            self._launcher.launch()
        except OSError:
            logging.exception("Браузер не запустился")
            self._auto_hide.resume()
            self._start.show_failed("Chrome не найден")
            return
        self._start.show_launching()
        self._launch_timer.start()

    def _on_launch_timeout(self) -> None:
        self._auto_hide.resume()
        self._start.show_failed("Не открылся. Ещё раз?")

    def _save_choice(self) -> None:
        self._choice_file.save(SavedChoice(self._settings.model, self._settings.persona))
