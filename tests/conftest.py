"""Общее для всех проверок: загрузка старого агента и запрет на настоящую модель."""
import gc
import importlib.util
import os
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import ollama
import pytest

from page_player import FakeOllama

ROOT = Path(__file__).resolve().parent.parent
os.environ["ANONYMIZED_TELEMETRY"] = "false"   # проверки не шлют статистику browser-use, как и сама программа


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


@pytest.fixture(autouse=True)
def windows_are_removed_between_tests(request: pytest.FixtureRequest) -> Iterator[None]:
    """Проверки создают и выбрасывают десятки окон. Python мог убрать их посреди создания нового окна или из чужого
    потока, и процесс изредка падал. Поэтому убираем сами, когда проверка закончилась."""
    if "application" not in request.fixturenames:
        yield
        return
    gc.disable()
    yield
    gc.collect()
    gc.enable()
