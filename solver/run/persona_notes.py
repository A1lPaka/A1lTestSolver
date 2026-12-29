"""Справка о персонаже: слабая модель знает его плохо и додумывает, поэтому один раз спрашиваем Google."""
import logging
import re
from dataclasses import replace

from ..privacy import PrivacyFilter
from ..sources import AiMode
from ..sources.chrome import connected_browser
from .settings import Settings

# Что в персонаже важно, решает Google: у космодесантника это одно, у кота на пенсии — другое.
# «С разных сторон» — потому что по справке из одних бед модель на все вопросы отвечала «Очень сильно».
_PROMPT = ("Дай короткую характеристику персонажа: {persona}. Сам реши, что в нём самое важное, но покажи его с разных "
           "сторон: и что его мучает, и что ему даётся легко или совсем не трогает. "
           "Не больше 8 коротких строк, только суть: без вступления, без ссылок и без вопросов в конце.")

# «Могу развернуть образ, если уточнишь: …» — Google продолжает разговор, к персонажу это не относится
_OFFER_RE = re.compile(r"\W*(?:(?:я\s+)?могу\s|хотите|хочешь|если\s+(?:хотите|хочешь|нужно|уточни)|уточните|подскажите|нужно\s+ли)", re.I)


class PersonaNotes:
    """Короткая характеристика образа, который ввёл пользователь."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._ai_mode = AiMode(replace(settings, ai_mode_wait=settings.persona_wait))
        self._privacy = PrivacyFilter([settings.registration_name, settings.registration_school])

    async def find(self, ws_url: str) -> str:
        """Текст справки или '', если Google не ответил: тогда модель играет персонажа по памяти."""
        prompt = self._privacy.clean(_PROMPT.format(persona=self._settings.persona))
        try:
            async with connected_browser(ws_url) as browser:
                answer = await self._ai_mode.ask(browser, prompt)
        except Exception as error:
            logging.info("Справку о персонаже получить не вышло: %s", error)
            return ""
        return self._shorten(answer)

    def _shorten(self, answer: str) -> str:
        """Целые строки до предложения продолжить, пока помещаются: справка едет к модели на каждом шаге."""
        kept: list[str] = []
        for line in filter(None, (" ".join(line.split()) for line in answer.splitlines())):
            if kept and _OFFER_RE.match(line):
                break
            if len("\n".join([*kept, line])) > self._settings.persona_notes_chars:
                break
            kept.append(line)
        return "\n".join(kept) or answer.strip()[:self._settings.persona_notes_chars]
