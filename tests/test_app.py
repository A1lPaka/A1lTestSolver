"""Программа с окном: списки, трей, запуск браузера и память о выборе. Без настоящих Chrome и Ollama."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import asyncio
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
from solver.events import (
    AnswerGiven, ErrorHappened, Finished, HelpNeeded, HumanChoice, HumanDone, HumanNeeded, HumanPlace, Outcome, QuestionShown,
    SearchDone, SearchStarted, Stage, StageStarted, ThinkingDone, ThinkingStarted,
)
from solver.model.installed_models import installed_models
from solver.sources import Chrome, ChromeLauncher
from qt_wait import wait_for
from ui.avatar_window import AvatarWindow
from ui.choices import Persona, PersonaMode, SolverChoice, TabRow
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
    """Списки сверху вниз: тест, конспекты, модели. Аватары, если их список виден, в конце."""
    return sorted((box for box in window.findChildren(ListBox) if not box.isHidden()), key=lambda box: box.y())


def click_row(box, row):
    height = 13 if isinstance(box, CheckList) else 11
    QTest.mouseClick(box, LEFT, pos=QPoint(20 * PIXEL, (2 + height * row + 5) * PIXEL))


def tick(box):
    QTest.mouseClick(box, LEFT, pos=QPoint(10, 10))


def start_button(window):
    return window.findChild(Win98Button)


# --- окно настроек ---

def test_choice_has_everything(window):
    tests, notes, models = lists(window)
    assert not start_button(window).isEnabled()    # тест ещё не выбран
    click_row(tests, 0)
    click_row(notes, 1)
    click_row(models, 1)    # первый в списке — Google
    sent = []
    window.start_clicked.connect(sent.append)
    QTest.mouseClick(start_button(window), LEFT)
    assert (sent[0].test_id, sent[0].note_ids, sent[0].model) == ("a", ("c",), "другая:4b")
    assert sent[0].solver is SolverChoice.MODEL


def test_google_does_not_need_ollama(window):
    tests, _, models = lists(window)
    click_row(tests, 0)
    for found in (None, [], ["другая:4b"]):    # Ollama не отвечает, пустая, нет нужной модели
        window.set_models(found)
        assert models._items == ["Google ИИ-поиск", *(found or [])] and models.current == -1
        assert not start_button(window).isEnabled()
    click_row(models, 0)
    window.set_models(None)
    assert start_button(window).isEnabled() and models.current == 0
    assert (window.choice.solver, window.choice.model) == (SolverChoice.GOOGLE, MODEL)
    window.set_models([MODEL])
    assert models.current == 0    # Ollama ожила — выбор не перескочил
    click_row(models, 1)
    assert window.choice.solver is SolverChoice.MODEL


def test_google_is_there_before_ollama_answers(application):
    window = SettingsWindow(Win98Theme(zoom=PIXEL), MODEL, Persona(), SolverChoice.GOOGLE)
    assert lists(window)[2]._items == ["Google ИИ-поиск"] and lists(window)[2].current == 0
    window.close()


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
    """Поле образа появляется вместе с галочкой, а написанное помнится и без неё."""
    edit, low = window.findChild(QLineEdit), window.preferred_size().height
    click_row(lists(window)[0], 0)
    assert not edit.isVisible()
    tick(window._persona)
    assert edit.isVisible() and start_button(window).isEnabled() and window.preferred_size().height > low
    assert window.persona == Persona(PersonaMode.ON, "")
    QTest.keyClicks(edit, "pirate")
    assert window.choice.persona == Persona(PersonaMode.ON, "pirate")
    tick(window._persona)
    assert not edit.isVisible() and window.persona == Persona(PersonaMode.OFF, "pirate")
    assert wait_for(lambda: window.height() == low * PIXEL)


def test_avatar_list_is_for_several(window):
    """Один аватар — только галочка. Несколько — под галочкой список, но лишь пока она стоит."""
    box = window._avatar_list
    window.set_avatars(["Кот"], "Кот")
    tick(window._avatar)
    assert not box.isVisible() and window.avatar == "Кот"
    window.set_avatars(["Кот", "Маг", "Пёс", "Скрепка"], "Пёс")    # папку добавили, пока окно открыто
    assert box.isVisible() and window.avatar == "Пёс"
    chosen = []
    window.avatar_chosen.connect(chosen.append)
    assert wait_for(lambda: window.height() == window.preferred_size().height * PIXEL)
    click_row(box, 0)
    assert chosen == [window.avatar]
    tick(window._avatar)
    assert not box.isVisible()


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


def test_window_stays_without_focus(program, elsewhere):
    """Щёлкнули мимо или фокус забрал Chrome: в трей окно прячет только «крестик»."""
    program.show_tabs(None)
    QTest.qWaitForWindowActive(program._start)
    go_to(elsewhere)
    assert program._start.isVisible()
    program.show_tabs(TABS)
    go_to(elsewhere)
    assert program._settings.isVisible()


# --- память о выборе ---

def test_choice_file(tmp_path):
    file = ChoiceFile(tmp_path / "choice.json", MODEL)
    assert file.load() == SavedChoice(MODEL)
    choice = SavedChoice("другая:4b", Persona(PersonaMode.ON, "кот"), SolverChoice.GOOGLE, has_avatar=True)
    file.save(choice)
    assert file.load() == choice


def test_old_choice_file(tmp_path):
    """В файлах прошлых версий про решателя ничего нет."""
    path = tmp_path / "choice.json"
    path.write_text('{"model": "другая:4b", "persona_mode": "OFF", "character": ""}', encoding="utf-8")
    assert ChoiceFile(path, MODEL).load() == SavedChoice("другая:4b")


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"model": "x", "persona_mode": "?", "character": ""}',
                                  '{"model": "x", "persona_mode": "ON", "character": "", "solver": "?"}'])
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
    def __init__(self):
        self.shown, self.error = [], None

    def show(self, tab_id):
        if self.error:
            raise self.error
        self.shown.append(tab_id)

    def look(self):
        return None


class FakeRun(QObject):
    """Вместо потока с тестом: события сообщает сама проверка."""
    happened = Signal(object)
    last = None
    score_watch = None    # кто дождётся балла

    def __init__(self, choice):
        super().__init__()
        self.choice, self.is_started, self.is_stopped, self.chosen = choice, False, False, []
        FakeRun.last = self

    def start(self):
        self.is_started = True

    def stop(self):
        self.is_stopped = True

    def wait(self):
        pass

    def choose(self, choice):
        self.chosen.append(choice)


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
    for window in (program._start, program._settings, screens.progress, screens.answers):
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
    tick(program._settings._persona)
    assert wait_for(lambda: program._choice_file.load().persona.mode is PersonaMode.ON)


def test_google_is_remembered(program):
    program.show_tabs(TABS)
    click_row(lists(program._settings)[2], 0)
    assert wait_for(lambda: program._choice_file.load() == SavedChoice(MODEL, Persona(), SolverChoice.GOOGLE))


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


def test_avatar_replaces_answers(program):
    """Галочка стоит: вместо окна с ответами аватар, он просыпается и переходит в покой. «Стоп» и просьба на месте."""
    program._settings.set_models([MODEL])
    program.show_tabs(TABS)
    click_row(lists(program._settings)[0], 0)
    tick(program._settings._avatar)
    assert wait_for(lambda: program._choice_file.load().has_avatar)
    QTest.mouseClick(start_button(program._settings), LEFT)
    window = program._screens.progress
    avatar = window._avatar
    assert isinstance(window, AvatarWindow) and window.isVisible() and avatar.isVisible()
    assert not avatar.is_awake
    assert wait_for(lambda: avatar.is_awake, seconds=8)
    for event in (StageStarted(Stage.SOLVING), QuestionShown("7", "Столица?"), AnswerGiven("Столица?", ["Рим"])):
        FakeRun.last.happened.emit(event)
    assert window._answer.text == "Рим" and not window._stage.isVisible()
    FakeRun.last.happened.emit(HumanNeeded("Пройдите проверку", HumanPlace.GOOGLE, "g"))
    assert window._answer.text == "Пройдите проверку"
    FakeRun.last.happened.emit(HumanDone())
    assert window._answer.text == "Рим"
    QTest.mouseClick(start_button(window), LEFT)
    assert FakeRun.last.is_stopped
    window.close()
    assert not avatar.isVisible() and not avatar._timer.isActive()


def test_avatar_hears_news(running, monkeypatch):
    """Каждое событие решения — новость для аватара. Ждём человека — работа стоит, помог — идёт дальше."""
    seen = []
    monkeypatch.setattr(running._screens.progress, "show_work", seen.append)
    for event, expected in (
            (StageStarted(Stage.CONNECTING), [False]), (SearchStarted(), []), (StageStarted(Stage.SOLVING), [True]),
            (QuestionShown("1", "Столица?"), [True]), (ThinkingStarted(), [True]), (ThinkingDone(), [True]),
            (HumanNeeded("Проверка", HumanPlace.GOOGLE, "g"), [False]), (SearchDone(), []), (HumanDone(), [True]),
            (AnswerGiven("Столица?", ["Рим"]), [True]), (Finished(Outcome.DONE, "1. Рим"), [False])):
        seen.clear()
        FakeRun.last.happened.emit(event)
        assert seen == expected, event


@pytest.mark.parametrize("solver, expected", [
    (SolverChoice.MODEL, ["think", "think", "search", "think"]), (SolverChoice.GOOGLE, ["search"] * 4)])
def test_magnifier_is_for_search(program, solver, expected):
    """Модель считает сама — раздумье, ищет в интернете — лупа. Google ищет всегда."""
    screens, seen = program._screens, []
    screens.begin(program._avatars.load("Agent_Avatar"), is_google=solver is SolverChoice.GOOGLE)
    view = screens.progress._avatar
    for event in (StageStarted(Stage.SOLVING), QuestionShown("1", "36 × 25"), SearchStarted(), SearchDone()):
        screens.show_event(event)
        seen.append(view._action)
    screens.progress.close()
    assert seen == expected


def test_avatar_calls_human(running, monkeypatch):
    """Машет, когда нужна помощь, но не из-за вопроса, на который можно ответить в конце."""
    seen = []
    monkeypatch.setattr(running._screens.progress, "show_call", seen.append)
    for event in (HelpNeeded("Проверьте"), HumanNeeded("Проверка", HumanPlace.GOOGLE, "g"), HumanDone()):
        FakeRun.last.happened.emit(event)
    assert seen == [True, False]


def test_avatar_shows_how_it_ended(running, monkeypatch):
    seen = []
    monkeypatch.setattr(running._screens.progress, "show_done", lambda: seen.append("готово"))
    monkeypatch.setattr(running._screens.progress, "show_broken", lambda: seen.append("ошибка"))
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим"))
    assert seen == ["готово"]
    FakeRun.last.happened.emit(Finished(Outcome.FAILED))
    assert seen == ["готово", "ошибка"]


@pytest.mark.parametrize("has_avatar", [False, True])
def test_done_stays_on_screen(program, monkeypatch, has_avatar):
    """Тест завершён: окно не прячется и ждёт, пока вернутся к настройкам. Следующий тест начинается как обычно."""
    notices = []
    monkeypatch.setattr(program._tray, "notify", lambda *text: notices.append(text))
    program._settings.set_models([MODEL])
    program.show_tabs(TABS)
    click_row(lists(program._settings)[0], 0)
    if has_avatar:
        tick(program._settings._avatar)
    QTest.mouseClick(start_button(program._settings), LEFT)
    window = program._screens.progress
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим", "8 из 10"))
    assert isinstance(window, AvatarWindow) == has_avatar and len(notices) == 1
    assert window.isVisible() and window._answer.text.startswith("Тест завершён.") and not program._screens.answers.isVisible()
    program.show_tabs(None)    # Chrome закрыли: надпись всё равно на месте
    assert window.isVisible() and not program._start.isVisible()
    program.show_tabs(TABS)
    QTest.mouseClick(start_button(window), LEFT)
    assert program._settings.isVisible() and not window.isVisible() and not FakeRun.last.is_stopped
    QTest.mouseClick(start_button(program._settings), LEFT)
    QTest.mouseClick(start_button(window), LEFT)
    assert window._answer.text == "" and FakeRun.last.is_stopped


class FakeWatch:
    """Вместо ожидания балла в Chrome: ждёт, пока проверка его «сдаст» или пока попросят перестать."""

    def __init__(self):
        self.score, self.is_stopped, self.is_over = "", False, False

    async def run(self):
        while not self.score and not self.is_stopped:
            await asyncio.sleep(0.01)
        self.is_over = True
        return self.score

    def stop(self):
        self.is_stopped = True


def test_score_appears_when_human_submits(running):
    """Итог на экране, человек сдал тест сам: балл появился в том же окне, второго уведомления нет."""
    watch = FakeRun.last.score_watch = FakeWatch()
    window = running._screens.progress
    FakeRun.last.happened.emit(HelpNeeded("Проверьте вопрос 2."))
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим"))
    assert "Сдать тест" in window._answer.text and not watch.is_over
    watch.score = "8 из 10"
    assert wait_for(lambda: "Результат: 8 из 10" in window._answer.text)
    assert "Сдать тест" not in window._answer.text and "вопрос 2" in window._answer.text and len(running.notices) == 1


@pytest.mark.parametrize("leave", ["на главную", "выход"])
def test_score_is_not_waited_for_after_leaving(running, leave):
    watch = FakeRun.last.score_watch = FakeWatch()
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим"))
    if leave == "выход":
        running.stop()
        assert watch.is_over    # поток закончился до выхода из программы
    else:
        QTest.mouseClick(start_button(running._screens.progress), LEFT)
        assert running._score is None and wait_for(lambda: watch.is_over)


def test_done_in_tray_stays_in_tray(running):
    """Окно спрятали крестиком: само не выскакивает, но по уведомлению открывается."""
    window = running._screens.progress
    window.close()
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим"))
    assert len(running.notices) == 1 and not window.isVisible()
    running._tray.messageClicked.emit()
    assert window.isVisible() and window._answer.text.startswith("Тест завершён.")


def test_human_is_called(running):
    progress, tabs = running._screens.progress, running._tabs
    for event in (StageStarted(Stage.SOLVING), QuestionShown("7", "Столица?"), AnswerGiven("Столица?", ["Рим"])):
        FakeRun.last.happened.emit(event)
    progress.close()    # окно в трее: остаётся только уведомление
    FakeRun.last.happened.emit(HumanNeeded("Пройдите проверку", HumanPlace.GOOGLE, "g"))
    assert running.notices == [("Нужна ваша помощь", "Пройдите проверку")] and progress._answer.text == "Пройдите проверку"
    running._tray.messageClicked.emit()
    assert wait_for(lambda: tabs.shown == ["g"]) and not progress.isVisible()
    tabs.error = LookupError()    # вкладку закрыли: хотя бы окно с просьбой
    running._tray.messageClicked.emit()
    assert wait_for(progress.isVisible)
    FakeRun.last.happened.emit(HumanDone())
    assert progress._answer.text == "Рим" and progress._stage._text == "Этап: решение"
    progress.close()
    running._tray.messageClicked.emit()    # уже не ждут: щелчок открывает окно, а не Chrome
    assert progress.isVisible() and tabs.shown == ["g"]


@pytest.mark.parametrize("has_avatar", [False, True])
def test_human_chooses_what_to_do_with_notes(program, monkeypatch, has_avatar):
    """Конспект не прочитан: аватар зовёт, рядом со «Стоп» две кнопки. Выбрали — кнопок нет, размер окна прежний."""
    monkeypatch.setattr(program._tray, "notify", lambda *text: None)
    program._settings.set_models([MODEL])
    program.show_tabs(TABS)
    click_row(lists(program._settings)[0], 0)
    if has_avatar:
        tick(program._settings._avatar)
    QTest.mouseClick(start_button(program._settings), LEFT)
    window, called, worked = program._screens.progress, [], []
    monkeypatch.setattr(window, "show_call", called.append)
    monkeypatch.setattr(window, "show_work", worked.append)
    size, choices = window.size(), (HumanChoice.RETRY, HumanChoice.SKIP)
    FakeRun.last.happened.emit(StageStarted(Stage.PREPARING))
    for choice in choices:
        FakeRun.last.happened.emit(HumanNeeded("Конспект не прочитан", HumanPlace.NOTES, "b", choices))
        shown = sorted((button for button in window.findChildren(Win98Button) if button.isVisible()), key=lambda button: button.x())
        assert [button._text for button in shown] == ["Проверить снова", "Без конспекта", "Стоп"]
        assert all(left.geometry().right() < right.x() for left, right in zip(shown, shown[1:]))
        assert all(button.width() >= button.theme.text_width(button._text) * PIXEL for button in shown)
        QTest.mouseClick(shown[choices.index(choice)], LEFT)
        FakeRun.last.happened.emit(HumanDone())
        assert [button for button in window.findChildren(Win98Button) if button.isVisible()] == [window._stop]
    assert FakeRun.last.chosen == list(choices) and called == [True, False] * 2 and True not in worked
    assert window.size() == size and window._stop.width() > size.width() * 0.9


def test_error_stays_on_screen(running, elsewhere):
    """Ошибка видна в том же окне и в уведомлении."""
    window = running._screens.progress
    window.close()    # окно было спрятано, но об ошибке надо узнать
    FakeRun.last.happened.emit(ErrorHappened("Ollama не отвечает"))
    FakeRun.last.happened.emit(Finished(Outcome.FAILED))
    assert window.isVisible() and window._answer.text == "Тест прерван ошибкой.\nOllama не отвечает"
    assert running.notices == [("Тест прерван ошибкой", "Ollama не отвечает")]
    go_to(elsewhere)
    assert window.isVisible()
    running.show_tabs(None)
    QTest.mouseClick(start_button(window), LEFT)
    assert running._start.isVisible() and not window.isVisible()


def test_window_says_the_same_as_notice(running):
    """Что человеку проверить самому, написано и в окне, и в уведомлении."""
    FakeRun.last.happened.emit(HelpNeeded("Проверьте вопрос 2."))
    FakeRun.last.happened.emit(Finished(Outcome.DONE, "1. Рим"))
    title, text = running.notices[0]
    assert running._screens.progress._answer.text == f"{title}.\n{text}" and text.startswith("Проверьте вопрос 2.")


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


def test_progress_stays_without_focus(running, elsewhere):
    FakeRun.last.happened.emit(StageStarted(Stage.SOLVING))
    go_to(elsewhere)
    assert running._screens.progress.isVisible()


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
