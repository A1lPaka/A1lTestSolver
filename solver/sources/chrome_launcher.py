"""Запуск Chrome для тестов: отдельный профиль и открытый порт управления, как в start_chrome.bat."""
import os
import subprocess
from pathlib import Path

_CHROME_IN_FOLDER = Path("Google/Chrome/Application/chrome.exe")
_FOLDERS = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")   # куда Chrome ставит себя сам


class ChromeLauncher:
    """Открывает Chrome и сразу возвращается: загрузится он через секунду-другую."""

    def __init__(self, port: int, profile: Path) -> None:
        self._port = port
        self._profile = profile   # свой профиль: с обычным Chrome порт управления не откроется

    def launch(self) -> None:
        """Chrome не установлен — FileNotFoundError."""
        subprocess.Popen([str(self._find()), f"--remote-debugging-port={self._port}",
                          f"--user-data-dir={self._profile}"])

    @staticmethod
    def _find() -> Path:
        for folder in filter(None, map(os.environ.get, _FOLDERS)):
            path = Path(folder) / _CHROME_IN_FOLDER
            if path.is_file():
                return path
        raise FileNotFoundError("Chrome не найден: он не установлен или лежит в необычной папке.")
