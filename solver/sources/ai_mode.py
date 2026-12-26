"""Режим ИИ в поиске Google как источник ответа."""
import asyncio
import logging
import time

from playwright.async_api import Browser

from ..run.settings import Settings
from .ai_mode_page import AiModePage, AiPageState
from .incognito import IncognitoPage

_MAX_FAILS = 2        # столько неудач подряд — и до конца теста не спрашиваем
_CHECK_EVERY = 0.15   # сек


class AiMode:
    """Задаёт вопрос и ждёт, пока ответ допишется. Капчу и вход не проходит: это просто неудача."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._incognito = IncognitoPage()
        self._fails = 0   # сколько раз подряд не ответил

    @property
    def is_available(self) -> bool:
        return self._settings.ai_mode and self._fails < _MAX_FAILS

    async def ask(self, browser: Browser, prompt: str) -> str:
        """Ответ или '', если его нет."""
        logging.info("🤖 Режим ИИ, запрос: %s", prompt)
        started = time.perf_counter()
        try:
            state = await asyncio.wait_for(self._wait_answer(browser, prompt), self._settings.ai_mode_wait)
        except TimeoutError:
            state = AiPageState(trouble="не дописал ответ вовремя")
        except Exception as error:
            state = AiPageState(trouble=f"страница не открылась: {str(error).splitlines()[0][:100] if str(error) else error!r}")
        self._report(state, time.perf_counter() - started)
        return state.answer

    async def _wait_answer(self, browser: Browser, prompt: str) -> AiPageState:
        """Дописанный ответ или причина, по которой его не будет."""
        page = AiModePage(await self._incognito.get(browser))
        await page.open(prompt, self._settings.ai_mode_wait)
        while True:
            state = await page.state()
            if state.trouble:
                return state
            if state.is_done:
                return state if state.answer else AiPageState(trouble="пустой ответ")
            await asyncio.sleep(_CHECK_EVERY)

    def _report(self, state: AiPageState, seconds: float) -> None:
        if state.answer:
            self._fails = 0
            logging.info("🤖 Режим ИИ ответил за %.1f с: %s", seconds, state.answer)
            return
        self._fails += 1
        logging.info("🤖 Режим ИИ не ответил за %.1f с (%s) — дальше обычный поиск.", seconds, state.trouble)
        if self._fails >= _MAX_FAILS:
            logging.info("🤖 Две неудачи подряд — до конца теста режим ИИ не спрашиваю.")
