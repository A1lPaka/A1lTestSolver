"""Один вопрос режиму ИИ: открыть, дождаться ответа, позвать человека на капчу."""
import asyncio
import logging
import time

from playwright.async_api import Browser

from ..run.settings import Settings
from ..sources.ai_mode_page import AiModePage, AiPageState
from .google_tab import GoogleTab
from .human_help import HumanHelp

_CHECK_EVERY = 0.15   # сек


class GoogleChat:
    """Капчу не проходит и не обходит: ждёт, пока её пройдёт человек."""

    def __init__(self, settings: Settings, human: HumanHelp) -> None:
        self._wait = settings.google_wait
        self._human = human
        self._tab = GoogleTab()

    async def ask(self, browser: Browser, prompt: str, jpeg: bytes | None = None) -> AiPageState:
        """Ответ или причина, по которой его нет."""
        logging.info("🌐 Запрос в Google%s:\n%s", f" со снимком ({len(jpeg) // 1024} КБ)" if jpeg else "", prompt)
        started = time.perf_counter()
        try:
            state = await self._ask(AiModePage(await self._tab.get(browser)), prompt, jpeg)
        except Exception as error:
            reason = str(error).splitlines()[0][:100] if str(error) else repr(error)
            state = AiPageState(trouble=f"не открылся ({reason})")
        logging.info("🌐 Google, %.1f с: %s", time.perf_counter() - started, state.answer or f"ответа нет, {state.trouble}")
        return state

    async def close(self) -> None:
        await self._tab.close()

    async def _ask(self, page: AiModePage, prompt: str, jpeg: bytes | None) -> AiPageState:
        await page.open(prompt, self._wait, jpeg)
        state = await self._wait_answer(page)
        while state.is_captcha:
            await self._human.pass_captcha(page)
            if not page.is_asked(jpeg is not None):   # после капчи Google обычно сам возвращается к вопросу
                await page.open(prompt, self._wait, jpeg)
            state = await self._wait_answer(page)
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
