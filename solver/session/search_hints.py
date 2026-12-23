"""Что выдача поиска говорит о вопросах на экране."""
from ..questions import Question, QuestionRules, SearchEvidence, StressQuestion
from ..text import _stems


class SearchHints:
    """Читает выдачу вместо модели: подсказывает, какой вариант она подтверждает. Помнит, что уже проверено."""

    def __init__(self, rules: QuestionRules) -> None:
        self._rules = rules
        self.checked: set[str] = set()              # вопросы, по которым уже был проверочный поиск
        self._first_answers: dict[str, str] = {}    # ключ вопроса → ответ модели ДО поиска
        self._stresses: dict[str, str] = {}         # ключ вопроса → вариант с ударением по выдаче

    def remember_first_answer(self, question: Question, values: list) -> None:
        if len(values) == 1:
            self._first_answers[question.key] = str(values[0])

    def confirmed_stress(self, question: Question) -> str:
        """Вариант с верным ударением, если выдача его подтвердила. В ударениях модель ненадёжна."""
        return self._stresses.get(question.key, "")

    def evidence(self, questions: list[Question], query: str) -> SearchEvidence | None:
        """Как проверять выдачу по этому запросу. None — непонятно, к какому вопросу он относится."""
        words = set(_stems(query))
        best, best_score = None, 1   # меньше двух общих слов — случайное совпадение
        for question in questions:
            if not question.is_choice or not question.options or self._rules.is_calculation(question):
                continue
            score = len(words & set(_stems(question.text)))
            if score > best_score:
                best, best_score = question, score
        return SearchEvidence(best) if best else None

    def read(self, questions: list[Question], text: str) -> str:
        """Подсказки для модели по тексту выдачи; '' — сказать нечего."""
        numbered = list(enumerate(questions, 1))
        notes = [self._stress_note(number, question, text) for number, question in numbered]
        notes += [self._option_note(number, question, text) for number, question in numbered]
        return "\n".join(note for note in notes if note)

    def _stress_note(self, number: int, question: Question, text: str) -> str:
        stress = StressQuestion(question)
        confirmed = stress.confirmed_option(text) if stress.is_about_stress else None
        if not confirmed:
            return ""
        self._stresses[question.key] = confirmed
        return f"Скрипт: по выдаче поиска для В{number} правильное ударение — «{confirmed}»."

    def _option_note(self, number: int, question: Question, text: str) -> str:
        if not question.is_choice or StressQuestion(question).has_stressed_options:
            return ""
        hint = SearchEvidence(question).hint(text, self._first_answers.get(question.key, ""))
        return f"Скрипт: В{number} — {hint}" if hint else ""
