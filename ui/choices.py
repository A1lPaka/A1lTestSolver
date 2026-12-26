"""Что человек выбирает в окне настроек. Здесь только данные."""
from dataclasses import dataclass
from enum import Enum


class SolverChoice(Enum):
    """Кто отвечает на вопросы. Модель какая именно — отдельно, в StartChoice.model."""
    GOOGLE = "Google ИИ-поиск"
    MODEL = "Модель"


class PersonaMode(Enum):
    """Режим «в образе»: как отвечать на вопросы о себе."""
    OFF = "Без образа"
    ON = "С образом"


@dataclass(frozen=True)
class Persona:
    mode: PersonaMode = PersonaMode.OFF
    character: str = ""    # кем быть; пусто — личность самой модели. Хранится, даже когда режим выключен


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
    model: str               # помнится, даже когда отвечает Google
    persona: Persona
    solver: SolverChoice = SolverChoice.MODEL
