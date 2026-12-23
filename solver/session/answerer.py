"""Один ответ модели: от её слов до отметки на странице."""
import logging
import re

from browser_use import ActionResult

from ..answers import AnswerError, AnswerWriter
from ..page import QuestionReader, QuestionWaiter, TestPage
from ..questions import OptionMatcher, Question
from ..sources import WebSearch
from ..state import LAST_ACTION
from ..text import clean, short
from .answer_book import AnswerBook
from .navigator import Navigator
from .search_hints import SearchHints


def _listed(values: list[str]) -> str:
    return " | ".join(values)


class Answerer:
    """Ставит ответ, прощает мелкие ошибки модели и записывает результат."""

    def __init__(self, tab: TestPage, reader: QuestionReader, waiter: QuestionWaiter, writers: list[AnswerWriter],
                 navigator: Navigator, book: AnswerBook, hints: SearchHints, search: WebSearch) -> None:
        self._tab = tab
        self._reader = reader
        self._waiter = waiter
        self._writers = {question_type: writer for writer in writers for question_type in writer.types}
        self._navigator = navigator
        self._book = book
        self._hints = hints
        self._search = search
        self._inexact: dict[str, int] = {}   # сколько раз модель написала вариант неточно

    async def answer(self, number: int, shown: Question, values: list[str]) -> ActionResult:
        """number — номер в блоке, shown — вопрос, каким его видела модель."""
        if shown.key in self._book.answers:
            return ActionResult(error=f"В{number} уже отвечен ({self._book.answers[shown.key]}). Повторно не отвечаю.")
        values = self._clean(values)
        if not values:
            return ActionResult(error="Пустой ответ: передай values=['...'].")
        values = self._with_right_stress(shown, values)
        before = await self._reader.read()
        question = before.find(shown.key)
        if question is None:
            self._tab.has_moved_on = True
            return ActionResult(extracted_content=f"В{number} пропущен: вопроса уже нет на странице (она сменилась).")
        error, values = await self._write_forgiving(number, question, values)
        LAST_ACTION["failed"] = bool(error)
        if error:
            return await self._handle_fail(number, question, values, error)
        entry = self._record(number, question, values)
        entry["nav"] = await self._navigator.go_on(question, before)
        return ActionResult(
            extracted_content=f"В{number}: ответ поставлен ({_listed(values)}). {entry['nav']}".strip(),
            long_term_memory=f"Ответил на «{short(question.text, 60)}»: {_listed(values)}")

    # --- что хотела сказать модель ---
    @staticmethod
    def _clean(values: list[str]) -> list[str]:
        """Модель иногда сбивается в JSON и пишет «]}**14**» — убираем обломки скобок, сам ответ остаётся."""
        whole = [re.sub(r"^[\]}][\]}{\[\"*\s]*|(?<=\*)\*+$|\*+$", "", value) if re.match(r"\s*[\]}]", value) else value
                 for value in values]
        return [clean(value) for value in whole if clean(value)]

    def _with_right_stress(self, question: Question, values: list[str]) -> list[str]:
        confirmed = self._hints.confirmed_stress(question)
        if not confirmed or values == [confirmed]:
            return values
        logging.info("Ударение по выдаче поиска: «%s», модель выбрала «%s» — ставлю «%s».", confirmed, values[0], confirmed)
        return [confirmed]

    # --- как поставить ---
    async def _write(self, question: Question, values: list[str]) -> str:
        """Текст ошибки или '', если ответ стоит."""
        try:
            await self._writers[question.type].write(question, values)
        except AnswerError as error:
            return str(error)
        except Exception as error:
            return f"ошибка выполнения: {str(error).splitlines()[0][:200]}"
        return ""

    async def _write_forgiving(self, number: int, question: Question, values: list[str]) -> tuple[str, list[str]]:
        """Вариант написан неточно — берёт ближайший по тексту (при повторной ошибке — смелее).
        Возвращает ошибку и то, что в итоге ставили."""
        error = await self._write(question, values)
        if "не найден" not in error or not question.is_choice:
            return error, values
        self._inexact[question.key] = self._inexact.get(question.key, 0) + 1
        nearest = OptionMatcher(question.option_texts).closest(values, 0.75 if self._inexact[question.key] < 2 else 0.5)
        if not nearest or nearest == values:
            return error, values
        logging.info("🎯 В%d: варианта «%s» нет — беру ближайший: «%s».", number, _listed(values), _listed(nearest))
        return await self._write(question, nearest), nearest

    async def _handle_fail(self, number: int, question: Question, values: list[str], error: str) -> ActionResult:
        logging.info("Ответ на В%d не поставлен: %s", number, error)
        if self._book.add_fail(question):
            if await self._write_nearest(number, question, values):
                error = ""   # как и в старом агенте, ответ при этом не засчитан: см. «Найденные ошибки» в PROGRESS.md
            else:
                self._book.skip(question)
                self._tab.has_moved_on = True
                logging.info("⏭️  В%d не удаётся ответить 3 раза подряд — пропускаю его и иду дальше.", number)
                return ActionResult(error=f"Ответ на В{number} поставить не удалось 3 раза — скрипт пропустил этот вопрос. "
                                          "Отвечай на остальные вопросы из блока.")
        return ActionResult(error=f"Ответ на В{number} НЕ поставлен: {error}")

    async def _write_nearest(self, number: int, question: Question, values: list[str]) -> bool:
        """Третий раз мимо: ставим ближайший к ответу модели вариант (лучше, чем вечный повтор)."""
        if not (question.is_choice and question.options):
            return False
        nearest = OptionMatcher(question.option_texts).closest(values, 0.0)
        if not nearest or await self._write(question, nearest):
            return False
        logging.info("🎯 В%d: 3 раза не удалось — поставил ближайший вариант «%s».", number, _listed(nearest))
        return True

    def _record(self, number: int, question: Question, values: list[str]) -> dict:
        was_searched = self._search.was_used
        self._search.answer_given()
        self._tab.test_frame = question.frame
        self._waiter.answer_given()
        logging.info("✍️  В%d [%s] «%s» → %s", number, question.type.value, short(question.text), _listed(values))
        return self._book.add_answer(question, values, was_searched)
