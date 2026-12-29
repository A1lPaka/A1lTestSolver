"""Второй запуск программы: прежняя копия уступает место, а посреди теста новая сначала спрашивает."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import gc
import subprocess
import sys
import uuid

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import second_start
from app.second_start import SecondStart
from app.single_copy import Reply, SingleCopy
from qt_wait import wait_for
from solver.run.settings import PROJECT_DIR
from ui.question_window import QuestionWindow
from ui.theme import Win98Theme
from ui.widgets import Win98Button

# Прежняя программа в отдельном процессе, как в жизни. Печатает, о чём её попросили
OLD = """
import sys
from PySide6.QtCore import QCoreApplication, QTimer
from app.single_copy import SingleCopy
application, copy = QCoreApplication([]), SingleCopy(lambda: sys.argv[2] == "busy", sys.argv[1])
assert copy.take()
copy.leave_asked.connect(lambda: (print("leave", flush=True), QTimer.singleShot(300, application.quit)))
copy.show_asked.connect(lambda: print("show", flush=True))
print("ready", flush=True)
QTimer.singleShot(30000, application.quit)
application.exec()
copy.release()
"""


ASK = """
import sys
from app.single_copy import Request, SingleCopy
print(SingleCopy(name=sys.argv[1]).ask(Request.LEAVE).value)
"""


@pytest.fixture(scope="module")
def application():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def start_old():
    """Запускает прежнюю копию. Возвращает её процесс и имя, чтобы не задеть настоящую программу."""
    started = []

    def start(state):
        name = f"A1l-test-{uuid.uuid4().hex}"
        process = subprocess.Popen([sys.executable, "-c", OLD, name, state], cwd=PROJECT_DIR, stdout=subprocess.PIPE, text=True)
        started.append(process)
        assert process.stdout.readline().strip() == "ready"
        return process, name

    yield start
    for process in started:
        process.kill()
        process.communicate()


def press(name):
    """Нажмёт кнопку, как только появится вопрос."""
    def look():
        for window in QApplication.topLevelWidgets():
            if isinstance(window, QuestionWindow) and window.isVisible():
                seen.append(window._text.text)
                button = next(button for button in window.findChildren(Win98Button) if button._text == name)
                timer.stop()
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                return
    seen, timer = [], QTimer(interval=50)
    timer.timeout.connect(look)
    timer.start()
    seen.append(timer)
    return seen


def test_first_start_is_free(application):
    copy = SingleCopy(name=f"A1l-test-{uuid.uuid4().hex}")
    assert SecondStart(copy, Win98Theme()).is_place_free()
    copy.release()


def test_idle_program_is_replaced_silently(application, start_old):
    process, name = start_old("idle")
    copy = SingleCopy(name=name)
    assert SecondStart(copy, Win98Theme()).is_place_free()    # вопроса не было: никто бы на него не ответил
    assert process.wait(5) == 0 and process.stdout.read().split() == ["leave"]
    copy.release()


def test_running_test_is_stopped_only_if_human_agrees(application, start_old):
    process, name = start_old("busy")
    copy, seen = SingleCopy(name=name), press("Не надо")
    assert not SecondStart(copy, Win98Theme()).is_place_free()
    assert "идёт тест" in seen[1] and process.poll() is None    # тест продолжается
    seen = press("Остановить")
    assert SecondStart(copy, Win98Theme()).is_place_free()
    assert process.wait(5) == 0 and process.stdout.read().split() == ["show", "leave"]
    copy.release()


def test_crashed_program_does_not_hold_place(application, start_old):
    process, name = start_old("busy")
    process.kill()
    process.wait()
    copy = SingleCopy(name=name)
    assert SecondStart(copy, Win98Theme()).is_place_free()
    copy.release()


def test_hung_program_is_reported(application, monkeypatch):
    """Прежняя держит замок, но не отвечает: новая не открывается второй и говорит, что делать."""
    monkeypatch.setattr(second_start, "LEAVE_MS", 200)
    name = f"A1l-test-{uuid.uuid4().hex}"
    old = SingleCopy(name=name)
    assert old._lock.tryLock(0)
    monkeypatch.setattr(SingleCopy, "ask", lambda self, request: Reply.SILENCE)
    seen = press("Понятно")
    assert not SecondStart(SingleCopy(name=name), Win98Theme()).is_place_free() and "Диспетчере задач" in seen[1]
    old.release()


def test_answers_while_program_works(application):
    """Ответ зависит от того, идёт ли тест прямо сейчас."""
    busy, name = [True], f"A1l-test-{uuid.uuid4().hex}"
    copy = SingleCopy(lambda: busy[0], name)
    left = []
    copy.leave_asked.connect(lambda: left.append(1))
    assert copy.take()
    for is_busy, reply in ((True, Reply.BUSY), (False, Reply.DONE)):
        busy[0] = is_busy
        asking = subprocess.Popen([sys.executable, "-c", ASK, name], cwd=PROJECT_DIR, stdout=subprocess.PIPE, text=True)
        assert wait_for(lambda: asking.poll() is not None, 10) and asking.communicate()[0].strip() == reply.value
    assert left == [1]
    copy.release()
    del copy
    gc.collect()
    QTest.qWait(200)    # раньше программа падала здесь: соединение удалялось дважды
