"""Что поиск говорит о вопросах на экране: память об итогах и пояснения для модели."""
from ..questions import Question, QuestionRules, SearchEvidence, StressQuestion
from ..sources import Agreement, Source, Verdict
from ..text import _norm_ru, _stems, short

_NOT_SURE = {
    Agreement.DISPUTE: "Источники СПОРЯТ, уверенной подсказки нет: {votes}. Не выбирай только по числу: посмотри, где ответ "
                       "сказан прямо (определение, факт, цитата) и какому сайту больше веры.",
    Agreement.WEAK: "Ответ назвали только ИИ или чужие тесты, обычные сайты его НЕ подтвердили{votes}. Это слабый довод: "
                    "сверь его со своими знаниями.",
    Agreement.NOTHING: "Ответа на этот вопрос в найденном НЕ ВИДНО. Не выдавай найденное за подтверждение: отвечай по своим "
                       "знаниям, а в memory напиши «в поиске ответа нет».",
}


class SearchHints:
    """Помнит, что уже проверено, что модель думала до поиска и чем поиск кончился."""

    def __init__(self, rules: QuestionRules) -> None:
        self._rules = rules
        self.checked: set[str] = set()              # вопросы, по которым уже был проверочный поиск
        self._first_answers: dict[str, str] = {}    # ключ вопроса → ответ модели ДО поиска
        self._verdicts: dict[str, Verdict] = {}     # ключ вопроса → итог поиска

    def remember_first_answer(self, question: Question, values: list) -> None:
        if len(values) == 1:
            self._first_answers[question.key] = str(values[0])

    def remember_verdict(self, question: Question, verdict: Verdict) -> None:
        self._verdicts[question.key] = verdict

    def confirmed_stress(self, question: Question) -> str:
        """Вариант с верным ударением, если сайты на нём сошлись. В ударениях модель ненадёжна."""
        verdict = self._verdicts.get(question.key)
        return verdict.leader if verdict and StressQuestion(question).is_about_stress else ""

    def leader(self, question: Question) -> str:
        """Вариант, на котором сошёлся поиск; '' — такого нет."""
        verdict = self._verdicts.get(question.key)
        return verdict.leader if verdict and verdict.leader in question.option_texts else ""

    def is_disputed(self, question: Question) -> bool:
        verdict = self._verdicts.get(question.key)
        return bool(verdict) and verdict.agreement is Agreement.DISPUTE

    def evidence(self, questions: list[Question], query: str) -> SearchEvidence | None:
        """Как проверять найденное по этому запросу. None — непонятно, к какому вопросу он относится."""
        questions = [question for question in questions if not self._rules.is_calculation(question)]
        if len(questions) == 1:
            return SearchEvidence(questions[0])
        words = set(_stems(query))
        best, best_score = None, 1   # меньше двух общих слов — случайное совпадение
        for question in questions:
            score = len(words & set(_stems(question.text)))
            if score > best_score:
                best, best_score = question, score
        return SearchEvidence(best) if best else None

    # --- пояснения ---
    def note(self, question: Question, verdict: Verdict) -> str:
        """Подсказка модели; '' — сказать нечего."""
        votes = self._listing(verdict)
        if verdict.agreement in _NOT_SURE:
            if verdict.agreement is Agreement.WEAK and votes:
                votes = f": {votes}"
            return _NOT_SURE[verdict.agreement].format(votes=votes)
        if not verdict.leader:
            return ""
        start = "Источники сходятся" if verdict.agreement is Agreement.AGREE else "Ответ прямо назвал только один сайт"
        prior = self._first_answers.get(question.key, "")
        doubt = f" До поиска ты выбрал «{prior}»: сравни." if prior and _norm_ru(prior) != _norm_ru(verdict.leader) else ""
        return f"{start}: {votes}.{doubt}"

    def explain(self, question: Question, values: list[str]) -> str:
        """Для лога: что поиск говорит о выбранном ответе; '' — поиска не было."""
        verdict = self._verdicts.get(question.key)
        if verdict is None:
            return ""
        voters = verdict.votes.get(values[0], []) if len(values) == 1 else []
        support = f"за этот ответ {self._names(voters)}" if voters else "прямых голосов за этот ответ нет" if verdict.votes else ""
        return "; ".join(part for part in (verdict.agreement.value, support) if part)

    def _listing(self, verdict: Verdict) -> str:
        return "; ".join(f"«{short(option, 60)}» — {self._names(voters)}" for option, voters in verdict.votes.items())

    @staticmethod
    def _names(voters: list[Source]) -> str:
        return f"{len(voters)} ({', '.join(source.site for source in voters[:4])}{', …' if len(voters) > 4 else ''})"
