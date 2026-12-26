"""Кнопки перехода для решателя Google."""
import re

from ..page_phrases import NOT_CONTINUE_RE
from ..session.navigator import Navigator


class ForwardNavigator(Navigator):
    """Назад не ходит. Обычный Navigator в конце теста мог нажать «Вернуться», приняв её за продолжение."""

    never_continue = re.compile(rf"{NOT_CONTINUE_RE.pattern}|^\s*(?:вернуться|назад)\b", re.I)
