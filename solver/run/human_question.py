"""Вопрос человеку с кнопками: работа стоит, пока он не выберет."""
import asyncio

from ..events import HumanChoice, HumanDone, HumanNeeded, HumanPlace, Listener
from ..sources import Chrome

_CHECK_EVERY = 1.0   # сек: не закрыли ли тем временем Chrome


class HumanQuestion:
    """Ждёт сколько угодно. Прервать может «Стоп» или закрытый Chrome."""

    def __init__(self, chrome: Chrome, tell: Listener) -> None:
        self._chrome = chrome
        self._tell = tell
        self._answer: asyncio.Future[HumanChoice] | None = None   # пусто — сейчас ничего не спрашиваем

    async def ask(self, text: str, place: HumanPlace, tab_id: str, choices: tuple[HumanChoice, ...]) -> HumanChoice:
        self._answer = asyncio.get_running_loop().create_future()
        self._tell(HumanNeeded(text, place, tab_id, choices))
        try:
            while not self._answer.done():
                await asyncio.wait({self._answer}, timeout=_CHECK_EVERY)
                if not self._answer.done() and not await asyncio.to_thread(self._chrome.is_open):
                    raise RuntimeError("Chrome закрыт")
            choice = self._answer.result()
        finally:
            self._answer = None
        self._tell(HumanDone())
        return choice

    def answer(self, choice: HumanChoice) -> None:
        """Человек нажал кнопку. Нажал второй раз или уже поздно — ничего не случится."""
        if self._answer is not None and not self._answer.done():
            self._answer.set_result(choice)
