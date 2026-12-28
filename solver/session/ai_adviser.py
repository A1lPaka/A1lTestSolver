"""Совет режима ИИ к вопросам на экране."""
import logging
import re

from playwright.async_api import Browser

from ..events import Listener, searching
from ..questions import OptionMatcher, Question, QuestionType, StressQuestion
from ..run.settings import Settings
from ..sources import AiMode
from .ai_prompt import AiPrompt
from .search_planner import SearchPlanner

_EMPTY_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[\s.]*$", re.I | re.M)   # слово ответа не прочиталось
_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[ \t]*(.+)$", re.I | re.M)


class AiAdviser:
    """Спрашивает режим ИИ о вопросе один раз и помнит ответ, пока вопрос на экране."""

    def __init__(self, planner: SearchPlanner, ai_mode: AiMode, settings: Settings,
                 tell: Listener = lambda event: None) -> None:
        self._planner = planner
        self._ai_mode = ai_mode
        self._tell = tell
        self._prompt = AiPrompt(settings.ai_question_chars, [settings.registration_name, settings.registration_school])
        self._answers: dict[str, str] = {}   # ключ вопроса → ответ; пусто — спрашивали, но не ответил

    async def advise(self, browser: Browser | None, questions: list[Question]) -> None:
        """Записывает совет прямо в вопросы."""
        for question in questions:
            if question.key not in self._answers and not await self._ask(browser, question):
                continue
            question.ai_answer = self._answers[question.key]
            question.ai_options = self._options(question)

    async def _ask(self, browser: Browser | None, question: Question) -> bool:
        """False — об этом вопросе не спрашиваем."""
        if browser is None or not self._ai_mode.is_available or not self._planner.suits_ai(question):
            return False
        prompt = self._prompt.build(question)
        if not prompt:
            return False
        with searching(self._tell):
            answer = await self._ai_mode.ask(browser, prompt)
        if _EMPTY_VERDICT_RE.search(answer):
            logging.info("🤖 Самого ответа в тексте нет — дальше обычный поиск.")
            answer = ""
        self._answers[question.key] = answer
        if answer:
            logging.info("🤖 Совпало с вариантами: %s", " | ".join(self._options(question)) or "нет, решает модель")
        return True

    def _options(self, question: Question) -> list[str]:
        """Варианты, которые ИИ назвал явно; пусто — хоть что-то из названного непонятно."""
        found = _VERDICT_RE.search(self._answers[question.key])
        if not found or not question.is_choice:
            return []
        parts = found[1].split("|") if question.type is QuestionType.MULTI else [found[1]]
        options = [self._option(question, part.strip().rstrip(".;")) for part in parts if part.strip()]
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
