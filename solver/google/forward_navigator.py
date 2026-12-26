"""Кнопки перехода для решателя Google."""
import re

from ..page_phrases import DONE_RE, NOT_CONTINUE_RE
from ..session.navigator import Navigator


class ForwardNavigator(Navigator):
    """Назад не ходит и тест не сдаёт. Обычный Navigator в конце мог нажать «Вернуться» или «Сохранить» (на сайте ЕГЭ она
    сдаёт работу), приняв их за продолжение. «Сохранить» нажимается, только если по счётчику вопросы ещё есть."""

    never_continue = re.compile(rf"{NOT_CONTINUE_RE.pattern}|^\s*(?:вернуться|назад|пауза|приостановить|отложить|pause)\b", re.I)
    maybe_final = re.compile(rf"{DONE_RE.pattern}|^\s*(?:сохранить|записать|save)\b", re.I)
