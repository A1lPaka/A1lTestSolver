"""Запуск: настройки, задание, отчёт, журнал, лог и весь путь консоли с придуманными Chrome и агентом."""
import asyncio
import builtins
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from browser_use.dom.serializer.serializer import DOMTreeSerializer
from browser_use.dom.views import NodeType

from fake_chrome import FakeChrome, FakePage, install
from solver.model import QuizModel
from solver.page import ResultReader
from solver.questions import QuestionType
from solver.run import test_run
from solver.run.browser_use_setup import set_up_browser_use
from solver.run.console_app import ConsoleApp
from solver.run.history import RunHistory, RunRecord
from solver.run.report import Report
from solver.run.run_log import RunLog
from solver.run.settings import PROJECT_DIR, Settings
from solver.run.task_text import TaskText
from solver.session import AnswerRecord, TestSubject
from solver.sources import Chrome, ChromeTab
from solver.sources.page_scripts import PAGE_TEXT_JS

RECORD = AnswerRecord(QuestionType.SINGLE, "Столица Италии?", ["Рим"], was_searched=True, after="Скрипт нажал «Далее»")
TAB = ChromeTab("t1", "Тест по химии: оксиды", "https://site.test/t?id=1")


class TestSettings:
    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENT_MODEL", raising=False)
        monkeypatch.setenv("AGENT_PERSONA", "Standard")
        assert Settings.from_environment().model == "qwen3.5:9b" and Settings.from_environment().has_own_persona
        monkeypatch.setenv("AGENT_MODEL", "gemma4:12b")
        assert Settings.from_environment().model == "gemma4:12b"

    def test_files_are_in_project_folder(self) -> None:
        assert (PROJECT_DIR / "solver" / "__main__.py").exists()
        assert Settings().log_dir == PROJECT_DIR / "logs" and Settings().history_file.parent == PROJECT_DIR
        assert not Settings().report_file.is_absolute()

    def test_final_button_is_for_human(self) -> None:
        assert not Settings().press_final_button and Settings().final_instruction.startswith("НЕ нажимай")


class TestTask:
    def test_notes(self) -> None:
        whole = TaskText(Settings(), TestSubject(has_whole_notes=True)).build("Тест", "КОНСПЕКТ {1}")
        part = TaskText(Settings(), TestSubject()).build("Тест", "КОНСПЕКТ {1}")
        assert "Ниже ВЕСЬ конспект" in whole and "Используй эти материалы" in part
        assert whole.endswith("КОНСПЕКТ {1}") and "НЕ нажимай её, а вызови finish_test" in part

    def test_persona(self) -> None:
        assert "В ОБРАЗЕ персонажа: пират" in TaskText(Settings(persona="пират"), TestSubject()).build("Тест", "")
        assert "отвечай за СЕБЯ" in TaskText(Settings(persona="standard"), TestSubject()).build("Тест", "")


def test_report() -> None:
    steps = SimpleNamespace(model_thoughts=lambda: [SimpleNamespace(memory="мысль")], final_result=lambda: "Тест завершён")
    report = Report(TAB, [RECORD], steps, "", 12.0)
    assert report.summary == (" 1. [один] Столица Италии?\n    ОТВЕТ: Рим   (искал в интернете, нажата «Далее»)\n"
                              "Итог: Тест завершён")
    assert "Результат на странице: не найден" in report.text and report.text.endswith("Шаг 1: мысль")
    assert Report(TAB, [], None, "", 0).summary == "Ответов нет."


def test_history_knows_same_test(tmp_path: Path) -> None:
    history = RunHistory(tmp_path / "history.csv")
    assert history.runs_of(TAB.url) == []
    record = RunRecord("23.12.2026", "10:00", "Тест; «один»", TAB.url + "&utm_source=x#top", "8 из 10", "10", "80", "run.log")
    history.add(record)
    history.add(RunRecord("23.12.2026", "11:00", "Другой", "https://site.test/t?id=2", "", "0", "5", "run.log"))
    assert history.runs_of(TAB.url) == [record]


@pytest.fixture
def clean_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Возвращает логи и консоль на место после проверки."""
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    loggers = [logging.getLogger(), *(item for item in logging.root.manager.loggerDict.values() if isinstance(item, logging.Logger))]
    for logger in loggers:
        monkeypatch.setattr(logger, "handlers", list(logger.handlers))


def test_log_has_console_and_late_loggers(tmp_path: Path, clean_logging: None) -> None:
    log = RunLog(Settings(log_dir=tmp_path / "logs"))
    log.start()
    print("\x1b[31mвопрос\x1b[0m")
    late = logging.getLogger("late")
    late.propagate = False
    log.attach()
    late.warning("поздняя запись")
    text = log.path.read_text(encoding="utf-8")
    assert text.startswith("вопрос\n") and "[late] поздняя запись" in text


def test_single_char_text_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DOMTreeSerializer, "serialize_tree", staticmethod(lambda node, attributes, depth=0: "как было"))
    monkeypatch.setattr(DOMTreeSerializer, "_create_simplified_tree", lambda self, node, depth=0: None)
    set_up_browser_use()

    def shown(text: str) -> str:
        source = SimpleNamespace(node_type=NodeType.TEXT_NODE, node_value=text, snapshot_node=True, is_visible=True)
        return DOMTreeSerializer.serialize_tree(SimpleNamespace(original_node=source), [], 1)

    assert shown(" 8 ") == "\t8" and shown("48") == "как было"


class FakeAgent:
    """Вместо browser-use: «решает» тест одним ответом."""
    problem: Exception | None = None

    def __init__(self, settings: Settings, session: Any, model: Any) -> None:
        self.session = session
        self.steps = None

    async def connect(self, ws_url: str, tab_id: str, task: str) -> None:
        FakeAgent.last, self.task = self, task

    async def run(self) -> None:
        self.session.book.log.append(RECORD)
        if self.problem:
            raise self.problem

    async def close(self) -> None:
        self.is_closed = True


class TestConsole:
    @staticmethod
    def run(monkeypatch: pytest.MonkeyPatch, folder: Path, *answers: str) -> None:
        notes = "Мастер Тихон зажигал фонарь на старой мельнице каждый вечер. " * 8
        chrome = install(monkeypatch, FakeChrome(tabs=[FakePage(TAB.url, TAB.title),
                                                       FakePage("https://site.test/notes", "Лекция", {PAGE_TEXT_JS: notes})]))
        pages = {"/json/version": {"webSocketDebuggerUrl": "ws://chrome"},
                 "/json": [{"id": page.id, "type": "page", "title": page._title, "url": page.url} for page in chrome.pages]}
        typed = list(answers)
        monkeypatch.setattr(Chrome, "_get", lambda self, path: pages.get(path))
        monkeypatch.setattr(builtins, "input", lambda _: typed.pop(0) if typed else "")
        monkeypatch.setattr(test_run, "QuizAgent", FakeAgent)
        monkeypatch.setattr(QuizModel, "unload", lambda self: print("модель выгружена"))

        async def score(self: ResultReader) -> str:
            return "8 из 10"

        monkeypatch.setattr(ResultReader, "final_score", score)
        monkeypatch.chdir(folder)
        asyncio.run(ConsoleApp(Settings(log_dir=folder / "logs", history_file=folder / "history.csv")).run())

    @pytest.mark.parametrize("problem", [None, RuntimeError("сбой"), asyncio.CancelledError()])
    def test_whole_run(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture,
                       clean_logging: None, problem: Exception | None) -> None:
        monkeypatch.setattr(FakeAgent, "problem", problem)
        self.run(monkeypatch, tmp_path, "1", "1", "2", "")
        printed = capsys.readouterr().out
        assert printed.index("Не закрывайте окно") < printed.index("ГОТОВО ЗА")
        assert "её нельзя добавить как материал" in printed and "ОТВЕТ: Рим" in printed and "модель выгружена" in printed
        assert "Мастер Тихон" in FakeAgent.last.task and FakeAgent.last.is_closed
        assert FakeAgent.last.session.subject.topic == "химии оксиды" and not FakeAgent.last.session.library.is_empty
        assert "8 из 10" in (tmp_path / "report.txt").read_text(encoding="utf-8")
        assert RunHistory(tmp_path / "history.csv").runs_of(TAB.url)[0].answers == "1"

    def test_wrong_number(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture,
                          clean_logging: None) -> None:
        self.run(monkeypatch, tmp_path, "7")
        assert "Неверный номер" in capsys.readouterr().out and not (tmp_path / "report.txt").exists()
