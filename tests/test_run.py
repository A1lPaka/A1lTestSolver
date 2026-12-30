"""Запуск: настройки, задание, отчёт, журнал, лог и весь путь консоли с придуманными Chrome и агентом."""
import asyncio
import builtins
import io
import logging
import re
import signal
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest
from browser_use import ActionResult
from browser_use.dom.serializer.serializer import DOMTreeSerializer
from browser_use.dom.views import NodeType

from fake_chrome import FakeChrome, FakePage, install
from solver.action_log import MODEL
from solver.events import (
    ErrorHappened, Event, Finished, HumanChoice, HumanDone, HumanNeeded, HumanPlace, Note, Outcome, Stage, StageStarted,
)
from solver.model import QuizModel
from solver.page import ResultReader
from solver.questions import Question, QuestionType
from solver.run import model_solver, test_run
from solver.run.browser_use_setup import set_up_browser_use
from solver.run.console_app import ConsoleApp
from solver.run.event_printer import EventPrinter
from solver.run.history import RunHistory, RunRecord
from solver.run.persona_notes import PersonaNotes
from solver.run.quiz_agent import QuizAgent
from solver.run.report import Report
from solver.run.run_log import RunLog
from solver.run.settings import PROJECT_DIR, Settings, SolverKind
from solver.run.task_text import TaskText
from solver.session import AnswerRecord, TestSession, TestSubject
from solver.sources import AiMode, Chrome, ChromeTab, ReferenceLibrary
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
        assert Settings().report_file.parent == PROJECT_DIR   # а не там, откуда запустили программу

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
        assert "одинаковым должен быть характер" in TaskText(Settings(persona="пират"), TestSubject()).build("Тест", "")
        assert "отвечай за СЕБЯ" in TaskText(Settings(persona="standard"), TestSubject()).build("Тест", "")


class TestPersonaNotes:
    """Справка о персонаже от Google."""

    def test_is_needed_only_for_other_persona(self) -> None:
        assert Settings(persona="пират").needs_persona_notes
        assert not Settings().needs_persona_notes and not Settings(persona="standard").needs_persona_notes
        assert not Settings(persona="пират", solver=SolverKind.GOOGLE).needs_persona_notes

    def test_goes_into_task(self) -> None:
        text = TaskText(Settings(persona="пират"), TestSubject()).build("Тест", "", "Любит {ром}\nБоится тишины")
        assert "     Любит {ром}\n     Боится тишины\n6." in text
        assert "Справка об этом персонаже" not in TaskText(Settings(persona="пират"), TestSubject()).build("Тест", "")

    @staticmethod
    def find(monkeypatch: pytest.MonkeyPatch, answer: str | Exception) -> tuple[str, list[str]]:
        asked = []

        @asynccontextmanager
        async def browser(ws_url: str) -> AsyncIterator[None]:
            yield None

        async def ask(self: AiMode, browser: None, prompt: str) -> str:
            asked.append(prompt)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr("solver.run.persona_notes.connected_browser", browser)
        monkeypatch.setattr(AiMode, "ask", ask)
        return asyncio.run(PersonaNotes(Settings(persona="пират", persona_notes_chars=30)).find("ws://chrome")), asked

    def test_asks_once_and_keeps_whole_lines(self, monkeypatch: pytest.MonkeyPatch) -> None:
        notes, asked = self.find(monkeypatch, "Любит ром\n\n  Боится  тишины\nЭта строка уже не помещается")
        assert notes == "Любит ром\nБоится тишины" and len(asked) == 1 and "персонажа: пират." in asked[0]

    def test_offer_to_continue_is_dropped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert self.find(monkeypatch, "Любит ром\nМогу развернуть:\nАкцент")[0] == "Любит ром"
        assert self.find(monkeypatch, "Любит ром\nМогуч и хитёр")[0] == "Любит ром\nМогуч и хитёр"

    def test_trouble_does_not_stop_test(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert self.find(monkeypatch, "")[0] == "" and self.find(monkeypatch, RuntimeError("Chrome закрыт"))[0] == ""


def test_report() -> None:
    steps = SimpleNamespace(model_thoughts=lambda: [SimpleNamespace(memory="мысль")], final_result=lambda: "Тест завершён")
    report = Report(TAB, [RECORD], steps, "", 12.0)
    assert report.summary == (" 1. [один] Столица Италии?\n    ОТВЕТ: Рим   (искал в интернете, нажата «Далее»)\n"
                              "Итог: Тест завершён")
    assert "Результат на странице: не найден" in report.text and report.text.endswith("Шаг 1: мысль")
    assert Report(TAB, [], None, "", 0).summary == "Ответов нет."


def test_late_score_is_written_into_history(tmp_path: Path) -> None:
    history = RunHistory(tmp_path / "history.csv")
    records = [RunRecord("23.12.2026", "10:00", "Тест; «один»", TAB.url, score, "10", "80", log) for score, log in (("", "1.log"), ("", "2.log"))]
    for record in records:
        history.add(record)
    history.set_score("2.log", "8 из 10")
    assert history.runs_of(TAB.url) == [records[0], replace(records[1], score="8 из 10")]
    history.add(records[0])    # дописывать можно и дальше
    assert len(history.runs_of(TAB.url)) == 3 and [file.name for file in tmp_path.iterdir()] == ["history.csv"]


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
    assert re.match(r"\d\d:\d\d:\d\d\.\d{3} \[СКРИПТ\] вопрос\n", text) and "[late] ВНИМАНИЕ: поздняя запись" in text


def test_log_shows_who_acts(tmp_path: Path, clean_logging: None) -> None:
    log = RunLog(Settings(log_dir=tmp_path, registration_name="Иван Петров", registration_school="Школа 5"))
    log.start()
    logging.getLogger().setLevel(logging.INFO)
    logging.info("блок\nвторая строка")
    MODEL.info("думаю, что меня зовут иван петров")
    library = logging.LogRecord("Agent", logging.INFO, "site-packages/browser_use/agent/service.py", 1, "%s", ("  🧠 Memory: да",), None)
    step = logging.LogRecord("Agent", logging.INFO, "site-packages/browser_use/agent/service.py", 1, "%s", ("📍 Step 1:",), None)
    empty = logging.LogRecord("Agent", logging.INFO, "site-packages/browser_use/agent/service.py", 1, "%s", ("\n",), None)
    for record in (library, step, empty):
        logging.getLogger().handle(record)
    print("Школа 5")
    log.stop()
    lines = [re.sub(r"^[\d:.]+ ", "", line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    assert lines == ["[СКРИПТ] блок", "    вторая строка", "[МОДЕЛЬ] думаю, что меня зовут ***", "[МОДЕЛЬ]   🧠 Memory: да",
                     "[BROWSER-USE] 📍 Step 1:", "[СКРИПТ] ***"]


def test_next_run_does_not_write_to_old_log(tmp_path: Path, clean_logging: None) -> None:
    console, logs = sys.stdout, [RunLog(Settings(log_dir=tmp_path / name)) for name in ("first", "second")]
    for log in logs:
        log.start()
        print(f"печать {log.path.parent.name}")
        logging.warning("запись %s", log.path.parent.name)
        log.stop()
    first, second = (log.path.read_text(encoding="utf-8") for log in logs)
    assert "печать first" in first and "запись first" in first and "second" not in first
    assert "печать second" in second and "запись second" in second and sys.stdout is console


def test_console_without_emoji_does_not_break_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clean_logging: None) -> None:
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1251")
    monkeypatch.setattr(sys, "stdout", console)
    log = RunLog(Settings(log_dir=tmp_path))
    log.start()
    print("🙋 проверьте вопрос")
    console.flush()
    assert console.buffer.getvalue().decode("cp1251").startswith("? проверьте вопрос")
    assert "🙋 проверьте вопрос" in log.path.read_text(encoding="utf-8")


def test_single_char_text_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DOMTreeSerializer, "serialize_tree", staticmethod(lambda node, attributes, depth=0: "как было"))
    monkeypatch.setattr(DOMTreeSerializer, "_create_simplified_tree", lambda self, node, depth=0: None)
    set_up_browser_use()

    def shown(text: str) -> str:
        source = SimpleNamespace(node_type=NodeType.TEXT_NODE, node_value=text, snapshot_node=True, is_visible=True)
        return DOMTreeSerializer.serialize_tree(SimpleNamespace(original_node=source), [], 1)

    assert shown(" 8 ") == "\t8" and shown("48") == "как было"


class TestQuizAgent:
    """Чем кончил browser-use: он сам об ошибке не сообщает, а просто останавливается."""

    @staticmethod
    def run(is_successful: bool | None, errors: list[str | None], is_tab_closed: bool = False) -> None:
        settings = Settings()
        session = TestSession(settings, TestSubject(), ReferenceLibrary(settings), lambda event: None)
        session.tab.page = SimpleNamespace(is_closed=lambda: is_tab_closed, frames=[])
        agent = QuizAgent(settings, session, None)

        async def run(max_steps: int, on_step_start: Callable, on_step_end: Callable) -> None:
            await on_step_start(None)
            await on_step_end(SimpleNamespace(state=SimpleNamespace(last_result=[ActionResult(error="мимо")])))

        agent._agent = SimpleNamespace(run=run, history=SimpleNamespace(is_successful=lambda: is_successful, errors=lambda: errors))
        asyncio.run(agent.run())

    def test_finished(self) -> None:
        self.run(True, ["клик не удался", None])

    @pytest.mark.parametrize("is_successful", [None, False])
    def test_gave_up(self, is_successful: bool | None) -> None:
        with pytest.raises(RuntimeError, match="не закончив тест.*нет связи с Ollama"):
            self.run(is_successful, [None, "нет связи с Ollama\nподробности"])

    def test_tab_closed(self) -> None:
        with pytest.raises(RuntimeError, match="вкладка с тестом или сам Chrome"):
            self.run(True, [], is_tab_closed=True)


class FakeAgent:
    """Вместо browser-use: «решает» тест одним ответом. Меняют поведение: connect_problem, problem и act."""
    connect_problem: Exception | None = None
    problem: Exception | None = None
    act: Callable[[], None] | None = None   # что сделать посреди решения; после этого агент «думает» и сам не закончит
    last: "FakeAgent | None" = None

    def __init__(self, settings: Settings, session: Any, model: Any) -> None:
        self.settings = settings
        self.session = session
        self.steps = None
        self.is_closed = self.is_stopped = False
        FakeAgent.last = self

    async def connect(self, ws_url: str, tab_id: str, task: str) -> None:
        self.task = task
        if self.connect_problem:
            raise self.connect_problem

    async def run(self) -> None:
        self.session.book.log.append(RECORD)
        if self.problem:
            raise self.problem
        if FakeAgent.act:
            FakeAgent.act()
            await asyncio.sleep(30)

    def stop(self) -> None:
        self.is_stopped = True

    async def close(self) -> None:
        self.is_closed = True


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clean_logging: None) -> SimpleNamespace:
    """Придуманные Chrome, агент и модель. unloaded — сколько раз выгрузили модель."""
    notes = "Мастер Тихон зажигал фонарь на старой мельнице каждый вечер. " * 8
    chrome = install(monkeypatch, FakeChrome(tabs=[FakePage(TAB.url, TAB.title),
                                                   FakePage("https://site.test/notes", "Лекция", {PAGE_TEXT_JS: notes})]))
    pages = {"/json/version": {"webSocketDebuggerUrl": "ws://chrome"},
             "/json": [{"id": page.id, "type": "page", "title": page._title, "url": page.url} for page in chrome.pages]}
    found = SimpleNamespace(settings=Settings(log_dir=tmp_path / "logs", history_file=tmp_path / "history.csv",
                                              report_file=tmp_path / "report.txt"),
                            folder=tmp_path, unloaded=0, notes=chrome.pages[1])

    def unload(self: QuizModel) -> None:
        found.unloaded += 1

    async def score(self: ResultReader) -> str:
        return "8 из 10"

    monkeypatch.setattr(Chrome, "_get", lambda self, path: pages.get(path))
    monkeypatch.setattr(Chrome, "is_open", lambda self: True)
    monkeypatch.setattr(model_solver, "QuizAgent", FakeAgent)
    monkeypatch.setattr(model_solver, "check_model", lambda model: None)
    monkeypatch.setattr(QuizModel, "unload", unload)
    monkeypatch.setattr(ResultReader, "final_score", score)
    monkeypatch.setattr(FakeAgent, "last", None)
    monkeypatch.chdir(tmp_path)
    return found


class TestTestRun:
    """Запуск без консоли: так им будет пользоваться окно."""

    @staticmethod
    def start(world: SimpleNamespace, listen: Callable[[test_run.TestRun, Event], None] = lambda run, event: None) -> list[Event]:
        """Проводит тест и возвращает все события. listen может вмешаться, получив событие."""
        chrome, events = Chrome(9223), []
        chrome.connect()
        test_tab, note_tab = chrome.tabs()

        def tell(event: Event) -> None:
            events.append(event)
            listen(run, event)

        run = test_run.TestRun(world.settings, chrome, RunLog(world.settings), RunHistory(world.settings.history_file), tell)
        outcome = asyncio.run(run.run(test_tab, [note_tab]))
        assert [event for event in events if isinstance(event, Finished)] == [events[-1]] and events[-1].outcome is outcome
        return events

    @staticmethod
    def stages(events: list[Event]) -> list[Stage]:
        return [event.stage for event in events if isinstance(event, StageStarted)]

    def test_events_in_order(self, world: SimpleNamespace, capsys: pytest.CaptureFixture) -> None:
        events = self.start(world)
        assert self.stages(events) == list(Stage) and events[-1].outcome is Outcome.DONE
        assert events[-1].score == "8 из 10" and "ОТВЕТ: Рим" in events[-1].summary
        assert world.unloaded == 1 and FakeAgent.last.is_closed
        assert capsys.readouterr().out == ""   # сам запуск ничего не печатает

    def test_late_score_is_saved_everywhere(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        """Балла в конце нет: есть кому его дождаться, и найденный балл попадёт в журнал, отчёт и лог."""
        async def nothing(self: ResultReader) -> str:
            return ""

        monkeypatch.setattr(ResultReader, "final_score", nothing)
        runs = []
        events = self.start(world, lambda run, event: runs.append(run))
        assert events[-1].score == "" and runs[0].score_watch is not None
        runs[0]._log.path.parent.mkdir()    # здесь лог не ведётся: его начинает окно
        runs[0].score_watch._save("8 из 10")
        assert RunHistory(world.settings.history_file).runs_of(TAB.url)[0].score == "8 из 10"
        assert "Результат на странице: 8 из 10" in (world.folder / "report.txt").read_text(encoding="utf-8")
        assert "Результат на странице: 8 из 10" in runs[0]._log.path.read_text(encoding="utf-8")

    def test_known_score_is_not_waited_for(self, world: SimpleNamespace) -> None:
        runs = []
        self.start(world, lambda run, event: runs.append(run))
        assert runs[0].score_watch is None

    def test_stop_from_other_thread(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        runs = []
        monkeypatch.setattr(FakeAgent, "act", lambda: Thread(target=runs[0].stop).start())
        events = self.start(world, lambda run, event: runs.append(run))
        assert events[-1].outcome is Outcome.STOPPED and "ОТВЕТ: Рим" in events[-1].summary
        assert world.unloaded == 1 and FakeAgent.last.is_stopped and FakeAgent.last.is_closed
        assert not any(isinstance(event, ErrorHappened) for event in events)

    def test_stop_before_agent(self, world: SimpleNamespace) -> None:
        events = self.start(world, lambda run, event: run.stop() if event == StageStarted(Stage.PREPARING) else None)
        assert events[-1] == Finished(Outcome.STOPPED) and FakeAgent.last is None
        assert not (world.folder / "report.txt").exists()

    def test_unread_notes_wait_for_human(self, world: SimpleNamespace) -> None:
        """Конспект пуст: работа стоит. Проверили снова — всё ещё пуст, исправили — прочитан, и решать начали с ним."""
        text, world.notes.scripts[PAGE_TEXT_JS] = world.notes.scripts[PAGE_TEXT_JS], ""
        asked = []

        def listen(run: test_run.TestRun, event: Event) -> None:
            if isinstance(event, HumanNeeded):
                assert FakeAgent.last is None and event.place is HumanPlace.NOTES and event.tab_id == world.notes.id
                assert "«Лекция»: нет текста" in event.text
                asked.append(event.choices)
                if len(asked) == 2:
                    world.notes.scripts[PAGE_TEXT_JS] = text
                Thread(target=run.choose, args=(HumanChoice.RETRY,)).start()    # из потока окна

        events = self.start(world, listen)
        assert asked == [(HumanChoice.RETRY, HumanChoice.SKIP)] * 2 and events.count(HumanDone()) == 2
        assert events[-1].outcome is Outcome.DONE and "Мастер Тихон" in FakeAgent.last.task

    def test_human_goes_without_notes(self, world: SimpleNamespace) -> None:
        world.notes.scripts[PAGE_TEXT_JS] = ""
        events = self.start(world, lambda run, event: run.choose(HumanChoice.SKIP) if isinstance(event, HumanNeeded) else None)
        assert events[-1].outcome is Outcome.DONE and FakeAgent.last.session.library.is_empty

    def test_stop_while_notes_wait(self, world: SimpleNamespace) -> None:
        world.notes.scripts[PAGE_TEXT_JS] = ""
        events = self.start(world, lambda run, event: run.stop() if isinstance(event, HumanNeeded) else None)
        assert events[-1] == Finished(Outcome.STOPPED) and FakeAgent.last is None

    def test_chrome_closed_while_notes_wait(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        world.notes.scripts[PAGE_TEXT_JS] = ""
        monkeypatch.setattr(Chrome, "is_open", lambda self: False)
        assert ErrorHappened("Не удалось подготовиться к тесту: Chrome закрыт") in self.start(world)

    @pytest.mark.parametrize("problem", [RuntimeError("сбой"), asyncio.CancelledError()])
    def test_agent_failed(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, problem: BaseException) -> None:
        monkeypatch.setattr(FakeAgent, "problem", problem)
        events = self.start(world)
        assert events[-1].outcome is Outcome.FAILED and "ОТВЕТ: Рим" in events[-1].summary
        assert sum(isinstance(event, ErrorHappened) for event in events) == 1
        assert world.unloaded == 1 and FakeAgent.last.is_closed

    def test_not_connected(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(FakeAgent, "connect_problem", RuntimeError("вкладка закрыта"))
        events = self.start(world)
        assert ErrorHappened("Не удалось подключить агента к вкладке с тестом: вкладка закрыта") in events
        assert events[-1] == Finished(Outcome.FAILED) and world.unloaded == 1 and FakeAgent.last.is_closed

    def test_model_is_not_ready(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        def no_model(model: str) -> None:
            raise RuntimeError("Ollama не отвечает")

        monkeypatch.setattr(model_solver, "check_model", no_model)
        events = self.start(world)
        assert ErrorHappened("Не удалось подготовиться к тесту: Ollama не отвечает") in events
        assert events[-1] == Finished(Outcome.FAILED) and FakeAgent.last is None

    @pytest.mark.parametrize("stage", list(Stage))
    def test_model_is_unloaded_if_window_is_gone(self, world: SimpleNamespace, stage: Stage) -> None:
        """Окно закрыли, и с этого этапа каждое событие даёт ошибку."""
        closed = []

        def listen(run: test_run.TestRun, event: Event) -> None:
            if event == StageStarted(stage) or closed:
                closed.append(event)
                raise RuntimeError("окна уже нет")

        assert self.start(world, listen)[-1].outcome is Outcome.DONE
        assert world.unloaded == 1 and FakeAgent.last.is_closed

    def test_model_is_unloaded_if_files_are_busy(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        def busy(*_: Any) -> None:
            raise PermissionError("файл открыт в Excel")

        monkeypatch.setattr(RunHistory, "add", busy)
        monkeypatch.setattr(Report, "save", busy)
        events = self.start(world)
        assert events[-1].outcome is Outcome.DONE and "ОТВЕТ: Рим" in events[-1].summary and world.unloaded == 1
        assert sum("Excel" in event.text for event in events if isinstance(event, Note)) == 2

    def test_model_is_unloaded_if_report_is_broken(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(self: Report) -> str:
            raise ValueError("испорченный журнал шагов")

        monkeypatch.setattr(Report, "summary", property(broken))
        with pytest.raises(ValueError):
            self.start(world)
        assert world.unloaded == 1 and FakeAgent.last.is_closed


def test_new_question_is_told_once() -> None:
    events, settings = [], Settings()
    session = TestSession(settings, TestSubject(), ReferenceLibrary(settings), events.append)
    questions = [Question.from_page({"type": "text", "text": text}) for text in ("Столица Италии?", "Столица Норвегии?")]
    for question in questions:
        question.key = question.make_key()
    for question in (questions[0], questions[0], questions[1]):
        asyncio.run(session._show([question]))
        if question is questions[0]:
            session.book.answers[question.key] = ["Рим"]
    assert [event.text for event in events] == ["Столица Италии?", "Столица Норвегии?"]
    assert [event.number for event in events] == ["1", "2"]


def test_log_works_without_console(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clean_logging: None) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    log = RunLog(Settings(log_dir=tmp_path / "logs"))
    log.start()
    EventPrinter().tell(ErrorHappened("закрыт браузер"))
    sys.stdout.flush()
    assert "закрыт браузер" in log.path.read_text(encoding="utf-8")


def test_missing_console_gets_no_records(monkeypatch: pytest.MonkeyPatch, clean_logging: None) -> None:
    """browser-use завёл запись в консоль, которой нет: каждая строка лога стала бы ошибкой."""
    monkeypatch.setattr(sys, "stderr", None)
    logging.root.addHandler(logging.StreamHandler())
    set_up_browser_use()
    assert not [handler for handler in logging.root.handlers if getattr(handler, "stream", "") is None]


class TestConsole:
    @staticmethod
    def run(world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
        typed = list(answers)
        monkeypatch.setattr(builtins, "input", lambda _: typed.pop(0) if typed else "")
        asyncio.run(ConsoleApp(world.settings).run())

    @pytest.mark.parametrize("problem, title", [(None, "ГОТОВО ЗА"), (RuntimeError("сбой"), "ПРЕРВАНО ОШИБКОЙ ЗА")])
    def test_whole_run(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
                       problem: Exception | None, title: str) -> None:
        monkeypatch.setattr(FakeAgent, "problem", problem)
        self.run(world, monkeypatch, "1", "1", "2", "")
        printed = capsys.readouterr().out
        assert printed.index("Не закрывайте окно") < printed.index("Модель выгружена") < printed.index(title)
        assert "её нельзя добавить как материал" in printed and "ОТВЕТ: Рим" in printed and world.unloaded == 1
        assert "Мастер Тихон" in FakeAgent.last.task and FakeAgent.last.is_closed
        assert FakeAgent.last.session.subject.topic == "химии оксиды" and not FakeAgent.last.session.library.is_empty
        assert "8 из 10" in (world.folder / "report.txt").read_text(encoding="utf-8")
        assert RunHistory(world.settings.history_file).runs_of(TAB.url)[0].answers == "1"

    def test_ctrl_c_shows_report(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture) -> None:
        monkeypatch.setattr(FakeAgent, "act", lambda: signal.raise_signal(signal.SIGINT))
        self.run(world, monkeypatch, "1", "")
        printed = capsys.readouterr().out
        assert "ОСТАНОВЛЕНО ЗА" in printed and "ОТВЕТ: Рим" in printed and world.unloaded == 1

    def test_unread_notes(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        world.notes.scripts[PAGE_TEXT_JS] = ""
        self.run(world, monkeypatch, "1", "2", "", "9", "2")    # тест, конспект, хватит, нет такого номера, без конспекта
        assert FakeAgent.last.is_closed and FakeAgent.last.session.library.is_empty

    def test_wrong_number(self, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
        self.run(world, monkeypatch, "7")
        assert "Неверный номер" in capsys.readouterr().out and not (world.folder / "report.txt").exists()
