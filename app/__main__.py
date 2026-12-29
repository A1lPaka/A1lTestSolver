"""Запуск программы с окном из папки A1lTestSolver: ..\\venv\\Scripts\\pythonw.exe -m app"""
import sys

from app.browser_tabs import BrowserTabs
from app.program import Program
from app.run_thread import RunThread
from app.saved_choice import ChoiceFile
from app.second_start import SecondStart
from app.single_copy import SingleCopy
from app.window_log import start_window_log
from solver.run.browser_use_setup import set_up_browser_use
from solver.run.settings import PROJECT_DIR, Settings
from solver.sources import Chrome, ChromeLauncher
from ui.application import create_application
from ui.screen_fit import fit_to_screen
from ui.theme import Win98Theme


def main() -> int:
    settings = Settings()
    set_up_browser_use()    # после импортов, но до нашего лога, см. browser_use_setup.py
    start_window_log(settings.log_dir)
    application = create_application()
    application.setQuitOnLastWindowClosed(False)    # окно закрыли, а программа живёт в трее
    theme = fit_to_screen(Win98Theme(), application.primaryScreen())
    copy = SingleCopy()
    if not SecondStart(copy, theme).is_place_free():
        return 0
    program = Program(theme,
                      ChromeLauncher(settings.port, settings.chrome_profile), BrowserTabs(Chrome(settings.port)),
                      ChoiceFile(PROJECT_DIR / "window_settings.json", settings.model),
                      lambda choice: RunThread(settings, choice))
    program.quit_asked.connect(application.quit)
    copy.is_busy = lambda: program.is_busy
    copy.leave_asked.connect(program.quit)
    copy.show_asked.connect(program.open_window)
    program.start()
    code = application.exec()
    program.stop()
    copy.release()
    return code


if __name__ == "__main__":
    sys.exit(main())
