"""Вопросы, которым нужны данные из другого вопроса: «период полураспада указан в вопросе 4»."""
import re
from collections.abc import Iterable

from ..questions import Question
from .answer_book import AnswerBook

_OWN_NUMBER_RE = re.compile(r"^\W*(?:(?:вопрос|задание|задача)\s*)?№?\s*(\d{1,3})\s*(?:[.):]|из\b|/)", re.I)
_LINK_RE = re.compile(r"(?<!\w)(?:в|во|из|см\.?|к|по|на)\s+(?:вопрос|задани|задач)\w*\s*№?\s*(\d{1,3})(?!\d|\s*(?:из|/)\s*\d)", re.I)


def number_in(text: str) -> str:
    """Номер, который стоит перед вопросом: «4. Период полураспада…» → «4»."""
    found = _OWN_NUMBER_RE.match(text)
    return found[1] if found else ""


def own_number(question: Question) -> str:
    return question.site_number or number_in(question.text)


class LinkedQuestions:
    """Находит вопрос, на который ссылаются, среди отвеченных и тех, что на экране."""

    def __init__(self, book: AnswerBook) -> None:
        self._book = book

    def is_waiting(self, question: Question, on_page: Iterable[Question] = ()) -> bool:
        """Нужного вопроса ещё никто не видел."""
        number = self._link(question)
        return bool(number) and not self._find(number, on_page)

    def explain(self, question: Question, on_page: Iterable[Question] = ()) -> str:
        """Текст нужного вопроса и ответ на него; '' — вопрос ни на что не ссылается или тот ещё не встречался."""
        number = self._link(question)
        return self._find(number, on_page) if number else ""

    @staticmethod
    def _link(question: Question) -> str:
        found = _LINK_RE.search(question.full_text or question.text)
        return found[1] if found and found[1] != own_number(question) else ""

    def _find(self, number: str, on_page: Iterable[Question]) -> str:
        for record in self._book.log:
            if number_in(record.question) == number:
                return f"Вопрос {number} этого теста: «{record.question}». Ответ на него: {' | '.join(record.values)}."
        for question in on_page:
            if own_number(question) == number:
                return f"Вопрос {number} этого теста: «{question.text}»."
        return ""
