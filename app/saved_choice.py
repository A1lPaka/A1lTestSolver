"""Выбор, который программа помнит между запусками: кто отвечает, модель, образ и аватар."""
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from ui.choices import Persona, PersonaMode, SolverChoice


@dataclass(frozen=True)
class SavedChoice:
    model: str
    persona: Persona = field(default_factory=Persona)
    solver: SolverChoice = SolverChoice.MODEL
    has_avatar: bool = False


class ChoiceFile:
    """Файл window_settings.json. Нет его или он испорчен — берутся значения по умолчанию."""

    def __init__(self, path: Path, default_model: str) -> None:
        self._path = path
        self._default = SavedChoice(default_model)

    def load(self) -> SavedChoice:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            persona = Persona(PersonaMode[saved["persona_mode"]], str(saved["character"]))
            solver = SolverChoice[saved.get("solver", SolverChoice.MODEL.name)]   # в старых файлах этой строки нет
            return SavedChoice(str(saved["model"]), persona, solver, saved.get("avatar") is True)
        except FileNotFoundError:
            return self._default
        except (OSError, ValueError, KeyError, TypeError):
            logging.exception("Не прочитались настройки окна")
            return self._default

    def save(self, choice: SavedChoice) -> None:
        saved = {"solver": choice.solver.name, "model": choice.model, "persona_mode": choice.persona.mode.name,
                 "character": choice.persona.character, "avatar": choice.has_avatar}
        try:
            self._path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            logging.exception("Не сохранились настройки окна")
