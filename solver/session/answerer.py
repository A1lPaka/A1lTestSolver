"""Один ответ модели: от её слов до отметки на странице."""
import logging
import re

from browser_use import ActionResult

from ..answers import AnswerError, AnswerWriter
from ..events import AnswerGiven, HelpNeeded, Listener
from ..page import QuestionReader, QuestionWaiter, TestPage
from ..questions import OptionMatcher, Question
from ..sources import WebSearch
from ..text import clean, short
from .answer_book import AnswerBook, AnswerRecord
from .missed_question import MissedHelp
from .navigator import Navigator
from .search_hints import SearchHints


def _listed(values: list[str]) -> str:
    return " | ".join(values)


class Answerer:
    """Ставит ответ, прощает мелкие ошибки модели и записывает результат."""

    def __init__(self, tab: TestPage, reader: QuestionReader, waiter: QuestionWaiter, writers: list[AnswerWriter],
                 navigator: Navigator, book: AnswerBook, hints: SearchHints, search: WebSearch,
                 missed: MissedHelp, tell: Listener) -> None:
        self._tab = tab
        self._reader = reader
        self._waiter = waiter
        self._writers = {question_type: writer for writer in writers for question_type in writer.types}
        self._navigator = navigator
        self._book = book
        self._hints = hints
        self._search = search
        self._missed = missed
        self.human_question = ""   # номер вопроса, на который сейчас должен ответить человек
        self.date_for_human: Question | None = None   # дата, которую программа поставить не смогла
        self._tell = tell
        self._refused: dict[str, list[str]] = {}   # какой ответ на вопрос не встал в прошлый раз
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
        logging.info("Ставлю ответ на В%d: %s", number, _listed(values))
        error, values = await self._write_forgiving(number, question, values)
        self._book.last_action_failed = bool(error)
        if error:
            logging.info("Ответ на В%d не поставлен: %s", number, error)
            if not self._book.add_fail(question):
                return ActionResult(error=f"Ответ на В{number} НЕ поставлен: {error}{self._same_again(question, values)}")
            nearest = await self._write_nearest(number, question, values)
            if nearest is None:
                return self._skip(number, question)
            values = nearest   # ответ стоит: дальше всё как после обычного ответа
            self._book.last_action_failed = False
        record = self._record(number, question, values)
        missed = await self._missed.number_to_wait(await self._reader.read())
        if missed:   # ждать здесь нельзя: у шага browser-use есть предел времени. Ждёт TestSession перед следующим шагом
            self._tab.has_moved_on = True
            self.human_question = missed
            record.after = f"На странице ещё вопрос {missed}, на него ответит человек: ничего не нажимай, подожди."
        else:
            record.after = await self._navigator.go_on(question, before)
        return ActionResult(
            extracted_content=f"В{number}: ответ поставлен ({_listed(values)}). {record.after}".strip(),
            long_term_memory=f"Ответил на «{short(question.text, 60)}»: {_listed(values)}")

    def _same_again(self, question: Question, values: list[str]) -> str:
        """Маленькая модель часто шлёт отклонённый ответ ещё раз без изменений."""
        is_same = self._refused.get(question.key) == values
        self._refused[question.key] = values
        return " Точно такой же ответ уже был отклонён: исправь его, а не повторяй." if is_same else ""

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
            logging.info("Непредвиденная ошибка, пока ставил ответ:", exc_info=True)
            return f"ошибка выполнения: {(str(error) or repr(error)).splitlines()[0][:200]}"
        return ""

    async def _write_forgiving(self, number: int, question: Question, values: list[str]) -> tuple[str, list[str]]:
        """Вариант написан неточно — берёт ближайший по тексту (при повторной ошибке — смелее).
        Возвращает ошибку и то, что в итоге ставили."""
        error = await self._write(question, values)
        if "не найден" not in error or not question.is_choice:
            return error, values
        self._inexact[question.key] = self._inexact.get(question.key, 0) + 1
        # поиск назвал ответ — наполовину похожий по буквам не берём: с третьего раза встанет найденное
        is_strict = self._inexact[question.key] < 2 or bool(self._hints.leader(question))
        nearest = OptionMatcher(question.option_texts).closest(values, 0.75 if is_strict else 0.5)
        if not nearest or nearest == values:
            return error, values
        logging.info("🎯 В%d: варианта «%s» нет — беру ближайший: «%s».", number, _listed(values), _listed(nearest))
        return await self._write(question, nearest), nearest

    def _skip(self, number: int, question: Question) -> ActionResult:
        if question.has_date:   # пропущенную дату сайт оставит пустой: её поставит человек перед следующим шагом
            self.date_for_human = question
            self._tab.has_moved_on = True
            return ActionResult(error=f"Дату в В{number} поставит человек: ничего не нажимай, подожди.")
        self._book.skip(question)
        self._tell(HelpNeeded(f"Не получилось ответить на «{short(question.text)}». Ответьте на этот вопрос сами."))
        self._tab.has_moved_on = True
        logging.info("⏭️  В%d не удаётся ответить 3 раза подряд — пропускаю его и иду дальше.", number)
        return ActionResult(error=f"Ответ на В{number} поставить не удалось 3 раза — скрипт пропустил этот вопрос. "
                                  "Отвечай на остальные вопросы из блока.")

    async def _write_nearest(self, number: int, question: Question, values: list[str]) -> list[str] | None:
        """Третий раз мимо: ставим найденное поиском, а если он не помог — ближайший к ответу модели (лучше, чем вечный повтор).
        Возвращает, что поставили; None — не вышло и это."""
        if not (question.is_choice and question.options):
            return None
        found = self._hints.leader(question)
        nearest = [found] if found else OptionMatcher(question.option_texts).closest(values, 0.0)
        if not nearest or await self._write(question, nearest):
            return None
        logging.info("🎯 В%d: 3 раза не удалось — поставил «%s» (%s).", number, _listed(nearest),
                     "нашёл поиск" if found else "ближайший по тексту")
        self._tell(HelpNeeded(f"Ответ на «{short(question.text)}» — догадка: «{_listed(nearest)}». Проверьте его."))
        return nearest

    def _record(self, number: int, question: Question, values: list[str]) -> AnswerRecord:
        was_searched = self._search.was_used
        self._search.answer_given()
        self._tab.test_frame = question.frame
        self._waiter.answer_given()
        logging.info("✍️  В%d [%s] «%s» → %s", number, question.type.value, short(question.text), _listed(values))
        reason = self._hints.explain(question, values)
        if was_searched and reason:
            logging.info("📌 Почему так: %s", reason)
        self._tell(AnswerGiven(question.text, values))
        return self._book.add_answer(question, values, was_searched)
