"""Запуск из папки A1lTestSolver: ..\\venv\\Scripts\\pythonw.exe -m avatar_editor (или start_avatar_editor.bat)"""
import sys

from app.background import Background
from avatar_editor.editor_window import EditorWindow
from ui.application import create_application
from ui.avatar import AvatarFolder
from ui.screen_fit import fit_to_screen
from ui.theme import Win98Theme


def main() -> int:
    application = create_application()
    background = Background()
    window = EditorWindow(fit_to_screen(Win98Theme(), application.primaryScreen()), AvatarFolder(), background)
    window.bring_to_front()
    code = application.exec()    # закрыли окно — программа закончилась
    background.stop()            # дождаться, пока настройки запишутся
    return code


if __name__ == "__main__":
    sys.exit(main())
