"""Размышления и ответы модели в логе."""
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from ..action_log import MODEL

_CHECK_EVERY = 300   # символов размышлений: как часто проверять, не пошла ли модель по кругу


def is_looping(text: str) -> bool:
    """Модель повторяет один и тот же кусок рассуждений по кругу."""
    text = " ".join(text[-6000:].split())
    return len(text) >= 900 and text.count(text[-90:]) >= 3


class ThinkingLog:
    """Стоит между программой и методом chat клиента Ollama: пишет размышления и сырой ответ в лог и обрывает их, если модель
    пошла по кругу («Let me check X again…» десятки раз), а не ждёт, пока она сожжёт весь лимит (~50 сек)."""

    def __init__(self, chat: Callable[..., Awaitable[Any]], shown_chars: int) -> None:
        self._chat = chat
        self._shown_chars = shown_chars

    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        response = await (self._chat_in_parts(*args, **kwargs) if kwargs.get("think") else self._chat(*args, **kwargs))
        thinking = " ".join((getattr(response.message, "thinking", None) or "").split())
        if thinking and self._shown_chars:
            is_short = len(thinking) <= self._shown_chars
            MODEL.info("💭 Размышления: %s", thinking if is_short else "…" + thinking[-self._shown_chars:])
        MODEL.info("💬 Ответ за %.1f с%s: %s", time.perf_counter() - started, self._counts(response),
                   " ".join((response.message.content or "").split()) or "пусто")
        return response

    @staticmethod
    def _counts(response: Any) -> str:
        """Сколько прочитала и написала. Ответ оборван на лимите — это видно по «length»."""
        read, written = getattr(response, "prompt_eval_count", None), getattr(response, "eval_count", None)
        cut = ", ОБОРВАН на лимите" if getattr(response, "done_reason", None) == "length" else ""
        return (f" (прочитала токенов: {read}, написала: {written}{cut})" if read or written else cut)

    async def _chat_in_parts(self, *args: Any, **kwargs: Any) -> Any:
        """Получает ответ по кусочкам, чтобы следить за размышлениями, и собирает его обратно в один."""
        kwargs["stream"] = True
        return await self._collect(await self._chat(*args, **kwargs))

    @staticmethod
    async def _collect(stream: AsyncIterator[Any]) -> Any:
        thinking, content, checked, last = "", "", 0, None
        async for last in stream:
            thinking += getattr(last.message, "thinking", None) or ""
            content += last.message.content or ""
            if content or len(thinking) - checked <= _CHECK_EVERY:
                continue
            checked = len(thinking)
            if is_looping(thinking):
                await stream.aclose()   # закрыть соединение, иначе Ollama продолжит писать в пустоту
                raise RuntimeError("размышления зациклились")
        if last is None:
            raise RuntimeError("пустой ответ модели")
        last.message.thinking, last.message.content = thinking, content
        return last
