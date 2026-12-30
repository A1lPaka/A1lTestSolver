"""Общее для всех проверок: загрузка прошлой версии программы и запрет на настоящую модель."""
import gc
import importlib.util
import io
import os
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import ollama
import pytest

from page_player import FakeOllama

ROOT = Path(__file__).resolve().parent.parent
os.environ["ANONYMIZED_TELEMETRY"] = "false"   # проверки не шлют статистику browser-use, как и сама программа


@pytest.fixture(scope="session")
def previous(tmp_path_factory: pytest.TempPathFactory) -> ModuleType:
    """Программа из ветки main, то есть до правок, которые ещё не приняты: образец, с которым сравниваем.
    Лежит во временной папке под другим именем, поэтому обе версии работают рядом и не мешают друг другу."""
    folder = tmp_path_factory.mktemp("previous")
    archive = subprocess.run(["git", "archive", "main", "solver"], cwd=ROOT, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(folder, filter="data")
    package = folder / "solver"
    spec = importlib.util.spec_from_file_location("previous_solver", package / "__init__.py", submodule_search_locations=[str(package)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module   # иначе её части не найдут друг друга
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
