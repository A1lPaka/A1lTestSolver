"""Программу запустили ещё раз: новая копия закрывает прежнюю, а если там идёт тест, сначала спрашивает."""
import ctypes

from PySide6.QtCore import QEventLoop

from app.single_copy import Reply, Request, SingleCopy
from ui.question_window import QuestionWindow
from ui.theme import Win98Theme

LEAVE_MS = 15_000     # прежняя закрывается за секунду-другую
STOP_MS = 60_000      # а с тестом дольше: выгружает модель из видеокарты
_ANY_PROGRAM = -1

QUESTION = "Сейчас идёт тест. Остановить его и открыть программу заново?"
NOT_CLOSED = "Прежняя программа не закрывается. Завершите её в Диспетчере задач (она называется Python) и запустите эту ещё раз."


class SecondStart:
    def __init__(self, copy: SingleCopy, theme: Win98Theme) -> None:
        self._copy = copy
        self._theme = theme

    def is_place_free(self) -> bool:
        """Освобождает место, если оно занято. False — открываться не нужно."""
        if self._copy.take():
            return True
        # Windows не даёт программе вылезти вперёд самой: разрешение передаёт та, которую только что запустили
        ctypes.windll.user32.AllowSetForegroundWindow(_ANY_PROGRAM)
        wait_ms = LEAVE_MS
        if self._copy.ask(Request.LEAVE) is Reply.BUSY:
            is_agreed = self._ask_human(QUESTION, "Остановить", "Не надо")
            if self._copy.ask(Request.STOP_TEST if is_agreed else Request.SHOW) is Reply.DONE and not is_agreed:
                return False
            wait_ms = STOP_MS
        if self._copy.take(wait_ms):
            return True
        self._ask_human(NOT_CLOSED, "Понятно")
        return False

    def _ask_human(self, text: str, yes: str, no: str = "") -> bool:
        """Показывает окошко и ждёт, пока нажмут кнопку."""
        window, waiting, answers = QuestionWindow(self._theme, text, yes, no), QEventLoop(), []
        window.answered.connect(answers.append)
        window.answered.connect(waiting.quit)
        window.bring_to_front()
        waiting.exec()
        window.close()
        return answers[0]
