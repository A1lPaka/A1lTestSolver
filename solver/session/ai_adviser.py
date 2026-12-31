"""Режим ИИ как запасной источник."""
import re

from playwright.async_api import Browser

from ..questions import OptionMatcher, Question, QuestionType, StressQuestion
from ..run.settings import Settings
from ..sources import AiMode, Source, SourceKind
from .ai_prompt import AiPrompt
from .search_planner import SearchPlanner
from .subject import TestSubject

AI_SITE = "ИИ Google"   # так же называется блок ИИ в обычной выдаче Google
_EMPTY_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[\s.]*$", re.I | re.M)   # слово ответа не прочиталось
_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[ \t]*(.+)$", re.I | re.M)


class AiAdviser:
    """Спрашивает режим ИИ о вопросе. Это запасной источник: зовут его, только когда поиск ответа не дал."""

    def __init__(self, planner: SearchPlanner, ai_mode: AiMode, settings: Settings, subject: TestSubject) -> None:
        self._planner = planner
        self._ai_mode = ai_mode
        self._subject = subject
        self._prompt = AiPrompt(settings.ai_question_chars, [settings.registration_name, settings.registration_school])

    async def ask(self, browser: Browser | None, question: Question) -> Source | None:
        """Ответ ИИ как ещё один источник. None — вопрос ему не подходит или ответа нет."""
        if browser is None or not self._ai_mode.is_available or not self._planner.suits_ai(question):
            return None
        prompt = self._prompt.build(question, self._subject.title_line)
        answer = await self._ai_mode.ask(browser, prompt) if prompt else ""
        if not answer or _EMPTY_VERDICT_RE.search(answer):   # во втором случае слово ответа не прочиталось
            return None
        return Source(AI_SITE, SourceKind.AI, "", " ".join(answer.split()), engines=["режим ИИ"],
                      option=self._named(question, answer))

    def _named(self, question: Question, answer: str) -> str:
        """Что ИИ назвал ответом. У вопроса с вариантами — только если это явно один из них."""
        found = _VERDICT_RE.search(answer)
        if not found:
            return ""
        return " | ".join(self._options(question, found[1])) if question.is_choice else found[1].strip()

    def _options(self, question: Question, verdict: str) -> list[str]:
        """Варианты, которые ИИ назвал явно; пусто — хоть что-то из названного непонятно."""
        parts = verdict.split("|") if question.type is QuestionType.MULTI else [verdict]
        parts = [re.sub(r"\s+(?=[.,;:!?])", "", part) for part in parts]   # «д.н.э .»
        options = [self._option(question, part.strip()) or self._option(question, part.strip().rstrip(".;")) for part in parts if part.strip()]
        is_clear = all(options) and (not question.required_count or len(options) == question.required_count)
        return options if is_clear else []

    @staticmethod
    def _option(question: Question, verdict: str) -> str:
        """Вариант с таким текстом; '' — такого нет или подходят несколько."""
        stress = StressQuestion(question)
        if stress.has_stressed_options:
            return stress.confirmed_option(verdict) or ""
        # у варианта с легендой («1» — «18 лет») ИИ видел расшифровку
        texts = [question.legend.get(text, text) for text in question.option_texts]
        index, _ = OptionMatcher(texts).find(verdict)
        return "" if index is None else question.option_texts[index]
