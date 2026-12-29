"""Ритм аватара, пока агент работает. Сам ничего не рисует, только говорит, что показать: лупу или раздумье.

Google ищет всё время, поэтому там раздумье бывает, когда долго ничего не происходит. Модель думает всё время,
а лупу достаёт, только пока и правда ищет в интернете.
"""
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

QUIET_MS = 2000        # столько ничего не происходит — пора задуматься
MIN_THINK_MS = 3000    # раз уж задумался, думает не меньше: иначе рука дёргалась бы вверх и сразу вниз


class GoogleRhythm(QObject):
    """Лупа, а после двух секунд тишины раздумье."""

    def __init__(self, parent: QObject, show_action: Callable[[str, bool], None]) -> None:
        super().__init__(parent)
        self._show_action = show_action
        self._is_working = False
        self._is_thinking = False
        self._has_news = False    # что-то произошло, пока он ещё не додумал положенное время
        self._quiet = QTimer(self, singleShot=True, interval=QUIET_MS)
        self._quiet.timeout.connect(self._think)
        self._min_think = QTimer(self, singleShot=True, interval=MIN_THINK_MS)
        self._min_think.timeout.connect(self._finish_thinking)

    def hear_news(self) -> None:
        """Работа идёт, и что-то произошло: новый вопрос, найденное в интернете, ответ. Тишина считается заново."""
        if not self._is_working:
            self._is_working = True
            self._show_action("search", True)
        if not self._is_thinking:
            self._quiet.start()
            return
        self._has_news = True
        if not self._min_think.isActive():
            self._finish_thinking()

    def set_searching(self, is_on: bool) -> None:
        """Google ищет всё время, пока решает: нового здесь ничего."""

    def stop(self) -> None:
        """Работа кончилась или ждёт человека."""
        self._quiet.stop()
        self._min_think.stop()
        for action, is_shown in (("think", self._is_thinking), ("search", self._is_working)):
            if is_shown:
                self._show_action(action, False)
        self._is_working = self._is_thinking = False

    def _think(self) -> None:
        self._is_thinking = True
        self._has_news = False
        self._min_think.start()
        self._show_action("think", True)

    def _finish_thinking(self) -> None:
        """Новостей не было — думает дальше, до первой."""
        if self._has_news:
            self._is_thinking = False
            self._show_action("think", False)
            self._quiet.start()


class ModelRhythm:
    """Раздумье, а во время настоящего поиска лупа. Задачи модель считает сама, и лупы там быть не должно."""

    def __init__(self, show_action: Callable[[str, bool], None]) -> None:
        self._show_action = show_action
        self._is_searching = False
        self._shown = ""    # что показывает сейчас; пусто — работа стоит

    def hear_news(self) -> None:
        self._show("search" if self._is_searching else "think")

    def set_searching(self, is_on: bool) -> None:
        """Помнится и пока работа стоит. Сама лупа появится или исчезнет со следующей новостью."""
        self._is_searching = is_on

    def stop(self) -> None:
        self._show("")

    def _show(self, action: str) -> None:
        if action == self._shown:
            return
        old, self._shown = self._shown, action
        if old:
            self._show_action(old, False)
        if action:
            self._show_action(action, True)
