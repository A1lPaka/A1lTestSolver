"""Вся программа: какое окно сейчас показать и что делать по кнопкам."""
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from app.background import Background
from app.browser_tabs import BrowserTabs
from app.run_screens import RunScreens
from app.run_thread import RunThread
from app.saved_choice import ChoiceFile, SavedChoice
from app.score_thread import ScoreThread
from app.watcher import Watcher
from solver.events import Event, Finished, HumanChoice, HumanDone, HumanNeeded, Outcome
from solver.model.installed_models import installed_models
from solver.run.score_watch import ScoreWatch
from solver.sources import ChromeLauncher
from ui.avatar import AvatarFolder
from ui.choices import SolverChoice, StartChoice, TabRow
from ui.settings_window import SettingsWindow
from ui.start_window import StartWindow
from ui.theme import Win98Theme
from ui.tray_icon import TrayIcon
from ui.window import Win98Window

TABS_PERIOD = 1.0       # сек
MODELS_PERIOD = 3.0
AVATARS_PERIOD = 3.0
LAUNCH_TIMEOUT = 15     # сек: сколько ждать, пока браузер откроется


class Program(QObject):
    """Браузер закрыт — видно начальное окно, открыт — настройки, идёт тест — его ход.
    В трей окно прячет только «крестик»."""
    quit_asked = Signal()

    def __init__(self, theme: Win98Theme, launcher: ChromeLauncher, tabs: BrowserTabs, choice_file: ChoiceFile,
                 create_run: Callable[[StartChoice], RunThread], avatars: AvatarFolder | None = None) -> None:
        super().__init__()
        self._launcher = launcher
        self._tabs = tabs
        self._choice_file = choice_file
        self._create_run = create_run
        self._avatars = avatars or AvatarFolder()
        self._run: RunThread | None = None           # тест, который идёт сейчас
        self._score: ScoreThread | None = None       # ждёт балла после теста, пока открыт его итог
        self._old_scores: set[ScoreThread] = set()   # уже не нужны, но ещё отключаются от Chrome
        self._human_tab = ""                         # вкладка, где ждут человека; пусто — не ждут
        self._is_quitting = False
        self._background = Background()
        self._is_browser_open: bool | None = None    # None — ещё не знаем
        self._create_windows(theme)
        self._tray = TrayIcon(theme)
        self._tray.open_clicked.connect(self.open_window)
        self._tray.quit_clicked.connect(self.quit)
        self._tray.messageClicked.connect(self._open_notice)
        self._tabs_watcher = Watcher(tabs.look, TABS_PERIOD)
        self._tabs_watcher.changed.connect(self.show_tabs)
        self._models_watcher = Watcher(installed_models, MODELS_PERIOD)
        self._models_watcher.changed.connect(self._settings.set_models)
        self._avatars_watcher = Watcher(self._avatars.choices, AVATARS_PERIOD)
        self._avatars_watcher.changed.connect(self._show_avatars)
        self._launch_timer = QTimer(self, singleShot=True, interval=LAUNCH_TIMEOUT * 1000)
        self._launch_timer.timeout.connect(self._on_launch_timeout)

    def _create_windows(self, theme: Win98Theme) -> None:
        self._start = StartWindow(theme)
        self._start.launch_clicked.connect(self._launch_browser)
        saved = self._choice_file.load()
        self._settings = SettingsWindow(theme, saved.model, saved.persona, saved.solver, saved.has_avatar)
        self._settings.remembered_changed.connect(self._save_choice)
        self._settings.avatar_chosen.connect(lambda name: self._background.do(lambda: self._avatars.choose(name)))
        self._settings.start_clicked.connect(self._start_run)
        self._screens = RunScreens(theme)
        self._screens.stop_clicked.connect(self._stop_run)
        self._screens.choice_made.connect(self._choose)
        self._screens.left.connect(self._leave_report)

    def start(self) -> None:
        """Окно появится, как только станет известно, открыт ли браузер: это доли секунды."""
        self._tray.show()
        self._tabs_watcher.start()
        self._models_watcher.start()
        self._avatars_watcher.start()

    def stop(self) -> None:
        """Перед выходом. Тест ещё идёт — ждёт, пока модель выгрузится."""
        if self._run is not None:
            self._run.stop()
            self._run.wait()
        self._stop_score()
        for thread in self._old_scores:
            thread.wait()
        self._background.stop()
        self._tabs_watcher.stop()
        self._models_watcher.stop()
        self._avatars_watcher.stop()
        self._tray.hide()

    # --- какое окно видно ---

    @property
    def _window(self) -> Win98Window:
        if self._screens.current is not None:
            return self._screens.current
        return self._settings if self._is_browser_open else self._start

    def open_window(self) -> None:
        self._window.bring_to_front()

    def show_tabs(self, tabs: list[TabRow] | None) -> None:
        """Вкладки изменились. None — браузер закрыт."""
        if tabs is not None:
            self._settings.set_tabs(tabs)
        self._switch_window(tabs is not None)

    def _show_avatars(self, seen: tuple[list[str], str] | None) -> None:
        """Папку avatars поменяли или в редакторе выбрали другого. None — она не прочиталась."""
        if seen is not None:
            self._settings.set_avatars(*seen)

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

    def _replace(self, old: Win98Window) -> None:
        """Сменяет окно, если нужно уже другое. Спрятанное в трей само не выскакивает."""
        if old.isVisible() and old is not self._window:
            self._window.open_instead_of(old)

    # --- тест ---

    def _start_run(self, choice: StartChoice) -> None:
        self._stop_score()
        # Папка читается перед каждым тестом: аватара могли настроить, пока программа работает.
        name = self._settings.avatar or self._avatars.chosen()
        self._screens.begin(self._avatars.load(name) if self._settings.has_avatar else None,
                            is_google=choice.solver is SolverChoice.GOOGLE)
        self._replace(self._settings)
        self._run = self._create_run(choice)
        self._run.happened.connect(self._on_event)
        self._run.start()

    def _stop_run(self) -> None:
        self._screens.progress.show_stopping()
        if self._run is not None:
            self._run.stop()

    def _choose(self, choice: HumanChoice) -> None:
        if self._run is not None:
            self._run.choose(choice)

    def _on_event(self, event: Event) -> None:
        self._screens.show_event(event)
        match event:
            case HumanNeeded(text, _, tab_id):
                self._human_tab = tab_id
                self._tray.notify("Нужна ваша помощь", text)
            case HumanDone():
                self._human_tab = ""
            case Finished(outcome):
                self._human_tab = ""
                self._finish_run(outcome)

    def _open_notice(self) -> None:
        """Щёлкнули по уведомлению: ждут человека — показать нужную вкладку Chrome, иначе своё окно."""
        tab_id = self._human_tab
        if tab_id:
            self._background.do(lambda: self._tabs.show(tab_id), on_error=self.open_window)
        else:
            self.open_window()

    def _finish_run(self, outcome: Outcome) -> None:
        self._run.wait()    # последнее событие уже пришло, потоку осталось доли секунды
        watch, self._run = self._run.score_watch, None
        progress = self._screens.progress
        if self._is_quitting:
            self.quit_asked.emit()
        elif outcome is Outcome.FAILED:
            progress.bring_to_front()    # об ошибке надо узнать, даже если окно было спрятано
            self._tray.notify(*self._screens.notice)
        elif outcome is Outcome.STOPPED:
            self._replace(progress)
        else:    # окно остаётся как было: открытое на экране, спрятанное в трее
            self._tray.notify(*self._screens.notice)
            if watch is not None:
                self._wait_score(watch)

    # --- балл после теста ---

    def _wait_score(self, watch: ScoreWatch) -> None:
        self._score = ScoreThread(watch)
        self._score.found.connect(self._show_score)
        self._score.start()

    def _show_score(self, score: str) -> None:
        if self._score is not None:    # итог уже закрыли — показывать негде, но в журнале балл есть
            self._screens.show_score(score)

    def _stop_score(self) -> None:
        """Поток нельзя бросить на ходу: хранится, пока сам не закончит."""
        for thread in [thread for thread in self._old_scores if thread.isFinished()]:
            self._old_scores.discard(thread)
        if self._score is not None:
            self._score.stop()
            self._old_scores.add(self._score)
            self._score = None

    def _leave_report(self) -> None:
        self._stop_score()
        old = self._window
        self._screens.close_report()
        self._replace(old)

    # --- кнопки ---

    @property
    def is_busy(self) -> bool:
        """Идёт ли тест. Нет — программу можно закрыть, ничего не потеряв."""
        return self._run is not None

    def quit(self) -> None:
        """Посреди теста сначала останавливает его: иначе модель останется в памяти видеокарты."""
        if self._run is None:
            self.quit_asked.emit()
            return
        self._is_quitting = True
        self._stop_run()
        self.open_window()

    def _launch_browser(self) -> None:
        self._start.show_launching()
        self._launch_timer.start()
        self._background.do(self._launcher.launch, on_error=self._on_launch_error)

    def _on_launch_error(self) -> None:
        self._launch_timer.stop()
        self._start.show_failed("Chrome не найден")

    def _on_launch_timeout(self) -> None:
        self._start.show_failed("Не открылся. Ещё раз?")

    def _save_choice(self) -> None:
        choice = SavedChoice(self._settings.model, self._settings.persona, self._settings.solver,
                             self._settings.has_avatar)
        self._background.do(lambda: self._choice_file.save(choice))
