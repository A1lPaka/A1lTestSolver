"""Общее для всех проверок: загрузка старого агента и запрет на настоящую модель."""
import importlib.util
from pathlib import Path
from types import ModuleType

import ollama
import pytest

from page_player import FakeOllama

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def original() -> ModuleType:
    """original/agent.py: образец, с которым сравниваем."""
    spec = importlib.util.spec_from_file_location("original_agent", ROOT / "original" / "agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def no_real_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "AsyncClient", FakeOllama)
