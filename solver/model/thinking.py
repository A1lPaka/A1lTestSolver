"""Когда модели думать перед ответом."""
import re
from dataclasses import dataclass
from typing import Any

from ..questions import Question, QuestionType, without_site_number
from ..run.settings import Settings
from ..session import TestSession
from ..solvers import LinearSystemSolver, MatrixSolver

_FOUND_MARK = "Результаты поиска"   # так начинается выдача, которую модель получает от web_search
_HOW_TO_RE = re.compile(r"\bкак(?:им)?\b|способ|метод|помощ", re.I)
# «До скольких градусов», «какой быстрее»: ответ собирается из двух мест конспекта или из таблицы
_COMPARE_RE = re.compile(r"скольк|во сколько|реже|чаще|больше|меньше|дольше|быстрее|медленнее|раньше|позже|наибол|наимен|сам(?:ый|ая|ое|ые)\b", re.I)
_LONG_ANSWER = (QuestionType.ORDER, QuestionType.MULTI, QuestionType.MATCH_DRAG)

_Numbered = list[tuple[int, Question]]   # вопросы с номерами из блока: В1, В2, …


@dataclass(frozen=True)
class Thinking:
    """Решение на один шаг. mode — False, True или уровень («medium») у gpt-oss."""
    mode: bool | str
    reason: str


def _message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    return " ".join(getattr(part, "text", "") or "" for part in (content or []))


class ThinkingPolicy:
    """Решает, думать ли на этом шаге. Размышления точнее, но в несколько раз дольше: включаем, где они помогают."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        self._settings = settings
        self._session = session
        self.can_think = True   # модель без режима размышлений ответит ошибкой, и QuizModel поставит False

    def decide(self, messages: list) -> Thinking:
        thinking = self._by_questions(messages)
        if thinking.mode and not self.can_think:
            return Thinking(False, "модель не умеет размышлять")
        if thinking.mode and self._session.ready and self._session.images and not self._is_board_task():
            # со снимком Gemma в размышлениях зацикливается («ТПО or ТПО or …») и тратит минуту впустую
            return Thinking(False, "к шагу приложен снимок — размышления со снимком зацикливаются")
        return thinking

    def _is_board_task(self) -> bool:
        """Задача по доске (шахматы): со снимком думаем только на ней. Проверено на qwen: мат и ходы считает верно."""
        return ("gemma" not in self._settings.model.lower()
                and all(self._session.rules.difficulty.is_board_task(question) for question in self._session.shown))

    # --- решение по вопросам на экране ---
    def _by_questions(self, messages: list) -> Thinking:
        """Причины проверяются по порядку: срабатывает первая подошедшая."""
        if self._settings.think_mode != "auto":
            return Thinking(self._settings.think_mode, "задано в настройках")
        if self._session.book.last_action_failed:
            return Thinking(True, "прошлое действие не удалось")
        shown = self._session.shown if self._session.ready else []
        if not shown:
            return Thinking(False, "вопросов на экране нет — навигация")
        questions = [(number, question) for number, question in enumerate(shown, 1)
                     if not self._session.planner.is_opinion(question)]
        if not questions:
            return self._about_opinion()
        has_found = _FOUND_MARK in " ".join(_message_text(message) for message in messages[-3:])
        return (self._about_picture(questions)
                or self._about_language(questions)
                or (None if has_found else self._before_search(questions))
                or self._about_exception(questions)
                or (self._after_search(questions) if has_found else None)
                or self._about_notes(questions)
                or self._about_difficulty(questions)
                or self._about_calculation(questions))

    def _about_opinion(self) -> Thinking:
        if self._settings.persona:
            return Thinking(True, "тест-личность — обдумываю ответ в образе персонажа")
        return Thinking(False, "тест-личность — правильного ответа нет")

    @staticmethod
    def _about_picture(questions: _Numbered) -> Thinking | None:
        for number, question in questions:
            is_counted = MatrixSolver().facts(question.text) or LinearSystemSolver().is_solved(question.text)
            if is_counted and not _HOW_TO_RE.search(question.text):
                if len(questions) == 1:
                    return Thinking(False, "ответ уже посчитал скрипт")
                continue
            picture = question.picture
            if picture.holds_question or picture.holds_codes or picture.was_read:
                return Thinking(True, f"В{number} — условие на картинке: прочитать и решить по шагам")
        return None

    def _about_language(self, questions: _Numbered) -> Thinking | None:
        for number, question in questions:
            if self._session.rules.is_language_gap(question):
                return Thinking(False, f"В{number} — пропуск в иностранном предложении: размышления тут не помогают")
        return None

    def _before_search(self, questions: _Numbered) -> Thinking | None:
        """Скрипт всё равно заменит ответ поиском — размышлять до поиска бесполезно (лишние 5–50 сек)."""
        search = self._session.search
        if (self._settings.verify_by_search and self._settings.search_enabled
                and not search.was_used and not search.is_limit_reached
                and any(self._session.planner.required_query(question) for _, question in questions)):
            return Thinking(False, "сначала поиск в интернете, размышления — после него")
        return None

    def _about_exception(self, questions: _Numbered) -> Thinking | None:
        """«В каком варианте ошибка / что лишнее / кроме…»: без размышлений модель пробегает варианты глазами
        и пишет «все верны», с размышлениями проверяет каждый по отдельности."""
        for number, question in questions:
            if self._session.rules.asks_exception(question) and question.is_choice:
                return Thinking(True, f"В{number} — найти ошибку / лишнее: проверить каждый вариант")
        return None

    def _after_search(self, questions: _Numbered) -> Thinking:
        if any(self._session.hints.is_disputed(question) for _, question in questions):
            return Thinking(True, "источники спорят — взвешиваю, кому верить")
        if any(self._session.rules.asks_meaning(question) for _, question in questions):
            return Thinking(True, "смысловой вопрос — сверяю найденное с вариантами")
        if any(question.type is QuestionType.MULTI for _, question in questions):
            return Thinking(True, "несколько верных — сверяю каждый вариант с найденным")
        return Thinking(False, "ответ берётся из найденного в интернете")

    def _about_notes(self, questions: _Numbered) -> Thinking | None:
        """Найти место в конспекте модель может и сразу; думать — где надо сопоставить даты, посчитать, проверить варианты."""
        if not all(self._is_in_notes(question) for _, question in questions):
            return None
        if any(question.type in _LONG_ANSWER or re.search(r"\d", without_site_number(question.text)) or _COMPARE_RE.search(question.text)
               for _, question in questions):
            return Thinking(True, "собираю ответ по конспекту")
        return Thinking(False, "ответ есть в конспекте")

    def _is_in_notes(self, question: Question) -> bool:
        return self._session.planner.is_in_notes(question) or (
            self._session.subject.has_whole_notes and question.type in (QuestionType.ORDER, QuestionType.MATCH_DRAG))

    def _about_difficulty(self, questions: _Numbered) -> Thinking | None:
        for number, question in questions:
            reason = self._session.rules.difficulty.reason(question)
            if reason:
                return Thinking(True, f"В{number} — {reason}")
        for number, question in questions:
            if self._session.rules.asks_meaning(question):
                return Thinking(True, f"В{number} — анализ текста (смысл / приём)")
        return None

    def _about_calculation(self, questions: _Numbered) -> Thinking:
        count = sum(1 for _, question in questions if self._session.rules.is_calculation(question))
        if count >= 2:
            # несколько задач за один ответ: без размышлений модель путается в арифметике (240/12 → «24»)
            return Thinking(True, f"{count} расчёта(ов) на шаге — считаю по шагам")
        if count:
            return Thinking(False, "простой расчёт — справится без размышлений")
        return Thinking(False, "вопрос на знание — при сомнении сработает поиск")
