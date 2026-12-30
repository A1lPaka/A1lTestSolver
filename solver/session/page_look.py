"""Взгляд на страницу перед следующим шагом."""
import asyncio

from ..page import PageSnapshot, QuestionReader, QuestionWaiter, TestPage
from ..questions import Question
from .answer_book import AnswerBook
from .finish_guard import FinishGuard
from .navigator import Navigator
from .question_menu import QuestionMenu

_LOAD_PAUSE = 0.7   # сек: варианты подгружаются после прокрутки


class PageLook:
    """Готовит страницу и читает её: закрывает всплывшее, ждёт вопрос, уходит со страниц, где всё отвечено."""

    def __init__(self, tab: TestPage, reader: QuestionReader, waiter: QuestionWaiter, navigator: Navigator,
                 finish: FinishGuard, menu: QuestionMenu, book: AnswerBook) -> None:
        self._tab = tab
        self._reader = reader
        self._waiter = waiter
        self._navigator = navigator
        self._finish = finish
        self._menu = menu
        self._book = book

    async def look(self) -> PageSnapshot:
        self._tab.has_moved_on = False
        await self._tab.close_popups()
        await self._tab.open_details()
        snapshot = await self._waiter.wait()
        if snapshot.questions and await self._tab.wait_images():
            snapshot = await self._reader.read()   # картинка догрузилась — теперь она видна как часть вопроса
        snapshot = await self._navigator.skip_intro(snapshot)
        snapshot = await self._navigator.leave_answered_page(snapshot)
        if snapshot.menu and not await self._finish.is_result():
            snapshot = await self._menu.open_unanswered(snapshot)
        self._book.return_skipped(snapshot)
        await self._finish.look_at_counter()
        return await self._navigator.continue_test(snapshot)

    async def load_all_options(self, snapshot: PageSnapshot, questions: list[Question]) -> PageSnapshot:
        """Варианты ниже экрана могут подгружаться при прокрутке: долистываем и читаем страницу ещё раз."""
        if not questions or not await self._tab.scroll_to_last_options(questions):
            return snapshot
        await asyncio.sleep(_LOAD_PAUSE)
        return await self._reader.read()
