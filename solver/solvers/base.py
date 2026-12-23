"""Общая основа точных расчётов."""
from abc import ABC, abstractmethod


class FactSolver(ABC):
    """Считает то, в чём модель часто ошибается: знаки, буквы алфавита, полутоны.
    Новый расчёт — новый наследник и строка в solvers/__init__.py."""

    intro = ""   # что стоит перед расчётом в подсказке для модели

    @abstractmethod
    def recognizes(self, text: str) -> bool:
        """Вопрос по теме этого расчёта."""

    @abstractmethod
    def facts(self, text: str) -> str:
        """Что посчитано точно. Пусто — считать нечего."""

    def hint(self, text: str) -> str:
        """Готовая подсказка для модели или ''."""
        facts = self.facts(text)
        return self.intro + facts if facts else ""
