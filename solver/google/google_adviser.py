"""Ответ Google на вопрос теста: спросить, проверить, запомнить."""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from playwright.async_api import Browser

from ..action_log import GOOGLE
from ..questions import Question, QuestionRules, QuestionType
from ..text import short
from .exact_answer import ExactAnswer
from .forms import AnswerForm
from .forms_list import form_for
from .google_chat import GoogleChat
from .google_prompt import GooglePrompt, is_excuse, is_not_seen, verdict
from ..page.question_camera import NoPicture, QuestionCamera, Shot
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
        if shot:
            logging.info("📷 Снял вопрос: %d КБ.", len(shot.jpeg) // 1024)
        memory_key = question.key + (shot.source if shot else "")
        if memory_key in self._answers:
            GOOGLE.info("🌐 Об этом вопросе уже спрашивал, беру прежний ответ.")
            return Advice(self._answers[memory_key])
        advice = await self._ask(browser, question, form, shot)
        if advice.values:
            self._answers[memory_key] = advice.values
        if not self._chat.is_still_thinking:
            return advice

        async def late() -> list[str]:
            answer = await self._chat.late_answer()
            values = None if shot and is_not_seen(answer) else self._values(question, form, answer)
            if not values:
                return []
            self._answers[memory_key] = self._exact.check(question, values)
            return self._answers[memory_key]
        return Advice(trouble=f"{advice.trouble} Если он допишет раньше вас, программа поставит ответ сама.", late=late)

    @staticmethod
    def _is_excuse(question: Question, answer: str) -> bool:
        """Варианты Google называет номером, поэтому отговорку за ответ можно принять только в поле ввода."""
        return question.type is QuestionType.TEXT and is_excuse(verdict(answer))

    def _values(self, question: Question, form: AnswerForm, answer: str) -> list[str] | None:
        return None if self._is_excuse(question, answer) else form.values(question, verdict(answer))

    async def _ask(self, browser: Browser, question: Question, form: AnswerForm, shot: Shot | None) -> Advice:
        whole = await self._whole.read(question)
        is_unseen = is_misshapen = is_left_out = False
        is_decoration = shot is not None and not shot.has_options and not self._rules.asks_about_picture(question)
        for _ in range(2):
            if is_unseen and is_decoration:
                shot, is_left_out = None, True   # картинка только мешает: спрашиваем словами
            elif is_unseen:   # прошлый снимок мог застать картинку, пока она появлялась: делаем новый
                try:
                    shot = await self._camera.shoot(question)
                except NoPicture as error:
                    return Advice(trouble=str(error))
            prompt = self._prompt.build(whole, form, shot, is_misshapen, is_left_out)
            if not prompt:
                return Advice(trouble="В вопросе не нашлось текста.")
            state = await self._chat.ask(browser, prompt, shot.jpeg if shot else None)
            if state.trouble:
                return Advice(trouble=f"Google не ответил: {state.trouble}.")
            is_unseen = (shot is not None or is_left_out) and is_not_seen(state.answer)
            if is_unseen:
                GOOGLE.info("🌐 Google не разглядел условие на снимке.")
                continue
            values = self._values(question, form, state.answer)
            if values:
                logging.info("Понял ответ Google так: %s", " | ".join(values))
                return Advice(self._exact.check(question, values))
            if self._is_excuse(question, state.answer):   # второй раз спрашивать незачем: данных не прибавится
                GOOGLE.info("🌐 Вместо ответа Google объяснил, чего ему не хватило.")
                return Advice(trouble=f"Google не хватило данных: «{short(verdict(state.answer))}».")
            GOOGLE.info("🌐 Ответ не по форме или такого варианта нет.")
            is_misshapen = True
        if is_unseen:
            return Advice(trouble="Google не видит условие на снимке вопроса.")
        return Advice(trouble="Google дважды ответил не по форме.")
