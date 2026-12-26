"""Ответ Google на вопрос теста: спросить, проверить, запомнить."""
import logging
from dataclasses import dataclass, field

from playwright.async_api import Browser

from ..questions import Question, QuestionRules
from .exact_answer import ExactAnswer
from .forms import AnswerForm, form_for
from .google_chat import GoogleChat
from .google_prompt import GooglePrompt, verdict


@dataclass(frozen=True)
class Advice:
    """Что поставить. Пусто — ответа нет, и trouble объясняет человеку почему."""
    values: list[str] = field(default_factory=list)
    trouble: str = ""


class GoogleAdviser:
    """Один вопрос — один запрос. Ответ не по форме — переспрашивает один раз."""

    def __init__(self, chat: GoogleChat, prompt: GooglePrompt, rules: QuestionRules) -> None:
        self._chat = chat
        self._prompt = prompt
        self._rules = rules
        self._exact = ExactAnswer()
        self._answers: dict[str, list[str]] = {}   # ключ вопроса → ответ, до конца теста

    async def advise(self, browser: Browser, question: Question) -> Advice:
        if question.key in self._answers:
            logging.info("🌐 Об этом вопросе уже спрашивал, беру прежний ответ.")
            return Advice(self._answers[question.key])
        form = form_for(question)
        if self._rules.is_registration_form(question):
            return Advice(trouble="Это форма с личными данными, заполните её сами.")
        if question.needs_picture:
            return Advice(trouble="Вопрос с картинкой, такие Google пока не отправляю.")
        prompt = self._prompt.build(question, form) if form else ""
        if not prompt:
            return Advice(trouble="Вопрос такого вида пока не умею спрашивать у Google.")
        return await self._ask(browser, question, form, prompt)

    async def _ask(self, browser: Browser, question: Question, form: AnswerForm, prompt: str) -> Advice:
        for next_prompt in (prompt, self._prompt.build(question, form, is_retry=True)):
            state = await self._chat.ask(browser, next_prompt)
            if state.trouble:
                return Advice(trouble=f"Google не ответил: {state.trouble}.")
            values = form.values(question, verdict(state.answer))
            if values:
                self._answers[question.key] = self._exact.check(question, values)
                return Advice(self._answers[question.key])
            logging.info("🌐 Ответ не по форме или такого варианта нет.")
        return Advice(trouble="Google дважды ответил не по форме.")
