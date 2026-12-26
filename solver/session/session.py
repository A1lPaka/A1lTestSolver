"""Прохождение теста: кто и в каком порядке работает."""
import asyncio
import logging

from browser_use import ActionResult

from ..answers import WRITER_CLASSES, DropdownWriter, Mouse
from ..events import HelpNeeded, Listener, QuestionShown
from ..page import (
    PageDescriber, PageSnapshot, PageView, PassagePicker, PictureLabels, PictureReader, QuestionDescriber, QuestionReader,
    QuestionWaiter, ResultReader, TestPage,
)
from ..questions import Question, QuestionRules
from ..run.settings import Settings
from ..sources import AiMode, ImageSearch, ReferenceLibrary, WebSearch
from .ai_adviser import AiAdviser
from .answer_book import AnswerBook
from .answerer import Answerer
from .finish_guard import FinishGuard
from .navigator import Navigator
from .numbering import find_by_number
from .search_hints import SearchHints
from .search_planner import SearchPlanner
from .subject import TestSubject


class TestSession:
    """Бригадир: сам страницу не читает и не нажимает, а зовёт тех, кто умеет."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, settings: Settings, subject: TestSubject, library: ReferenceLibrary, tell: Listener) -> None:
        """subject и library готовы до начала теста, а память об ответах и счётчик поисков здесь начинаются с нуля."""
        self._settings = settings
        self._tell = tell
        self.subject = subject
        self.library = library   # конспекты и текст произведения
        self.search = WebSearch(settings)
        self.rules = QuestionRules()
        self.shown: list[Question] = []   # вопросы, показанные модели на этом шаге (В1, В2, ...)
        self.images: list[str] = []       # снимки вопросов с картинками для этого шага
        self.all_done = False             # отвечено всё, что видно, и кнопки «Далее» нет

        self.tab = TestPage()
        self.book = AnswerBook()
        self.hints = SearchHints(self.rules)
        self.planner = SearchPlanner(self.subject, self.rules, self.library, settings)
        self._adviser = AiAdviser(self.planner, AiMode(settings), settings)
        self.result = ResultReader(self.tab)
        self._reader = QuestionReader(self.tab)
        self._waiter = QuestionWaiter(self.tab, self._reader, self.book.is_answered, settings)
        self._pictures = PictureReader(PictureLabels(self.tab, self.rules, ImageSearch(settings), settings), settings)
        self._passages = PassagePicker(self.library, self.rules)
        self._describer = PageDescriber(QuestionDescriber(self.rules), settings)

        mouse = Mouse(self.tab)
        writers = [writer_class(self.tab, self._reader, mouse) for writer_class in WRITER_CLASSES]
        self._dropdowns = next(writer for writer in writers if isinstance(writer, DropdownWriter))
        self._navigator = Navigator(self.tab, self._reader, self._waiter, mouse, self.book, settings)
        self._finish = FinishGuard(self.tab, self._waiter, self.result, self._navigator, self.book)
        self._answerer = Answerer(self.tab, self._reader, self._waiter, writers, self._navigator, self.book, self.hints,
                                  self.search, tell)
        self._unknown_number = ""         # о каком нераспознанном вопросе уже сообщили

    @property
    def ready(self) -> bool:
        return self.tab.is_ready

    # --- вопросы на экране ---
    def question(self, number: int) -> Question | None:
        """Вопрос В{number} из блока."""
        return self.shown[number - 1] if 1 <= number <= len(self.shown) else None

    def find_question(self, number: int) -> Question | None:
        """То же, но понимает и номер с сайта («13»), который модель часто пишет вместо «В1»."""
        found = find_by_number(self.shown, number)
        return self.question(found) if found else None

    # --- шаг модели ---
    async def observe(self) -> str:
        """Блок «ВОПРОСЫ НА СТРАНИЦЕ» для модели — добавляется к каждому шагу."""
        self.tab.has_moved_on = False
        await self.tab.close_popups()
        await self.tab.open_details()
        snapshot = await self._waiter.wait()
        if snapshot.questions and await self.tab.wait_images():
            snapshot = await self._reader.read()   # картинка догрузилась — теперь она видна как часть вопроса
        snapshot = await self._navigator.skip_intro(snapshot)
        snapshot = await self._navigator.leave_answered_page(snapshot)
        self.book.return_skipped(snapshot)
        await self._finish.look_at_counter()
        snapshot = await self._navigator.continue_test(snapshot)
        snapshot = await self._load_all_options(snapshot)
        await self._show(self.book.unanswered(snapshot))
        return await self._describe(snapshot)

    async def answer(self, number: int, values: list[str]) -> ActionResult:
        """Ставит ответ модели на вопрос В{number}."""
        if self.tab.has_moved_on:
            return ActionResult(extracted_content=f"В{number} пропущен: страница уже сменилась, смотри новые вопросы.")
        found = find_by_number(self.shown, number, values)
        if found is None:
            logging.info("Вопроса В%d нет в блоке (там В1–В%d).", number, len(self.shown))
            return ActionResult(error=f"Вопроса В{number} нет в блоке «ВОПРОСЫ НА СТРАНИЦЕ» (там В1–В{len(self.shown)}): "
                                      "question — это номер В из блока, а не номер вопроса на сайте.")
        if found != number:
            logging.info("Номер В%d → В%d (модель указала номер вопроса с сайта).", number, found)
        return await self._answerer.answer(found, self.shown[found - 1], values)

    async def finish_refusal(self) -> str | None:
        """Почему тест ещё нельзя закончить; None — можно."""
        return await self._finish.refusal() if self.ready else None

    async def _load_all_options(self, snapshot: PageSnapshot) -> PageSnapshot:
        """Варианты ниже экрана могут подгружаться при прокрутке: долистываем и читаем страницу ещё раз."""
        questions = self._choose_shown(self.book.unanswered(snapshot))
        if not questions or not await self.tab.scroll_to_last_options(questions):
            return snapshot
        await asyncio.sleep(0.7)
        return await self._reader.read()

    def _choose_shown(self, unanswered: list[Question]) -> list[Question]:
        """Вопрос на знание показываем строго по одному: иначе модель отвечает на всю пачку по памяти, а поиском
        проверяется только первый. Пачкой — только то, что не ищется (опрос / тест-личность, расчёты)."""
        count = 0
        for question in unanswered[:self._settings.max_shown_questions]:
            if not self.planner.needs_no_search(question):
                break
            count += 1
        return unanswered[:max(count, 1)]

    async def _show(self, unanswered: list[Question]) -> None:
        """Выбирает вопросы для этого шага и собирает к ним всё, что поможет ответить."""
        already_shown = {question.key for question in self.shown}
        self.shown = self._choose_shown(unanswered)
        self._tell_new(already_shown)
        for number, question in enumerate(self.shown, 1):
            if question.picture.holds_question and not self._reader.is_picture_tried(question):
                self._reader.remember_picture_text(question, await self._pictures.read_text(number, question))
        self._passages.pick(self.shown, bool(self.subject.literary))
        self.images = await self._pictures.take_snapshots(self.shown)

    def _tell_new(self, already_shown: set[str]) -> None:
        """Сообщает о вопросах, которых на прошлом шаге не было."""
        for number, question in enumerate(self.shown, len(self.book.answers) + 1):
            if question.key not in already_shown:
                self._tell(QuestionShown(question.site_number or str(number), question.text))

    def _tell_unknown(self, number: str) -> None:
        """Нераспознанный вопрос остаётся на экране несколько шагов, а сообщить о нём нужно один раз."""
        if number != self._unknown_number:
            self._unknown_number = number
            self._tell(HelpNeeded(f"Вопрос {number} необычного вида: модель попробует ответить сама. Проверьте его."))

    async def _describe(self, snapshot: PageSnapshot) -> str:
        unanswered = self.book.unanswered(snapshot)
        has_answers = bool(self.book.answers)
        self.all_done = has_answers and not unanswered and not snapshot.active_next_buttons
        if await self._finish.is_over(snapshot):
            return self._describer.describe_result()
        unseen_number = self.book.unseen_number(snapshot)
        if unseen_number and has_answers and not unanswered:
            self.all_done = False
            self._tell_unknown(unseen_number)
            return self._describer.describe_unknown_question(unseen_number)
        for question in self.shown:
            if question.has_lists and not question.rows[0].choices:
                await self._dropdowns.look_inside(question)
        await self._adviser.advise(self.tab.browser, self.shown)
        return self._describer.describe(PageView(
            snapshot=snapshot, unanswered=unanswered, shown=self.shown, stuck_keys=self.book.stuck,
            has_answers=has_answers, is_literary=bool(self.subject.literary)))
