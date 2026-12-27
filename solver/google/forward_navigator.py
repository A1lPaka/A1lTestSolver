"""Кнопки перехода для решателя Google."""
import logging
import re
import time

from ..page import PageButton, PageSnapshot
from ..page_phrases import DONE_RE, NOT_CONTINUE_RE
from ..session.navigator import Navigator

_SURE_AFTER = 2.0   # сек: столько вопрос должен выглядеть отвеченным, чтобы в это поверить


class ForwardNavigator(Navigator):
    """Назад не ходит и тест не сдаёт. Обычный Navigator в конце мог нажать «Вернуться» или «Сохранить» (на сайте ЕГЭ она
    сдаёт работу), приняв их за продолжение. «Сохранить» нажимается, только если по счётчику вопросы ещё есть."""

    _foreign_since: dict[str, float] = {}   # номер вопроса → с какого времени он «отвечен» без программы

    never_continue = re.compile(rf"{NOT_CONTINUE_RE.pattern}|^\s*(?:вернуться|назад|пауза|приостановить|отложить|pause)\b", re.I)
    maybe_final = re.compile(rf"{DONE_RE.pattern}|^\s*(?:сохранить|записать|save)\b", re.I)

    def _may_press(self, snapshot: PageSnapshot, button: PageButton) -> bool:
        """Новый вопрос сразу «отвечен», хотя программа на него не отвечала. Чаще всего это надпись от прошлого вопроса,
        которую сайт не успел убрать: ждём. Не исчезла — на него и правда ответили раньше."""
        foreign = {question.site_number for question in snapshot.questions if self._book.is_foreign(question)}
        self._foreign_since = {number: self._foreign_since.get(number, time.perf_counter()) for number in foreign}
        if any(time.perf_counter() - since < _SURE_AFTER for since in self._foreign_since.values()):
            return False
        if foreign:
            logging.info("Вопрос %s уже отвечен до программы, оставляю как есть.", ", ".join(sorted(foreign)))
        return super()._may_press(snapshot, button)
