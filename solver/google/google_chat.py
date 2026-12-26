"""Чат с режимом ИИ: один на весь тест, в окне инкогнито."""
import asyncio
import logging
import time

from playwright.async_api import Browser

from ..run.settings import Settings
from ..sources.ai_mode_page import AiModePage, AiPageState
from ..sources.incognito import IncognitoPage
from .human_help import HumanHelp

_CHECK_EVERY = 0.15   # сек
_OPEN_WAIT = 20       # сек: открывается за 1–2, дольше — уже не откроется, быстрее начать заново
_ATTEMPTS = 2         # завис или не открылся — ещё раз в новом чате, и только потом зовём человека


class GoogleChat:
    """Капчу не проходит и не обходит: ждёт, пока её пройдёт человек. После капчи или сбоя начинает чат заново."""

    def __init__(self, settings: Settings, human: HumanHelp) -> None:
        self._wait = settings.google_wait
        self._human = human
        self._window = IncognitoPage()
        self._opening: list[str] = []          # с чего начинается чат: просьба и конспект по частям
        self._page: AiModePage | None = None   # пусто — чат ещё не начат

    def use_opening(self, messages: list[str]) -> None:
        self._opening = messages

    async def ask(self, browser: Browser, prompt: str, jpeg: bytes | None = None) -> AiPageState:
        """Ответ или причина, по которой его нет. Сбой бывает случайным, поэтому попыток две."""
        for attempt in range(1, _ATTEMPTS + 1):
            state = await self._try(browser, prompt, jpeg)
            if not state.trouble or state.needs_human:
                break
            if attempt < _ATTEMPTS:
                logging.info("🌐 Пробую ещё раз в новом чате.")
        return state

    async def _try(self, browser: Browser, prompt: str, jpeg: bytes | None) -> AiPageState:
        try:
            state = await self._ask(browser, prompt, jpeg)
        except Exception as error:
            reason = str(error).splitlines()[0][:100] if str(error) else repr(error)
            state = AiPageState(trouble=f"не открылся ({reason})")
        if state.trouble:
            logging.info("🌐 Ответа нет: %s.", state.trouble)
            self._page = None   # что теперь в этом чате, неизвестно
        return state

    async def close(self) -> None:
        self._page = None   # само окно закроется, когда программа отключится от Chrome

    async def _ask(self, browser: Browser, prompt: str, jpeg: bytes | None) -> AiPageState:
        while True:
            window = await self._window.get(browser)
            if self._page is None or not self._page.is_in(window):
                self._page = AiModePage(window)
                state = await self._start(self._page)
            else:
                state = AiPageState()
            if not state.trouble:
                state = await self._send(self._page, prompt, jpeg)
            if not state.is_captcha:
                return state
            await self._human.pass_captcha(self._page)
            self._page = None

    async def _start(self, page: AiModePage) -> AiPageState:
        """Первое сообщение короткое: Google кладёт его в адрес страницы, и длинное туда не помещается."""
        started = time.perf_counter()
        logging.info("🌐 Новый чат в инкогнито, сообщений до вопросов: %d.", len(self._opening))
        await page.open(self._opening[0], _OPEN_WAIT)
        state = await self._wait_answer(page)
        for number, message in enumerate(self._opening[1:], 1):
            if state.trouble:
                break
            logging.info("🌐 Отправляю конспект: часть %d из %d.", number, len(self._opening) - 1)
            await page.say(message, self._wait)
            state = await self._wait_answer(page)
        logging.info("🌐 Чат %s, %.1f с.", "готов" if not state.trouble else "не начался", time.perf_counter() - started)
        return state

    async def _send(self, page: AiModePage, prompt: str, jpeg: bytes | None) -> AiPageState:
        logging.info("🌐 Запрос в Google%s:\n%s", f" со снимком ({len(jpeg) // 1024} КБ)" if jpeg else "", prompt)
        started = time.perf_counter()
        await page.say(prompt, self._wait, jpeg)
        state = await self._wait_answer(page)
        if state.answer:
            logging.info("🌐 Google, %.1f с: %s", time.perf_counter() - started, state.answer)
        return state

    async def _wait_answer(self, page: AiModePage) -> AiPageState:
        deadline = time.perf_counter() + self._wait
        while time.perf_counter() < deadline:
            state = await page.state()
            if state.trouble:
                return state
            if state.is_done:
                return state if state.answer else AiPageState(trouble="пустой ответ")
            await asyncio.sleep(_CHECK_EVERY)
        return AiPageState(trouble="не дописал ответ вовремя")
