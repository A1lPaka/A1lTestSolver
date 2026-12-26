"""Ответ Google на вопрос теста: спросить, проверить, запомнить."""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from playwright.async_api import Browser

from ..questions import Question, QuestionRules
from .exact_answer import ExactAnswer
from .forms import AnswerForm
from .forms_list import form_for
from .google_chat import GoogleChat
from .google_prompt import GooglePrompt, verdict
from .question_camera import NoPicture, QuestionCamera, Shot
from .whole_question import WholeQuestion


@dataclass(frozen=True)
class Advice:
    """Что поставить. Пусто — ответа нет, и trouble объясняет человеку почему."""
    values: list[str] = field(default_factory=list)
    trouble: str = ""
    late: Callable[[], Awaitable[list[str]]] | None = None   # Google ещё думает: вдруг ответит раньше человека


class GoogleAdviser:
    """Один вопрос — один запрос. Ответ не по форме — переспрашивает один раз."""

    def __init__(self, chat: GoogleChat, prompt: GooglePrompt, camera: QuestionCamera, rules: QuestionRules) -> None:
        self._chat = chat
        self._prompt = prompt
        self._camera = camera
        self._rules = rules
        self._exact = ExactAnswer()
        self._whole = WholeQuestion()
        self._answers: dict[str, list[str]] = {}   # вопрос и его картинка → ответ, до конца теста

    async def advise(self, browser: Browser, question: Question) -> Advice:
        form = form_for(question)
        if self._rules.is_registration_form(question):
            return Advice(trouble="Это форма с личными данными, заполните её сами.")
        obstacle = form.obstacle(question)
        if obstacle:
            return Advice(trouble=obstacle)
        try:
            shot = await self._camera.shoot(question)
        except NoPicture as error:
            return Advice(trouble=str(error))
        memory_key = question.key + (shot.source if shot else "")
        if memory_key in self._answers:
            logging.info("🌐 Об этом вопросе уже спрашивал, беру прежний ответ.")
            return Advice(self._answers[memory_key])
        advice = await self._ask(browser, question, form, shot)
        if advice.values:
            self._answers[memory_key] = advice.values
        if not self._chat.is_still_thinking:
            return advice

        async def late() -> list[str]:
            values = form.values(question, verdict(await self._chat.late_answer()))
            if not values:
                return []
            self._answers[memory_key] = self._exact.check(question, values)
            return self._answers[memory_key]
        return Advice(trouble=f"{advice.trouble} Если он допишет раньше вас, программа поставит ответ сама.", late=late)

    async def _ask(self, browser: Browser, question: Question, form: AnswerForm, shot: Shot | None) -> Advice:
        whole = await self._whole.read(question)
        for is_retry in (False, True):
            prompt = self._prompt.build(whole, form, shot, is_retry)
            if not prompt:
                return Advice(trouble="В вопросе не нашлось текста.")
            state = await self._chat.ask(browser, prompt, shot.jpeg if shot else None)
            if state.trouble:
                return Advice(trouble=f"Google не ответил: {state.trouble}.")
            values = form.values(question, verdict(state.answer))
            if values:
                return Advice(self._exact.check(question, values))
            logging.info("🌐 Ответ не по форме или такого варианта нет.")
        return Advice(trouble="Google дважды ответил не по форме.")
