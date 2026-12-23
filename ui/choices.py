"""Что человек выбирает в окне настроек. Здесь только данные."""
from dataclasses import dataclass
from enum import Enum


class PersonaMode(Enum):
    """Режим «в образе»: как отвечать на вопросы о себе."""
    OFF = "Выключен"
    OWN = "Своя личность"
    CHARACTER = "Свой персонаж"


@dataclass(frozen=True)
class Persona:
    mode: PersonaMode = PersonaMode.OFF
    character: str = ""    # описание персонажа; хранится, даже когда выбран другой режим

    @property
    def is_ready(self) -> bool:
        """Персонажа без описания быть не может."""
        return self.mode is not PersonaMode.CHARACTER or bool(self.character.strip())


@dataclass(frozen=True)
class TabRow:
    """Вкладка браузера в списке. Названия бывают одинаковые, поэтому вкладку узнаём по id."""
    id: str
    name: str


@dataclass(frozen=True)
class StartChoice:
    """Всё, что нужно для запуска."""
    test_id: str
    note_ids: tuple[str, ...]
    model: str
    persona: Persona
