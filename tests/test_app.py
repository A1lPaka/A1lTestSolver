"""Программа с окном: списки, трей, запуск браузера и память о выборе. Без настоящих Chrome и Ollama."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import socket
import subprocess

import httpx
import ollama
import pytest
from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from app.program import Program
from app.saved_choice import ChoiceFile, SavedChoice
from app.watcher import Watcher
from solver.events import AnswerGiven, ErrorHappened, Finished, HelpNeeded, Outcome, QuestionShown, Stage, StageStarted
from solver.model.installed_models import installed_models
from solver.sources import Chrome, ChromeLauncher
from qt_wait import wait_for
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


class FakeRun(QObject):
    """Вместо потока с тестом: события сообщает сама проверка."""
    happened = Signal(object)
    last = None

    def __init__(self, choice):
        super().__init__()
        self.choice, self.is_started, self.is_stopped = choice, False, False
        FakeRun.last = self

    def start(self):
        self.is_started = True

    def stop(self):
        self.is_stopped = True

    def wait(self):
        pass


@pytest.fixture
def launcher():
    return FakeLauncher()


@pytest.fixture
def program(application, launcher, tmp_path):
    """Наблюдатели не запущены: вкладки сообщает сама проверка."""
    program = Program(Win98Theme(zoom=PIXEL), launcher, NoTabs(), ChoiceFile(tmp_path / "choice.json", MODEL),
                      FakeRun)
    yield program
    program.stop()
    screens = program._screens
    for window in (program._start, program._settings, screens.progress, screens.answers, screens.error):
        window.close()


def test_open_browser_skips_first_window(program):
    program.show_tabs(TABS)
    assert program._settings.isVisible() and not program._start.isVisible()


def test_windows_follow_browser(program, launcher):
    program.show_tabs(None)
    button = start_button(program._start)
    QTest.mouseClick(button, LEFT)
    assert not button.isEnabled()
    assert wait_for(lambda: launcher.launches == 1)    # запускается в другом потоке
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
    assert wait_for(start_button(program._start).isEnabled)
    assert not program._launch_timer.isActive()


def test_persona_is_remembered(program):
    program.show_tabs(TABS)
    click_row(lists(program._settings)[3], 1)
    assert wait_for(lambda: program._choice_file.load().persona.mode is PersonaMode.ON)


# --- тест идёт ---

@pytest.fixture
def running(program, monkeypatch):
    """Программа, в которой нажали «Старт». notices — уведомления Windows."""
    program.notices = []
    monkeypatch.setattr(program._tray, "notify", lambda *text: program.notices.append(text))
    program._settings.set_models([MODEL])
    program.show_tabs(TABS)
    click_row(lists(program._settings)[0], 0)
    QTest.mouseClick(start_button(program._settings), LEFT)
    return program


def test_start_shows_progress(running):
    screens = running._screens
    assert FakeRun.last.is_started and FakeRun.last.choice.test_id == "a"
    assert screens.progress.isVisible() and not running._settings.isVisible()
    for event in (StageStarted(Stage.SOLVING), QuestionShown("7", "Столица?"), AnswerGiven("Столица?", ["Рим"])):
        FakeRun.last.happened.emit(event)
    assert screens.progress._question._text == "Вопрос 7" and screens.progress._answer.text == "Рим"
    running.show_tabs(None)    # Chrome закрыли посреди теста: об этом сообщит сам агент
    assert screens.progress.isVisible() and not running._start.isVisible()


def test_done_goes_to_tray_and_notice_opens_answers(running):
    screens = running._screens
    FakeRun.last.happened.emit(HelpNeeded("Проверьте вопрос 2."))
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим", "8 из 10"))
    assert len(running.notices) == 1
    assert not screens.progress.isVisible() and not screens.answers.isVisible()
    running._tray.messageClicked.emit()
    assert screens.answers.isVisible()
    assert all(part in screens.answers._text.text for part in ("1. Рим", "8 из 10", "Проверьте вопрос 2."))
    QTest.mouseClick(start_button(screens.answers), LEFT)
    assert running._settings.isVisible() and not screens.answers.isVisible()


def test_error_stays_on_screen(running, elsewhere):
    error = running._screens.error
    running._screens.progress.close()    # окно было спрятано, но об ошибке надо узнать
    FakeRun.last.happened.emit(ErrorHappened("Ollama не отвечает"))
    FakeRun.last.happened.emit(Finished(Outcome.FAILED))
    assert error.isVisible() and error._text.text == "Ollama не отвечает"
    go_to(elsewhere)
    assert error.isVisible() and not running.notices
    running.show_tabs(None)
    QTest.mouseClick(start_button(error), LEFT)
    assert running._start.isVisible() and not error.isVisible()


@pytest.mark.parametrize("summary", ["", "1. Рим"])
def test_stop(running, summary):
    progress = running._screens.progress
    QTest.mouseClick(start_button(progress), LEFT)
    assert FakeRun.last.is_stopped and not start_button(progress).isEnabled()
    FakeRun.last.happened.emit(Finished(Outcome.STOPPED, summary))
    assert (running._screens.answers if summary else running._settings).isVisible()
    assert not progress.isVisible() and not running.notices


def test_quit_waits_for_test(running):
    quits = []
    running.quit_asked.connect(lambda: quits.append(1))
    running._tray.quit_clicked.emit()
    assert FakeRun.last.is_stopped and not quits
    FakeRun.last.happened.emit(Finished(Outcome.STOPPED))
    assert quits == [1]


def test_progress_hides_only_after_chrome_took_focus(running, elsewhere):
    running._auto_hide._resume_timer.setInterval(100)
    progress = running._screens.progress
    go_to(elsewhere)
    assert progress.isVisible()
    FakeRun.last.happened.emit(StageStarted(Stage.SOLVING))
    QTest.qWait(200)
    go_to(elsewhere)
    assert not progress.isVisible()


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
