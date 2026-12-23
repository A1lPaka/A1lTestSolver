"""Программа с окном: списки, трей, запуск браузера и память о выборе. Без настоящих Chrome и Ollama."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import socket
import subprocess

import httpx
import ollama
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from app.program import Program
from app.saved_choice import ChoiceFile, SavedChoice
from app.watcher import Watcher
from solver.model.installed_models import installed_models
from solver.sources import Chrome, ChromeLauncher
from ui.choices import Persona, PersonaMode, TabRow
from ui.settings_window import SettingsWindow
from ui.theme import Win98Theme
from ui.widgets import CheckList, ListBox, Win98Button

LEFT = Qt.MouseButton.LeftButton
PIXEL = 2
MODEL = "умная:9b"
TABS = [TabRow("a", "Тест"), TabRow("b", "Конспект"), TabRow("c", "Конспект")]    # два названия одинаковые


@pytest.fixture(scope="module")
def application():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(application):
    window = SettingsWindow(Win98Theme(zoom=PIXEL), MODEL, Persona())
    window.set_models(["другая:4b", MODEL])
    window.set_tabs(TABS)
    window.show()
    yield window
    window.close()


def lists(window):
    """Списки сверху вниз: тест, конспекты, модели, образ."""
    return sorted(window.findChildren(ListBox), key=lambda box: box.y())


def click_row(box, row):
    height = 13 if isinstance(box, CheckList) else 11
    QTest.mouseClick(box, LEFT, pos=QPoint(20 * PIXEL, (2 + height * row + 5) * PIXEL))


def start_button(window):
    return window.findChild(Win98Button)


# --- окно настроек ---

def test_choice_has_everything(window):
    tests, notes, models, _ = lists(window)
    assert not start_button(window).isEnabled()    # тест ещё не выбран
    click_row(tests, 0)
    click_row(notes, 1)
    click_row(models, 0)
    sent = []
    window.start_clicked.connect(sent.append)
    QTest.mouseClick(start_button(window), LEFT)
    assert (sent[0].test_id, sent[0].note_ids, sent[0].model) == ("a", ("c",), "другая:4b")


def test_choice_stays_when_tabs_change(window):
    tests, notes, *_ = lists(window)
    click_row(tests, 0)
    click_row(notes, 1)
    window.set_tabs([TabRow("new", "Почта"), TABS[2], TABS[1], TabRow("a", "Тест, вопрос 2")])
    assert tests.current == 3 and notes.checked == [1]
    assert window.choice.test_id == "a" and window.choice.note_ids == ("c",)
    window.set_tabs(TABS[1:])
    assert window.choice.test_id == "" and not start_button(window).isEnabled()


def test_test_tab_is_not_a_note(window):
    tests, notes, *_ = lists(window)
    click_row(notes, 0)
    click_row(tests, 0)
    assert window.choice.note_ids == ()
    click_row(notes, 5)    # пустое место под строками
    assert notes.checked == []


def test_model_survives_silent_ollama(window):
    click_row(lists(window)[0], 0)
    window.set_models(None)
    assert not start_button(window).isEnabled()
    window.set_models([MODEL])
    assert start_button(window).isEnabled() and window.choice.model == MODEL


def test_character_is_optional(window):
    tests, _, _, modes = lists(window)
    edit = window.findChild(QLineEdit)
    click_row(tests, 0)
    assert not edit.isEnabled()
    click_row(modes, 1)
    assert edit.isEnabled() and start_button(window).isEnabled()
    assert window.persona == Persona(PersonaMode.ON, "")
    QTest.keyClicks(edit, "pirate")
    assert window.choice.persona == Persona(PersonaMode.ON, "pirate")


def test_check_list_by_keyboard(window):
    notes = lists(window)[1]
    QTest.keyClick(notes, Qt.Key.Key_Down)
    QTest.keyClick(notes, Qt.Key.Key_Space)
    assert notes.checked == [0]


# --- фокус ---

@pytest.fixture
def elsewhere(application):
    """Чужое окно, в которое уходит фокус."""
    other = QWidget()
    yield other
    other.close()


def go_to(other):
    other.show()
    other.activateWindow()
    QTest.qWait(200)


def test_window_hides_without_focus(program, elsewhere):
    program.show_tabs(TABS)
    QTest.qWaitForWindowActive(program._settings)
    go_to(elsewhere)
    assert not program._settings.isVisible()
    program._tray.open_clicked.emit()    # этот щелчок и отнял фокус: окно закрывали
    assert not program._settings.isVisible()
    QTest.qWait(400)
    program._tray.open_clicked.emit()
    assert program._settings.isVisible()


def test_window_waits_for_opening_browser(program, elsewhere):
    """Фокус забрал сам Chrome: окно остаётся, потом получает фокус обратно."""
    program._auto_hide._resume_timer.setInterval(300)
    program.show_tabs(None)
    QTest.qWaitForWindowActive(program._start)
    QTest.mouseClick(start_button(program._start), LEFT)
    go_to(elsewhere)
    assert program._start.isVisible()
    program.show_tabs(TABS)
    go_to(elsewhere)
    assert program._settings.isVisible()
    QTest.qWait(300)
    assert program._settings.isActiveWindow()
    go_to(elsewhere)
    assert not program._settings.isVisible()


# --- память о выборе ---

def test_choice_file(tmp_path):
    file = ChoiceFile(tmp_path / "choice.json", MODEL)
    assert file.load() == SavedChoice(MODEL)
    choice = SavedChoice("другая:4b", Persona(PersonaMode.ON, "кот"))
    file.save(choice)
    assert file.load() == choice


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"model": "x", "persona_mode": "?", "character": ""}'])
def test_broken_choice_file_is_ignored(tmp_path, text):
    path = tmp_path / "choice.json"
    path.write_text(text, encoding="utf-8")
    assert ChoiceFile(path, MODEL).load() == SavedChoice(MODEL)


# --- вся программа ---

class FakeLauncher:
    def __init__(self):
        self.launches, self.error = 0, None

    def launch(self):
        self.launches += 1
        if self.error:
            raise self.error


class NoTabs:
    def look(self):
        return None


@pytest.fixture
def launcher():
    return FakeLauncher()


@pytest.fixture
def program(application, launcher, tmp_path):
    """Наблюдатели не запущены: вкладки сообщает сама проверка."""
    program = Program(Win98Theme(zoom=PIXEL), launcher, NoTabs(), ChoiceFile(tmp_path / "choice.json", MODEL))
    yield program
    program._start.close()
    program._settings.close()


def test_open_browser_skips_first_window(program):
    program.show_tabs(TABS)
    assert program._settings.isVisible() and not program._start.isVisible()


def test_windows_follow_browser(program, launcher):
    program.show_tabs(None)
    button = start_button(program._start)
    QTest.mouseClick(button, LEFT)
    assert launcher.launches == 1 and not button.isEnabled()
    program.show_tabs(TABS)
    assert program._settings.isVisible() and not program._start.isVisible()
    program.show_tabs(None)
    assert program._start.isVisible() and button.isEnabled() and not program._settings.isVisible()


def test_hidden_window_waits_for_tray(program):
    program.show_tabs(None)
    program._start.close()
    program.show_tabs(TABS)
    assert not program._settings.isVisible()
    program._tray.open_clicked.emit()
    assert program._settings.isVisible()


def test_missing_chrome_can_be_retried(program, launcher):
    program.show_tabs(None)
    launcher.error = FileNotFoundError()
    QTest.mouseClick(start_button(program._start), LEFT)
    assert start_button(program._start).isEnabled()


def test_persona_is_remembered(program):
    program.show_tabs(TABS)
    click_row(lists(program._settings)[3], 1)
    assert program._choice_file.load().persona.mode is PersonaMode.ON


# --- наблюдатель ---

def test_watcher_tells_only_changes(application):
    answers = iter([OSError(), None, [1], OSError(), [1], [2]])

    def look():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    watcher, seen = Watcher(look, 0), []
    watcher.changed.connect(seen.append)
    for _ in range(6):
        watcher._look_once()
    assert seen == [None, [1], [2]]


def test_watcher_stops(application):
    watcher = Watcher(lambda: 1, 60)
    watcher.start()
    watcher.stop()
    assert watcher.isFinished()


# --- Chrome и Ollama ---

def test_chrome_is_open():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert Chrome(port).is_open()
    assert not Chrome(port).is_open()


def test_launcher_opens_own_profile(monkeypatch, tmp_path):
    chrome = tmp_path / "Google/Chrome/Application/chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    commands = []
    monkeypatch.setattr(subprocess, "Popen", commands.append)
    for name in ("ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    ChromeLauncher(9223, tmp_path / "profile").launch()
    assert commands == [[str(chrome), "--remote-debugging-port=9223", f"--user-data-dir={tmp_path / 'profile'}"]]
    monkeypatch.delenv("LOCALAPPDATA")
    with pytest.raises(FileNotFoundError):
        ChromeLauncher(9223, tmp_path).launch()


def test_installed_models(monkeypatch):
    names = [ollama.ListResponse.Model(model=name) for name in ("б:2b", "а:1b")]
    monkeypatch.setattr(ollama.Client, "list", lambda self: ollama.ListResponse(models=names))
    assert installed_models() == ["а:1b", "б:2b"]

    def refuse(self):
        raise httpx.ConnectError("нет связи")

    monkeypatch.setattr(ollama.Client, "list", refuse)
    assert installed_models() is None
