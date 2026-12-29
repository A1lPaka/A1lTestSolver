"""Разговор с моделью через Ollama."""
import logging
import re
from typing import Any

import ollama
# Нужен browser-use 0.x (проверено на 0.13.14). В 1.0 убран ChatOllama: pip install "browser-use<1"
from browser_use import ChatOllama
from browser_use.llm.messages import ContentPartImageParam, ContentPartTextParam, ImageURL, UserMessage

from ..run.settings import Settings
from ..session import TestSession
from .reply_fixer import ReplyFixer
from .thinking import ThinkingPolicy
from .thinking_log import ThinkingLog

_KEEP_LOADED = "2m"   # если окно закрыли крестиком, Ollama сама освободит память через 2 минуты
_NO_THINKING_RE = re.compile(r"does not support think|thinking is not supported", re.I)
_BE_SHORT = ("Твой прошлый ответ оборвался: memory был слишком длинным и ты повторял одно и то же. "
             "Ответь заново: memory — не длиннее 2 строк, без перебора по кругу; сразу нужное действие.")


def _is_cut_off(error: Exception) -> bool:
    """Ответ модели оборвался на лимите: JSON не закончен."""
    text = str(error)
    return "EOF while parsing" in text or ("json_invalid" in text and "Invalid JSON" in text)


def _in_short(error: Exception) -> str:
    return (str(error) or repr(error)).splitlines()[0][:80]


class QuizModel(ChatOllama):
    """К каждому шагу добавляет вопросы со страницы, включает размышления, когда они нужны, и повторяет шаг,
    если ответ не получился. Готовый ответ проверяет ReplyFixer."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        super().__init__(model=settings.model, ollama_options={
            "num_ctx": settings.context_tokens,
            "num_predict": settings.reply_tokens,
            "temperature": 0.0,
            "keep_alive": _KEEP_LOADED,
            # browser-use передаёт think в chat(), а не в options; при "auto" меняется на каждом шаге
            "think": settings.think_mode if settings.think_mode != "auto" else False,
        })
        self._settings = settings
        self._session = session
        self._policy = ThinkingPolicy(settings, session)
        self._fixer = ReplyFixer(settings, session)

    def get_client(self) -> ollama.AsyncClient:
        """Тот же клиент Ollama, но размышления и ответы модели выводятся в лог."""
        client = super().get_client()
        client.chat = ThinkingLog(client.chat, self._settings.logged_thinking_chars).chat
        return client

    async def ainvoke(self, messages: list, output_format: type | None = None, **kwargs: Any) -> Any:
        """Один шаг. Без output_format browser-use просит обычный текст, к вопросам теста это не относится."""
        if output_format is None:
            return await super().ainvoke(messages, None, **kwargs)
        block = await self._questions_block()
        if block:
            messages = [*messages, self._message(block)]
        self._set_thinking(messages)
        logging.info("Спрашиваю модель: сообщений %d, снимков %d, лимит ответа %s токенов.", len(messages),
                     len(self._session.images) if self._has_images else 0, self.ollama_options["num_predict"])
        with self._session.thinking():
            try:
                reply = await super().ainvoke(messages, output_format, **kwargs)
            except Exception as error:
                reply = await self._try_again(error, messages, block, output_format, **kwargs)
        reply.completion = self._fixer.fix(reply.completion, output_format)
        return reply

    # --- вопросы со страницы ---
    async def _questions_block(self) -> str | None:
        if not self._session.ready:
            return None
        try:
            block = await self._session.observe()
        except Exception as error:
            logging.warning("Не удалось разобрать вопросы на странице: %s", error)
            self._session.images = []   # снимок остался от прошлого шага, к этому он не относится
            return None
        if block:
            logging.info("%s", block)
        return block

    def _message(self, block: str) -> UserMessage:
        """Блок с вопросами и снимки к нему."""
        if not self._session.images:
            return UserMessage(content=block)
        pictures = [ContentPartImageParam(image_url=ImageURL(url="data:image/jpeg;base64," + image, media_type="image/jpeg"))
                    for image in self._session.images]
        return UserMessage(content=[ContentPartTextParam(text=block), *pictures])

    @property
    def _has_images(self) -> bool:
        return bool(self._session.ready and self._session.images)

    # --- размышления ---
    def _set_thinking(self, messages: list) -> None:
        thinking = self._policy.decide(messages)
        # со снимком модель сначала описывает картинку — обычного лимита не хватает, JSON обрывается
        short_limit = self._settings.reply_tokens * (3 if self._has_images else 1)
        self.ollama_options["think"] = thinking.mode
        self.ollama_options["num_predict"] = self._settings.reply_tokens_thinking if thinking.mode else short_limit
        self.timeout = self._settings.timeout_thinking if thinking.mode else self._settings.timeout
        if self._settings.think_mode == "auto":
            logging.info("💭 Размышления на этом шаге: %s (%s)", "ВКЛ" if thinking.mode else "выкл", thinking.reason)

    # --- шаг не получился ---
    async def _try_again(self, error: Exception, messages: list, block: str | None, output_format: type, **kwargs: Any) -> Any:
        """Тот же шаг ещё раз, но без того, что помешало. Помочь нечем — ошибка идёт дальше."""
        if self.ollama_options.get("think"):
            self._stop_thinking(error)
        elif _is_cut_off(error):
            messages = self._ask_shorter(messages)
        elif self._has_images:
            messages = self._without_images(error, messages, block)
        else:
            raise error
        return await super().ainvoke(messages, output_format, **kwargs)

    def _without_images(self, error: Exception, messages: list, block: str | None) -> list:
        """Модель не принимает картинки."""
        logging.info("🖼️  Модель не приняла снимок (%s) — повторяю шаг без него.", _in_short(error))
        self._session.images = []
        return [*messages[:-1], UserMessage(content=block)]

    def _ask_shorter(self, messages: list) -> list:
        """Снимок здесь ни при чём, он остаётся."""
        logging.info("✂️  Ответ модели оборвался на лимите (раздутый memory) — повторяю шаг с коротким ответом.")
        self.ollama_options["num_predict"] = max(self.ollama_options.get("num_predict") or 0, self._settings.reply_tokens * 2)
        return [*messages, UserMessage(content=_BE_SHORT)]

    def _stop_thinking(self, error: Exception) -> None:
        """Размышления съели весь лимит, зациклились, или модель их не умеет."""
        if _NO_THINKING_RE.search(str(error)):
            self._policy.can_think = False   # qwen3-vl:8b, mistral-small — больше не включаем
            logging.info("💭 Модель %s не умеет размышлять — дальше без размышлений.", self._settings.model)
        reason = "зациклилась в размышлениях" if "зациклил" in str(error) else "не уложилась в лимит с размышлениями"
        logging.info("💭 Модель %s (%s) — повторяю шаг без них.", reason, _in_short(error))
        self.ollama_options["think"] = False
        self.ollama_options["num_predict"] = self._settings.reply_tokens_thinking

    # --- конец ---
    def unload(self) -> None:
        """Просит Ollama сразу убрать модель из памяти (иначе она висит там ещё несколько минут после теста).
        Не получилось — будет ошибка."""
        ollama.Client(timeout=15).generate(model=self._settings.model, keep_alive=0)
