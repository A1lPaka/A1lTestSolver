"""Решатель «Google ИИ-поиск»: прочитал вопрос → спросил Google → поставил ответ → дальше."""
import logging

from ..answers import WRITER_CLASSES, AnswerError, Mouse
from ..events import AnswerGiven, HelpNeeded, Listener, QuestionShown, searching
from ..page import PageSnapshot, QuestionWaiter, ResultPlace, ResultReader, TestPage
from ..privacy import PrivacyFilter
from ..questions import Question, QuestionRules
from ..run.preparation import TestPreparation
from ..run.settings import Settings
from ..run.test_solver import TestSolver
from ..session import AnswerRecord
from ..session.answer_book import AnswerBook
from ..session.finish_guard import FinishGuard
from ..session.missed_question import MissedQuestion
from ..session.page_look import PageLook
from ..sources import ChromeTab
from ..text import short
from .forward_navigator import ForwardNavigator
from .google_adviser import Advice, GoogleAdviser
from .google_chat import GoogleChat
from .google_prompt import GooglePrompt
from .human_help import HumanHelp
from .question_camera import QuestionCamera
from .steady_reader import SteadyReader

_BY_HUMAN = "ответил человек"


class GoogleSolver(TestSolver):
    """Бригадир этого решателя. Модель и browser-use не нужны. Наугад не отвечает: не вышло — зовёт человека."""

    def __init__(self, settings: Settings, tell: Listener) -> None:
        self._settings = settings
        self._tell = tell
        self._tab = TestPage()
        self._book = AnswerBook()
        self._reader = SteadyReader(self._tab)
        self._waiter = QuestionWaiter(self._tab, self._reader, self._book.is_answered, settings)
        mouse = Mouse(self._tab)
        self._writers = {question_type: writer for writer_class in WRITER_CLASSES
                         for writer in [writer_class(self._tab, self._reader, mouse)] for question_type in writer.types}
        self._navigator = ForwardNavigator(self._tab, self._reader, self._waiter, mouse, self._book, settings)
        self._result = ResultReader(self._tab, self._reader.question_lines)
        self._finish = FinishGuard(self._tab, self._waiter, self._result, self._navigator, self._book)
        self._look = PageLook(self._tab, self._reader, self._waiter, self._navigator, self._finish, self._book)
        self._human = HumanHelp(self._tab, self._reader, settings, tell)
        self._missed = MissedQuestion(self._tab)
        self._chat = GoogleChat(settings, self._human, tell)
        self._saw_result = False         # слова о результате были на странице уже при прошлом вопросе
        self._warned: set[str] = set()   # о каких незамеченных вопросах уже предупредили
        self._adviser: GoogleAdviser | None = None   # появится, когда будут готовы тема и конспекты

    async def connect(self, ws_url: str, test_tab: ChromeTab, preparation: TestPreparation) -> None:
        rules = QuestionRules()
        privacy = PrivacyFilter([self._settings.registration_name, self._settings.registration_school])
        prompt = GooglePrompt(self._settings, preparation.subject, preparation.library, rules, privacy)
        self._chat.use_opening(prompt.opening())
        self._adviser = GoogleAdviser(self._chat, prompt, QuestionCamera(privacy), rules)
        await self._tab.attach(ws_url, test_tab.id)

    async def run(self) -> None:
        """Ответы здесь только из интернета, поэтому поиск идёт всё решение. Когда Google думает, сообщает GoogleChat."""
        with searching(self._tell):
            await self._solve_all()

    async def _solve_all(self) -> None:
        for _ in range(self._settings.max_steps):
            if self._tab.is_closed:
                raise RuntimeError("закрыта вкладка с тестом или сам Chrome")
            if await self._help_with_missed(await self._waiter.wait()):
                continue
            snapshot = await self._look.look()
            snapshot = await self._look.load_all_options(snapshot, self._book.unanswered(snapshot)[:1])
            unanswered = self._book.unanswered(snapshot)
            if unanswered and await self._is_submitted(snapshot):
                logging.info("🏁 Открылась страница результата, больше ничего не трогаю.")
                return
            if unanswered:
                await self._solve(unanswered[0], snapshot)
            elif await self._is_over(snapshot):
                return
        raise RuntimeError(f"тест не закончился за {self._settings.max_steps} шагов")

    @property
    def answers(self) -> list[AnswerRecord]:
        return self._book.log

    async def read_score(self) -> str:
        return await self._result.final_score()

    @property
    def result_place(self) -> ResultPlace:
        return self._result.place

    async def release(self) -> None:
        for close in (self._chat.close, self._tab.close):
            try:
                await close()
            except Exception as error:
                logging.warning("Не удалось корректно отключиться от браузера: %s", error)

    # --- один вопрос ---
    async def _solve(self, question: Question, snapshot: PageSnapshot) -> None:
        self._tell(QuestionShown(question.site_number or str(len(self._book.answers) + 1), question.text))
        logging.info("❓ %s[%s] %s", f"№{question.site_number} " if question.site_number else "", question.type.value, short(question.text, 200))
        await self._reader.watch(question)
        await self._look_inside_lists(question)
        advice = await self._adviser.advise(self._tab.browser, question)
        while True:
            trouble = advice.trouble or await self._place(question, advice.values)
            if not trouble:
                return
            values = await self._human.answer(question, trouble, advice.late)
            if not values:
                self._remember(question, [_BY_HUMAN])
                return
            advice = Advice(values)

    async def _place(self, question: Question, values: list[str]) -> str:
        """Ставит ответ и идёт дальше. Возвращает, что не вышло; пусто — всё в порядке."""
        snapshot = await self._reader.read()   # пока ждали Google, страница могла перерисоваться
        fresh = snapshot.find(question.key)
        if fresh is None:
            logging.info("Вопроса уже нет на странице, смотрю заново.")
            return ""
        logging.info("Ставлю ответ: %s", " | ".join(values))
        error = await self._write(fresh, values)
        if error:
            logging.info("Ответ «%s» не поставлен: %s", " | ".join(values), error)
            return f"Ответ «{short(' | '.join(values))}» не встал на страницу."
        await self._go_on(fresh, snapshot, values)
        return ""

    async def _is_submitted(self, snapshot: PageSnapshot) -> bool:
        """Тест уже сдан, а «вопросы» на экране — это поля страницы результата («Ваш балл: 0 1 2», поиск по сайту).
        Счёт «Правильных ответов: 3 из 5» бывает и по ходу теста, но тогда он виден уже на втором вопросе."""
        is_result = await self._result.is_result_page()
        is_new = is_result and not self._saw_result
        self._saw_result = is_result
        return is_new and len(self._book.answers) >= 2 and not snapshot.counter

    async def _look_inside_lists(self, question: Question) -> None:
        """Пункты самодельного списка видны, только если его открыть."""
        if question.has_lists and not question.rows[0].select_id:
            await self._writers[question.type].look_inside(question)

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

    async def _go_on(self, question: Question, before: PageSnapshot, values: list[str]) -> None:
        record = self._remember(question, values)
        if await self._help_with_missed(await self._reader.read()):
            return
        record.after = await self._navigator.go_on(question, before)

    def _remember(self, question: Question, values: list[str]) -> AnswerRecord:
        self._tab.test_frame = question.frame
        self._waiter.answer_given()
        logging.info("✍️  [%s] «%s» → %s", question.type.value, short(question.text), " | ".join(values))
        self._tell(AnswerGiven(question.text, values))
        return self._book.add_answer(question, values, was_searched=values != [_BY_HUMAN])

    # --- вопросов на странице не видно ---
    async def _is_over(self, snapshot: PageSnapshot) -> bool:
        """Тест закончен. Если непонятно, что делать дальше, зовёт человека и ждёт следующий вопрос."""
        logging.info("🏁 Вопросов без ответа не видно — проверяю, закончен ли тест.")
        if await self._finish.is_over(snapshot):
            logging.info("🏁 Тест закончен: открыт результат или страница давно пуста.")
            return True
        await self._warn_about_missed(snapshot)
        if not self._book.answers:
            if self._book.unanswered(await self._waiter.wait(force=True)):
                return False
            await self._wait_question("Вопросов на странице не видно. Откройте первый вопрос теста.", snapshot)
            return False
        number = self._book.unseen_number(snapshot)
        if number:
            await self._wait_question(f"Вопрос {number} не распознан. Ответьте на него сами и перейдите дальше.", snapshot)
            return False
        refusal = await self._finish.refusal()
        logging.info("🏁 %s", f"Заканчивать рано: {refusal}." if refusal else "Заканчивать можно.")
        now = await self._reader.read()
        if self._book.unanswered(now):
            return False
        if refusal or (now.active_next_buttons and not now.final_buttons):
            await self._wait_question("Не получается перейти к следующему вопросу. Перейдите сами.", now)
            return False
        return True

    async def _find_missed(self, snapshot: PageSnapshot) -> str:
        log = self._book.log
        return await self._missed.find(snapshot, [record.question for record in log],
                                       [value for record in log for value in record.values])

    async def _help_with_missed(self, snapshot: PageSnapshot) -> bool:
        """Всё известное отвечено, и сейчас программа нажала бы «Далее», а на странице есть незамеченный вопрос:
        ждёт, пока человек ответит на него и перейдёт дальше. True — ждали."""
        if not self._book.answers or self._book.unanswered(snapshot) or not snapshot.next_buttons:
            return False
        missed = await self._find_missed(snapshot)
        if not missed or await self._result.is_result_page():
            return False

        async def is_ready(now: PageSnapshot) -> bool:
            return bool(self._book.unanswered(now)) or await self._find_missed(now) != missed
        await self._human.show_question(f"Вопрос {missed} не распознан. Ответьте на него сами и перейдите дальше.", is_ready)
        self._waiter.answer_given()
        return True

    async def _warn_about_missed(self, snapshot: PageSnapshot) -> None:
        """На последней странице ждать нечего: «Сдать тест» всё равно нажимает человек."""
        missed = await self._find_missed(snapshot) if self._book.answers and snapshot.final_buttons else ""
        if missed and missed not in self._warned:
            self._warned.add(missed)
            self._tell(HelpNeeded(f"Вопрос {missed} не распознан. Ответьте на него сами перед сдачей теста."))

    async def _wait_question(self, reason: str, before: PageSnapshot) -> None:
        async def is_ready(snapshot: PageSnapshot) -> bool:
            if self._book.unanswered(snapshot) or snapshot.counter and snapshot.counter != before.counter:
                return True
            has_answers = bool(self._book.answers)
            return has_answers and (bool(snapshot.final_buttons) and not before.final_buttons
                                    or await self._result.is_result_page())
        await self._human.show_question(reason, is_ready)
        self._waiter.answer_given()   # следующий вопрос может ещё дорисовываться
