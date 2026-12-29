"""Строки самих вопросов: чтобы не принять условие задачи за результат теста."""
import re

from ..page_phrases import RESULT_PAGE_RE, SURE_RESULT_RE
from ..questions import Question
from ..questions.question import without_site_number


def _packed(text: str) -> str:
    """Без пробелов и знаков: на странице «4/5?*», а в вопросе «4/5? *»."""
    return "".join(re.findall(r"[\w/%]", without_site_number(text.strip()).lower()))


class QuestionLines:
    """Помнит тексты всех увиденных вопросов. «Как верно сравнить дроби 5/6 и 4/5?» похоже на «верно 5/6», но это не балл."""

    def __init__(self) -> None:
        self._texts: dict[str, None] = {}   # словарь вместо множества: порядок всегда один

    def remember(self, question: Question) -> None:
        for text in (question.text, question.all_words()):
            self._texts[_packed(text)] = None

    def drop_from(self, text: str) -> str:
        """Текст страницы без строк, которые похожи на результат, но взяты из вопросов."""
        return "\n".join(line for line in text.split("\n") if not self._is_from_question(line))

    def _is_from_question(self, line: str) -> bool:
        if not RESULT_PAGE_RE.search(line) or SURE_RESULT_RE.search(line):
            return False   # «Ваш результат» — всегда результат: экран с ним иногда сам читается как вопрос
        packed = _packed(line)
        return any(packed in text for text in self._texts)
