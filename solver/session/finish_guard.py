"""Конец теста: можно ли его заканчивать."""
import logging
from dataclasses import replace

from ..page import PageSnapshot, ProgressCounter, QuestionWaiter, ResultReader, TestPage
from .answer_book import AnswerBook
from .navigator import Navigator
from .question_menu import QuestionMenu

_EMPTY_STEPS = 3   # столько шагов подряд нет ни вопросов, ни кнопок — тест закончен


class FinishGuard:
    """Не даёт модели закончить раньше времени и замечает, что тест уже закончен."""

    def __init__(self, tab: TestPage, waiter: QuestionWaiter, result: ResultReader, navigator: Navigator,
                 menu: QuestionMenu, book: AnswerBook) -> None:
        self._tab = tab
        self._waiter = waiter
        self._result = result
        self._navigator = navigator
        self._menu = menu
        self._book = book
        self._progress = ProgressCounter(tab)
        self._empty_steps = 0
        self._counter_refusals = 0   # сколько раз отказали из-за счётчика «7 из 10»
        self._unseen_refusals = 0    # сколько раз отказали из-за нераспознанного вопроса
        self._saw_result = False     # слова о результате были на странице уже на прошлом шаге
        self._is_submitted = False

    async def look_at_counter(self) -> None:
        """Запоминает счётчик на этом шаге: в конце теста его на странице может уже не быть."""
        await self._progress.update()

    async def without_result_fields(self, snapshot: PageSnapshot) -> PageSnapshot:
        """Тест уже сдан, а «вопросы» на экране — поля страницы результата («Ваш балл: 0 1 2», поиск по сайту): убираем их.
        Счёт «Правильных ответов: 3 из 5» бывает и по ходу теста, но тогда он виден уже на втором вопросе."""
        if self._book.unanswered(snapshot):
            is_result = await self._result.is_result_page()
            is_new = is_result and not self._saw_result and len(self._book.answers) >= 2 and not snapshot.counter
            self._saw_result = is_result
            self._is_submitted = is_result and (self._is_submitted or is_new)
        return replace(snapshot, questions=[]) if self._is_submitted else snapshot

    async def is_result(self) -> bool:
        """Тест уже сдан: номера на экране ведут по разбору, открывать их незачем."""
        return bool(self._book.answers) and await self._result.is_result_page()

    async def is_over(self, snapshot: PageSnapshot) -> bool:
        """На экране результат, или страница пуста уже несколько шагов подряд. Вызывать один раз за шаг."""
        everything_answered = bool(self._book.answers) and not self._book.unanswered(snapshot)
        if everything_answered:   # возможно, на экране итог: запоминаем его сразу
            await self._result.notice_score()
        self._count_empty_step(snapshot)
        return everything_answered and (self._empty_steps >= _EMPTY_STEPS or await self._result.is_result_page())

    def _count_empty_step(self, snapshot: PageSnapshot) -> None:
        is_empty = bool(self._book.answers) and not (
            snapshot.questions or snapshot.final_buttons or snapshot.active_next_buttons)
        self._empty_steps = self._empty_steps + 1 if is_empty else 0
        if self._empty_steps == _EMPTY_STEPS:
            logging.info("Вопросов и кнопок нет уже 3 шага подряд — считаю тест законченным.")

    async def refusal(self) -> str | None:
        """Причина НЕ завершать тест или None. Ждёт и листает: вопросы могут появиться ниже."""
        await self._tab.close_popups()
        snapshot = await self.without_result_fields(await self._waiter.wait_before_finish())
        if snapshot.menu and not await self.is_result():   # вопросы на других вкладках сами не появятся
            snapshot = await self._menu.open_unanswered(snapshot)
        left = len(self._book.unanswered(snapshot))
        if not left and self._book.unseen_number(snapshot) and self._unseen_refusals < 3:
            self._unseen_refusals += 1
            return (f"на экране вопрос {self._book.unseen_number(snapshot)}, на него ещё не отвечали, а скрипт его не "
                    "распознал. Сделай screenshot и ответь через click / input / drag_and_drop, потом нажми «Ответить»")
        # на странице результата кнопки ведут к другим тестам
        if not left and not await self.is_result() and await self._navigator.press_continue(snapshot):
            snapshot = await self._waiter.wait(timeout=8, force=True)
            left = len(self._book.unanswered(snapshot))
        if left:
            return f"на странице есть неотвеченные вопросы ({left}) — ответь на них"
        return await self._counter_refusal(snapshot)

    async def _counter_refusal(self, snapshot: PageSnapshot) -> str | None:
        """Вопросов не осталось, но счётчик на странице говорит, что тест не кончился."""
        await self._result.wait_counting()
        is_result = await self._result.is_result_page()
        if is_result:
            await self._result.notice_score()
        if snapshot.final_buttons or self._empty_steps >= _EMPTY_STEPS or is_result:
            return None   # видна финальная кнопка или уже страница результата — счётчик («7 из 10» в разборе) не важен
        progress = await self._progress.update()
        if not progress or progress[0] >= progress[1] or self._counter_refusals >= 2:
            return None
        self._counter_refusals += 1
        return (f"по счётчику на странице это вопрос {progress[0]} из {progress[1]}. Если есть кнопка перехода "
                "дальше (Далее / Продолжить / Следующий) — нажми её через click, иначе wait")
