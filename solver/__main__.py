"""Запуск из папки A1lTestSolver: python -m solver"""
import asyncio

from .runner import main

if __name__ == "__main__":
    asyncio.run(main())
