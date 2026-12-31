"""Режим ИИ в поиске Google как источник ответа."""
import asyncio
import time

from playwright.async_api import Browser

from ..action_log import GOOGLE
from ..run.settings import Settings
from .ai_mode_page import AiModePage, AiPageState
from .incognito import IncognitoPage

_MAX_FAILS = 2        # столько неудач подряд — и до конца теста не спрашиваем
_CHECK_EVERY = 0.15   # сек
_HELLO = "Дальше я пришлю вопрос с картинкой. Сейчас ответь одним словом: «Готово»."   # снимок вставляется только в начатый чат


class AiMode:
    """Задаёт вопрос и ждёт, пока ответ допишется. Капчу и вход не проходит: это просто неудача."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._incognito = IncognitoPage()
        self._fails = 0   # сколько раз подряд не ответил

    @property
    def is_available(self) -> bool:
        return self._settings.ai_mode and self._fails < _MAX_FAILS

    async def ask(self, browser: Browser, prompt: str, jpeg: bytes | None = None) -> str:
        """Ответ или '', если его нет. jpeg — снимок вопроса: над ним Google думает дольше, поэтому и ждём дольше."""
        GOOGLE.info("🤖 Режим ИИ, запрос%s: %s", f" со снимком ({len(jpeg) // 1024} КБ)" if jpeg else "", prompt)
        limit = self._settings.google_wait if jpeg else self._settings.ai_mode_wait
        started = time.perf_counter()
        try:
            state = await asyncio.wait_for(self._wait_answer(browser, prompt, jpeg), limit)
        except TimeoutError:
            state = AiPageState(trouble="не дописал ответ вовремя")
        except Exception as error:
            state = AiPageState(trouble=f"страница не открылась: {str(error).splitlines()[0][:100] if str(error) else error!r}")
        self._report(state, time.perf_counter() - started)
        return state.answer

    async def _wait_answer(self, browser: Browser, prompt: str, jpeg: bytes | None) -> AiPageState:
        """Дописанный ответ или причина, по которой его не будет."""
        page = AiModePage(await self._incognito.get(browser))
        await page.open(_HELLO if jpeg else prompt, self._settings.ai_mode_wait)
        state = await self._watch(page)
        if jpeg and not state.trouble:
            await page.say(prompt, self._settings.ai_mode_wait, jpeg)
            state = await self._watch(page)
        return state

    @staticmethod
    async def _watch(page: AiModePage) -> AiPageState:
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
            GOOGLE.info("🤖 Режим ИИ ответил за %.1f с: %s", seconds, state.answer)
            return
        self._fails += 1
        GOOGLE.info("🤖 Режим ИИ не ответил за %.1f с (%s).", seconds, state.trouble)
        if self._fails >= _MAX_FAILS:
            GOOGLE.info("🤖 Две неудачи подряд — до конца теста режим ИИ не спрашиваю.")
