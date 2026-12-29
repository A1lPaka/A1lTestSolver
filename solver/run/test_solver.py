"""Решатель: кто отвечает на вопросы. TestRun ведёт запуск и не знает, модель это или Google."""
from abc import ABC, abstractmethod
from typing import Any

from ..page import ResultPlace
from ..session import AnswerRecord
from ..sources import ChromeTab
from .preparation import TestPreparation


class TestSolver(ABC):
    """Новый решатель — новый наследник, значение в SolverKind и строка в solvers_list.py."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    async def check(self) -> None:
        """Всё ли готово, до подготовки к тесту. Не готово — ошибка с понятным текстом."""

    @abstractmethod
    async def connect(self, ws_url: str, test_tab: ChromeTab, preparation: TestPreparation) -> None:
        """Подключается к вкладке с тестом. Тема и конспекты в preparation уже готовы."""

    @abstractmethod
    async def run(self) -> None:
        """Решает тест до конца. Не дошёл до конца — ошибка."""

    def stop(self) -> None:
        """Не начинать следующий шаг. Текущий прерывает TestRun."""

    @property
    @abstractmethod
    def answers(self) -> list[AnswerRecord]:
        """Поставленные ответы по порядку, для отчёта."""

    @property
    def steps(self) -> Any:
        """Журнал шагов browser-use, если он есть."""
        return None

    @abstractmethod
    async def read_score(self) -> str:
        """Результат на странице; '' — не найден."""

    @property
    @abstractmethod
    def result_place(self) -> ResultPlace:
        """Где искать результат, когда решатель уже всё освободит."""

    @abstractmethod
    async def release(self) -> None:
        """Освобождает всё, что занял. Сам Chrome остаётся открытым. Вызывается всегда, даже если не подключился."""
