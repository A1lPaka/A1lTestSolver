"""Тест в отдельном потоке: события доходят до окна, выбор — до агента. Chrome, агент и модель придуманные."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import socket
import sys
import threading

import ollama
import pytest
from playwright.sync_api import sync_playwright
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from app.browser_tabs import BrowserTabs
from app.run_thread import RunThread
from solver.events import ErrorHappened, Finished, HumanChoice, HumanNeeded, Outcome, Stage, StageStarted
from solver.google import google_solver
from solver.run import model_solver
from solver.run.settings import Settings
from solver.sources import Chrome
from solver.sources.ai_mode_page import AiPageState
from qt_wait import wait_for
from test_google import PAGES, RADIO, FakeGoogle
from test_run import FakeAgent, clean_logging, world    # clean_logging и world — заготовки pytest
from ui.choices import Persona, PersonaMode, SolverChoice, StartChoice

ON, OFF = PersonaMode.ON, PersonaMode.OFF


@pytest.fixture(scope="module")
def application():
    yield QApplication.instance() or QApplication([])


class Listener(QObject):
    """Живёт в главном потоке, как окно."""

    def __init__(self):
        super().__init__()
        self.events, self.threads = [], set()

    def hear(self, event):
        self.events.append(event)
        self.threads.add(threading.current_thread())


def choose(persona=Persona(), test_id=None, notes=()):
    ids = [tab.id for tab in Chrome(9223).tabs()]
    return StartChoice(test_id or ids[0], notes or (ids[1],), "умная:9b", persona)


def solve(world, choice, on_start=lambda run: None):
    """Проводит тест целиком и возвращает события."""
    run, listener = RunThread(world.settings, choice), Listener()
    run.happened.connect(listener.hear)
    on_start(run)
    run.start()
    assert wait_for(lambda: any(isinstance(event, Finished) for event in listener.events), 20)
    assert run.wait(5000) and listener.threads == {threading.main_thread()}
    return listener.events


@pytest.mark.parametrize("persona, setting", [
    (Persona(OFF, "пират"), ""), (Persona(ON, ""), "standard"), (Persona(ON, "  "), "standard"),
    (Persona(ON, "пират на пенсии"), "пират на пенсии")])
def test_whole_test(application, world, persona, setting):
    console = sys.stdout
    events = solve(world, choose(persona))
    assert events[0] == StageStarted(Stage.PREPARING) and events[-1].outcome is Outcome.DONE
    assert "ОТВЕТ: Рим" in events[-1].summary and world.unloaded == 1
    assert (FakeAgent.last.settings.persona, FakeAgent.last.settings.model) == (setting, "умная:9b")
    log, = (world.folder / "logs").glob("run_*.log")
    assert "ОТВЕТ: Рим" in log.read_text(encoding="utf-8") and sys.stdout is console


def test_stop_from_window(application, world, monkeypatch):
    runs = []
    monkeypatch.setattr(FakeAgent, "act", lambda: threading.Thread(target=runs[0].stop).start())
    assert solve(world, choose(), runs.append)[-1].outcome is Outcome.STOPPED and world.unloaded == 1


def test_stop_before_start(application, world):
    assert solve(world, choose(), RunThread.stop)[-1] == Finished(Outcome.STOPPED) and FakeAgent.last is None


def test_closed_note_is_asked_about(application, world):
    """Конспект закрыли в последний миг: программа спрашивает, а не решает без него молча."""
    def skip(run):
        run.happened.connect(lambda event: run.choose(HumanChoice.SKIP) if isinstance(event, HumanNeeded) else None)

    events = solve(world, choose(notes=("нет такой",)), skip)
    asked, = [event for event in events if isinstance(event, HumanNeeded)]
    assert "вкладка закрыта" in asked.text and events[-1].outcome is Outcome.DONE


def test_closed_test_tab(application, world):
    error, finished = solve(world, choose(test_id="нет такой"))
    assert "Вкладка с тестом закрыта" in error.text and finished == Finished(Outcome.FAILED)


def test_closed_chrome(application, world, monkeypatch):
    choice = choose()

    def refuse(self, path):
        raise ConnectionRefusedError

    monkeypatch.setattr(Chrome, "_get", refuse)
    error, finished = solve(world, choice)
    assert isinstance(error, ErrorHappened) and "Chrome закрыт" in error.text and finished.outcome is Outcome.FAILED


def test_missing_model(application, world, monkeypatch):
    def no_model(model):
        raise RuntimeError(f"В Ollama нет модели {model}")

    monkeypatch.setattr(model_solver, "check_model", no_model)
    events = solve(world, choose())
    assert any(isinstance(event, ErrorHappened) and "умная:9b" in event.text for event in events)


# --- Google ИИ-поиск ---

@pytest.fixture
def real_browser(tmp_path):
    """Настоящий скрытый Chromium с портом управления и страницей теста. Возвращает порт."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            tmp_path / "profile", args=[f"--remote-debugging-port={port}", "--host-resolver-rules=MAP * ~NOTFOUND"])
        context.pages[0].goto((PAGES / "01a_radio_checkbox.html").as_uri())
        context.pages[0].get_by_role("button").first.click()    # «Начать» нажимает человек
        yield port
        context.close()


def test_google_from_window(application, real_browser, tmp_path, monkeypatch, clean_logging):
    """Весь путь от «Старт»: Google на второй вопрос не открылся, программа зовёт человека, потом нажали «Стоп»."""
    def no_ollama(*_, **__):
        raise AssertionError("Google решает без Ollama")

    monkeypatch.setattr(ollama.Client, "_request_raw", no_ollama)
    monkeypatch.setattr(model_solver, "check_model", no_ollama)
    google = FakeGoogle(RADIO)
    answer = google.ask

    async def ask(*question):
        state = await answer(*question)
        return state if len(google.prompts) == 1 else AiPageState(trouble="не открылся")
    google.ask = ask
    monkeypatch.setattr(google_solver, "GoogleChat", lambda *_: google)
    settings = Settings(port=real_browser, log_dir=tmp_path / "logs", history_file=tmp_path / "history.csv",
                        report_file=tmp_path / "report.txt", auto_advance_wait=0.2, next_question_wait=2)
    chrome = Chrome(real_browser)
    chrome.connect()
    test_id = chrome.tabs()[0].id
    run, listener = RunThread(settings, StartChoice(test_id, (), "", Persona(), SolverChoice.GOOGLE)), Listener()
    run.happened.connect(listener.hear)
    run.start()
    assert wait_for(lambda: any(isinstance(event, HumanNeeded | Finished) for event in listener.events), 30)
    called = listener.events[-1]
    assert isinstance(called, HumanNeeded) and called.tab_id == test_id
    BrowserTabs(chrome).show(called.tab_id)
    run.stop()
    assert wait_for(lambda: isinstance(listener.events[-1], Finished), 20) and run.wait(5000)
    assert listener.events[-1].outcome is Outcome.STOPPED and "ОТВЕТ:" in listener.events[-1].summary
    assert not any(isinstance(event, ErrorHappened) for event in listener.events)
