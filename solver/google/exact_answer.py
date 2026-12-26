"""Сверка ответа Google с точным расчётом скрипта."""
import logging
import re
from fractions import Fraction

from ..questions import Question, QuestionType
from ..solvers import all_solvers

_NUMBER_RE = re.compile(r"[-+−–]?\s*\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?")


def _number(text: str) -> Fraction | None:
    """«−2», «0,5», «x = 1/2». None — в тексте не ровно одно число."""
    text = re.sub(r"^\s*[A-Za-zА-Яа-я|]+[_₀-₉\d]*\|?\s*=", "", text)
    found = _NUMBER_RE.findall(text)
    if len(found) != 1:
        return None
    try:
        return Fraction(re.sub("[−–]", "-", found[0]).replace(" ", "").replace(",", "."))
    except ZeroDivisionError:
        return None


def _written(number: Fraction) -> str:
    """Конечная дробь — десятичной («0.5»), остальные — обыкновенной («1/3»)."""
    decimal = f"{float(number):.10g}"
    return decimal if Fraction(decimal) == number else str(number)


class ExactAnswer:
    """Если скрипт сам точно посчитал ответ, а Google не согласен, верим скрипту. Не уверен, что понял вопрос, — молчит."""

    def __init__(self) -> None:
        self._solvers = all_solvers()

    def check(self, question: Question, values: list[str]) -> list[str]:
        """Ответ, который нужно ставить."""
        exact = next((number for solver in self._solvers if (number := solver.exact_number(question.text)) is not None), None)
        if exact is None:
            return values
        counted = self._as_values(question, exact)
        if counted is None or len(values) == 1 and _number(values[0]) == exact:
            return values
        logging.info("🧮 Google ответил «%s», а точный расчёт — «%s». Верю расчёту.", " | ".join(values), counted[0])
        return counted

    @staticmethod
    def _as_values(question: Question, exact: Fraction) -> list[str] | None:
        """Расчёт в виде ответа. None — среди вариантов такого числа нет или их несколько."""
        if question.type is QuestionType.SINGLE:
            same = [text for text in question.option_texts if _number(question.legend.get(text, text)) == exact]
            return same if len(same) == 1 else None
        if question.type is QuestionType.TEXT and len(question.fields) == 1:
            return [_written(exact)]
        return None
