"""Вся программа: какое окно сейчас показать и что делать по кнопкам."""
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from app.auto_hide import AutoHide
from app.background import Background
from app.browser_tabs import BrowserTabs
from app.run_screens import RunScreens
from app.run_thread import RunThread
from app.saved_choice import ChoiceFile, SavedChoice
from app.watcher import Watcher
from solver.events import Event, Finished, Outcome, Stage, StageStarted
from solver.model.installed_models import installed_models
from solver.sources import ChromeLauncher
from ui.choices import StartChoice, TabRow
from ui.settings_window import SettingsWindow
from ui.start_window import StartWindow
from ui.theme import Win98Theme
from ui.tray_icon import TrayIcon
from ui.window import Win98Window

TABS_PERIOD = 1.0       # сек
MODELS_PERIOD = 3.0
LAUNCH_TIMEOUT = 15     # сек: сколько ждать, пока браузер откроется


class Program(QObject):
    """Браузер закрыт — видно начальное окно, открыт — настройки, идёт тест — его ход.
    «Крестик» или щелчок мимо прячет окно в трей."""
    quit_asked = Signal()

    def __init__(self, theme: Win98Theme, launcher: ChromeLauncher, tabs: BrowserTabs, choice_file: ChoiceFile,
                 create_run: Callable[[StartChoice], RunThread]) -> None:
        super().__init__()
        self._launcher = launcher
        self._choice_file = choice_file
        self._create_run = create_run
        self._run: RunThread | None = None           # тест, который идёт сейчас
        self._is_quitting = False
        self._background = Background()
        self._is_browser_open: bool | None = None    # None — ещё не знаем
        self._create_windows(theme)
        self._auto_hide = AutoHide([self._start, self._settings, self._screens.progress, self._screens.answers])    # ошибка не прячется
        self._tray = TrayIcon(theme)
        self._tray.open_clicked.connect(self._on_tray_click)
        self._tray.quit_clicked.connect(self._quit)
        self._tray.messageClicked.connect(self.open_window)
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
        self._settings.start_clicked.connect(self._start_run)
        self._screens = RunScreens(theme)
        self._screens.progress.stop_clicked.connect(self._stop_run)
        self._screens.left.connect(self._leave_report)

    def start(self) -> None:
        """Окно появится, как только станет известно, открыт ли браузер: это доли секунды."""
        self._tray.show()
        self._tabs_watcher.start()
        self._models_watcher.start()

    def stop(self) -> None:
        """Перед выходом. Тест ещё идёт — ждёт, пока модель выгрузится."""
        if self._run is not None:
            self._run.stop()
            self._run.wait()
        self._background.stop()
        self._tabs_watcher.stop()
        self._models_watcher.stop()
        self._tray.hide()

    # --- какое окно видно ---

    @property
    def _window(self) -> Win98Window:
        if self._screens.current is not None:
            return self._screens.current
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
        else:
            self._replace(old)
        self._auto_hide.resume_when_browser_settles()

    def _replace(self, old: Win98Window) -> None:
        """Сменяет окно, если нужно уже другое. Спрятанное в трей само не выскакивает."""
        if old.isVisible() and old is not self._window:
            self._window.open_instead_of(old)

    # --- тест ---

    def _start_run(self, choice: StartChoice) -> None:
        self._auto_hide.pause()    # вкладку с тестом выводят вперёд, и Chrome сам забирает фокус
        self._screens.begin()
        self._replace(self._settings)
        self._run = self._create_run(choice)
        self._run.happened.connect(self._on_event)
        self._run.start()

    def _stop_run(self) -> None:
        self._screens.progress.show_stopping()
        if self._run is not None:
            self._run.stop()

    def _on_event(self, event: Event) -> None:
        self._screens.show_event(event)
        if event == StageStarted(Stage.SOLVING):
            self._auto_hide.resume_when_browser_settles()
        elif isinstance(event, Finished):
            self._finish_run(event.outcome)

    def _finish_run(self, outcome: Outcome) -> None:
        self._run.wait()    # последнее событие уже пришло, потоку осталось доли секунды
        self._run = None
        self._auto_hide.resume()
        progress = self._screens.progress
        if self._is_quitting:
            self.quit_asked.emit()
        elif outcome is Outcome.FAILED:
            self._window.open_instead_of(progress)    # об ошибке надо узнать, даже если окно было спрятано
        elif outcome is Outcome.STOPPED:
            self._replace(progress)
        else:
            progress.close()
            self._tray.notify("Тест решён", "Щёлкните, чтобы увидеть ответы. «Сдать тест» нажмите сами.")

    def _leave_report(self) -> None:
        old = self._window
        self._screens.close_report()
        self._replace(old)

    # --- кнопки ---

    def _quit(self) -> None:
        """Посреди теста сначала останавливает его: иначе модель останется в памяти видеокарты."""
        if self._run is None:
            self.quit_asked.emit()
            return
        self._is_quitting = True
        self._stop_run()
        self.open_window()

    def _launch_browser(self) -> None:
        self._auto_hide.pause()
        self._start.show_launching()
        self._launch_timer.start()
        self._background.do(self._launcher.launch, on_error=self._on_launch_error)

    def _on_launch_error(self) -> None:
        self._launch_timer.stop()
        self._auto_hide.resume()
        self._start.show_failed("Chrome не найден")

    def _on_launch_timeout(self) -> None:
        self._auto_hide.resume()
        self._start.show_failed("Не открылся. Ещё раз?")

    def _save_choice(self) -> None:
        choice = SavedChoice(self._settings.model, self._settings.persona)
        self._background.do(lambda: self._choice_file.save(choice))
