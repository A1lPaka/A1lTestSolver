"""Общая основа точных расчётов."""
from abc import ABC, abstractmethod
from fractions import Fraction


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

    def exact_number(self, text: str) -> Fraction | None:
        """Ответ на вопрос одним числом. None — посчитать нельзя или не ясно, что именно спрашивают."""
        return None

    def hint(self, text: str) -> str:
        """Готовая подсказка для модели или ''."""
        facts = self.facts(text)
        return self.intro + facts if facts else ""
