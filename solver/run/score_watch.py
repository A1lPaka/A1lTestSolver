"""Тест решён, а балл появится, только когда человек сам его сдаст. Здесь программа этого тихо ждёт."""
import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from ..page import ResultPlace, ResultReader, TestPage
from ..sources import Chrome, ChromeTab

_LIMIT = 30 * 60    # сек: дольше не ждём
_LOOK_EVERY = 2.0   # сек; один взгляд — это несколько миллисекунд чтения текста
_SETTLE = 1.5       # сек: страница с результатом дорисовывается, балл читаем ещё раз


class ScoreWatch:
    """Поглядывает на вкладку с тестом. Ничего не нажимает, не листает и не выводит вперёд, на окна сайта не отвечает:
    вкладка в это время принадлежит человеку."""

    def __init__(self, chrome: Chrome, tab: ChromeTab, place: ResultPlace, save: Callable[[str], None]) -> None:
        """save — куда записать найденный балл."""
        self._chrome = chrome
        self._target = tab
        self._place = place
        self._save = save
        self._tab = TestPage()
        self._reader = ResultReader(self._tab, place.question_lines)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._work: asyncio.Task | None = None
        self._is_stopped = False

    async def run(self) -> str:
        """Балл или '': не дождались, вкладку закрыли или попросили перестать."""
        self._work = asyncio.create_task(self._wait_score())
        self._loop = asyncio.get_running_loop()    # после работы: с этого места её уже можно отменить из другого потока
        if self._is_stopped:   # попросили раньше, чем начали
            self._work.cancel()
        await asyncio.wait({self._work})
        if self._work.cancelled():
            return ""
        if self._work.exception() is not None:
            logging.error("Не вышло дождаться балла", exc_info=self._work.exception())
            return ""
        return self._work.result()

    def stop(self) -> None:
        """Больше не ждать. Можно вызывать из другого потока."""
        self._is_stopped = True
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._work.cancel)

    async def _wait_score(self) -> str:
        end = time.perf_counter() + _LIMIT
        try:
            await self._tab.attach(self._chrome.ws_url, self._target.id, leaves_dialogs=True)
            while self._tab.is_ready and time.perf_counter() < end:
                score = await self._look()
                if score:
                    await asyncio.sleep(_SETTLE)
                    score = await self._look() or score
                    await asyncio.to_thread(self._save, score)
                    return score
                await asyncio.sleep(_LOOK_EVERY)
            return ""
        finally:
            await self._tab.close()

    async def _look(self) -> str:
        if not self._tab.is_ready:
            return ""
        self._tab.test_frame = next(filter(self._is_test_frame, self._tab.frames()), None) if self._place.frame_url else None
        return await self._reader.score_now()

    def _is_test_frame(self, frame: Any) -> bool:
        """После сдачи адрес внутри фрейма может смениться, сайт остаётся тот же."""
        before, now = urlparse(self._place.frame_url), urlparse(frame.url)
        if frame is self._tab.page.main_frame or before.netloc != now.netloc:
            return False
        return bool(before.netloc) or before.path == now.path
