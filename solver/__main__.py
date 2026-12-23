"""Запуск из папки A1lTestSolver: python -m solver"""
import asyncio

from .run.browser_use_setup import set_up_browser_use
from .run.console_app import ConsoleApp
from .run.settings import Settings

if __name__ == "__main__":
    set_up_browser_use()   # только после импортов, см. browser_use_setup.py
    asyncio.run(ConsoleApp(Settings.from_environment()).run())
