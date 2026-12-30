"""Ожидание следующего вопроса."""
import asyncio
import logging
import time
from collections.abc import Callable

from ..questions import Question
from ..run.settings import Settings
from .reader import QuestionReader
from .snapshot import PageSnapshot
from .test_page import TestPage

_LONG_AGO = -1e9
_FRESH_ANSWER = 60       # секунд после ответа, пока новый вопрос ещё может дорисовываться
_SCROLL_EVERY = 2.5
_SCROLL_EVERY_SHORT = 1.2    # ждём недолго — и листаем чаще, чтобы успеть те же две прокрутки
_MAX_SCROLLS = 2
_WAIT_WITHOUT_FINAL = 8.0
_WAIT_WITH_FINAL = 4.0     # «Сдать тест» уже видна: ниже вопросы бывают редко, а две прокрутки успеваем
_WAIT_WITH_MENU = 3.0      # остальные вопросы открывает меню номеров, сами они не появятся


class QuestionWaiter:
    """Сразу после ответа следующий вопрос может ещё дорисовываться (WebAsk) или появляться только
    при прокрутке. Ждёт его, чтобы модель не увидела пустую страницу и не завершила тест раньше времени."""

    def __init__(self, tab: TestPage, reader: QuestionReader, is_answered: Callable[[Question], bool],
                 settings: Settings) -> None:
        self._tab = tab
        self._reader = reader
        self._is_answered = is_answered
        self._timeout = settings.next_question_wait
        self._last_answer_at = _LONG_AGO
        self._waited_in_vain: tuple | None = None   # вид страницы, на котором уже ждали впустую

    @property
    def seconds_since_answer(self) -> float:
        return time.perf_counter() - self._last_answer_at

    def answer_given(self) -> None:
        self._last_answer_at = time.perf_counter()

    def button_pressed(self) -> None:
        """Нажата кнопка перехода: страница может измениться, снова есть чего ждать."""
        self._waited_in_vain = None

    async def wait(self, timeout: float | None = None, force: bool = False) -> PageSnapshot:
        """Читает страницу и, если неотвеченных вопросов нет, ждёт их. force — ждать в любом случае."""
        snapshot = await self._reader.read()
        if not force and (self.seconds_since_answer > _FRESH_ANSWER or self._look(snapshot) == self._waited_in_vain):
            return snapshot
        start, scrolled = time.perf_counter(), 0
        limit = self._usual_limit(snapshot) if timeout is None else timeout
        scroll_every = _SCROLL_EVERY if limit > _WAIT_WITH_FINAL else _SCROLL_EVERY_SHORT
        while time.perf_counter() < start + limit and not self._has_unanswered(snapshot):
            await asyncio.sleep(0.4)
            if scrolled < _MAX_SCROLLS and time.perf_counter() - start > scroll_every * (scrolled + 1):
                scrolled += 1
                await self._tab.scroll_test()
            snapshot = await self._reader.read()
        seconds = time.perf_counter() - start
        if seconds > 1:
            logging.info("⏳ Ждал новый вопрос %.1f с, прокруток %d: %s.", seconds, scrolled,
                         "появился" if self._has_unanswered(snapshot) else "не появился")
        if not self._has_unanswered(snapshot):
            self._waited_in_vain = self._look(snapshot)
        return snapshot

    def _usual_limit(self, snapshot: PageSnapshot) -> float:
        """Сколько ждать, если на экране всё отвечено: зависит от того, откуда может взяться следующий вопрос."""
        if snapshot.menu:
            return min(self._timeout, _WAIT_WITH_MENU)
        return min(self._timeout, _WAIT_WITH_FINAL) if snapshot.final_buttons else self._timeout

    async def wait_before_finish(self, timeout: float | None = None) -> PageSnapshot:
        """Перед концом теста ждёт обязательно: вопросы могут появиться ниже. Не ждёт второй раз, если на этой же
        странице уже дождались только кнопки «Сдать тест»."""
        snapshot = await self._reader.read()
        if snapshot.final_buttons and self._look(snapshot) == self._waited_in_vain:
            return snapshot
        limit = _WAIT_WITH_FINAL if snapshot.final_buttons else _WAIT_WITHOUT_FINAL
        return await self.wait(limit if timeout is None else timeout, force=True)

    def _has_unanswered(self, snapshot: PageSnapshot) -> bool:
        return any(not self._is_answered(question) for question in snapshot.questions)

    def _look(self, snapshot: PageSnapshot) -> tuple:
        """По чему видно, что страница та же, что и в прошлый раз."""
        return snapshot.keys, tuple(button.text for button in snapshot.next_buttons), self._last_answer_at
