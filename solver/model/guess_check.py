"""Поиск вместо догадки: модель не должна отвечать наугад на вопрос, который можно проверить."""
import logging
from typing import Any

from ..run.settings import Settings
from ..session import TestSession
from ..text import _is_nav_text
from .reply import ReplyMemory, answers_in, memory_of, params_of, with_actions


class GuessCheck:
    """Заменяет ответ модели поиском: на вопросах, где модели часто ошибаются, и когда она сама не уверена."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        self._settings = settings
        self._session = session

    def search_instead(self, output: Any, output_format: type) -> Any | None:
        """Ответ модели, в котором сначала идёт поиск. None — поиск не нужен или лимит исчерпан."""
        if not self._settings.search_enabled or self._session.search.is_limit_reached:
            return None
        self._sort_answers(output)
        if self._settings.verify_by_search:
            checked = self._check_answers(output, output_format)
            if checked is not None:
                return checked
        if self._session.search.was_used:
            return None
        return self._check_hesitation(output, output_format)

    @staticmethod
    def _sort_answers(output: Any) -> None:
        """Ответы — сверху вниз по номерам вопросов: так страница не скачет туда-обратно."""
        answers = answers_in(output)
        if len(answers) > 1 and len(answers) == len(output.action):
            output.action.sort(key=lambda action: params_of(action, "answer").question)

    def _check_answers(self, output: Any, output_format: type) -> Any | None:
        """На каждый вопрос на знание — один проверочный поиск. Ответы до первого непроверенного вопроса ставим сразу,
        а по нему ищем."""
        for i, action in enumerate(output.action):
            answer = params_of(action, "answer")
            query = self._required_query(answer, is_first=i == 0) if answer is not None else None
            if not query:
                continue
            logging.info("Вопрос из тех, где модель часто ошибается — сначала проверяю поиском: %s", query)
            question = self._session.question(answer.question)
            if question:
                self._session.hints.remember_first_answer(question, list(answer.values or []))
            before = output.model_dump(exclude_none=True)["action"][:i]
            return with_actions(output, [*before, {"web_search": {"query": query}}], output_format)
        return None

    def _required_query(self, answer: Any, is_first: bool) -> str | None:
        """Что искать для проверки этого ответа. Запоминает вопрос: второй раз он не проверяется."""
        question = self._session.find_question(answer.question)
        checked = self._session.hints.checked
        if question is None or question.key in checked:
            return None
        if is_first and self._session.search.was_used:
            checked.add(question.key)   # только что искали — это ответ по найденному
            return None
        query = self._session.planner.required_query(question)
        if query:
            checked.add(question.key)
        return query

    def _check_hesitation(self, output: Any, output_format: type) -> Any | None:
        """Модель собирается ответить наугад («as a guess», «for now», «наугад») или зациклилась в рассуждениях."""
        answers = answers_in(output)
        clicks = [params_of(action, "click") for action in output.action]
        if not answers and not any(click is not None and not _is_nav_text(click.text or "") for click in clicks):
            return None
        memory = ReplyMemory(memory_of(output))
        if not memory.is_hesitant:
            return None
        question = self._session.question(answers[0].question) if answers else None
        if question and question.ai_options:
            return None   # вариант назвал режим ИИ
        if question and self._session.planner.is_opinion(question):
            return None   # «кто ты из Винкс»: правильного ответа нет — искать бесполезно
        query = (self._session.planner.query(question) if question else None) or memory.search_query
        if not query:
            return None
        logging.info("Модель не уверена в ответе — вместо клика наугад ищу: %s", query)
        return with_actions(output, [{"web_search": {"query": query}}], output_format)
