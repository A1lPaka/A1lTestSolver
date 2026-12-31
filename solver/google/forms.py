"""Форма ответа: о чём просить Google для каждого вида вопроса и как понять ответ."""
import re
from abc import ABC, abstractmethod

from ..questions import Question, QuestionType
from ..questions.date_value import date_example
from ..questions.question import InputField
from ..text import _norm, clean

# «2», «2)», «2) Юпитер», «Вариант №2». «2.5» и «2, 4» — не номер варианта
_NUMBER_RE = re.compile(r"(?:вариант\w*\s*)?№?\s*(\d{1,2})(?![.,]?\d)\s*(?:(?:[).:]+|\s[—–-]\s)\s*(.*))?", re.I)
_LIST_MARK_RE = re.compile(r"^\d{1,2}\)\s*")
_DECIMAL_RE = re.compile(r"[-+−–]?\d+(?:[.,]\d+)?")
_SITE_HINT_RE = re.compile(r"(?:Внимание!\s*)?Кнопка\s*[\"«].*|Тип (?:ответа|вопроса)\s*:.*|<\s*Предыдущий.*", re.S)   # подсказки сайта возле поля
_MAX_TEXT = 200   # длиннее — это уже рассуждение, а не ответ


def numbered(title: str, texts: list[str]) -> list[str]:
    return [title, *(f"{number}) {text}" for number, text in enumerate(texts, 1))]


def pick_by_number(reply: str, texts: list[str], shown: list[str]) -> str | None:
    """Вариант по номеру или по точному тексту. shown — как варианты показаны Google. None — такого нет."""
    found = _NUMBER_RE.fullmatch(reply.strip())
    if not found:
        same = [i for i, text in enumerate(shown) if _norm(text) == _norm(reply)]
        return texts[same[0]] if len(same) == 1 else None
    index = int(found[1]) - 1
    if not 0 <= index < len(shown):
        return None
    named = _norm(found[2] or "")   # «2) Марс», а под номером 2 Юпитер: непонятно, чему верить
    if named and named != _norm(shown[index]) and named in map(_norm, shown):
        return None
    return texts[index]


class AnswerForm(ABC):
    """Новый вид вопроса — новый наследник и строка в forms_list.py."""

    types: tuple[QuestionType, ...] = ()

    def obstacle(self, question: Question) -> str:
        """Почему об этом вопросе нельзя спросить: не видно вариантов. Пусто — можно."""
        return ""

    @abstractmethod
    def parts(self, question: Question) -> list[str]:
        """Строки запроса после текста вопроса: варианты, поля."""

    @abstractmethod
    def instruction(self, question: Question) -> str:
        """Что написать после «ОТВЕТ: »."""

    @abstractmethod
    def values(self, question: Question, reply: str) -> list[str] | None:
        """Ответ в том виде, в каком его ждёт AnswerWriter. None — ответ не по форме или такого варианта нет."""


class ChoiceForm(AnswerForm):
    """Общее для выбора: варианты под номерами. Номер надёжнее текста: в тексте Google меняет слова."""

    def parts(self, question: Question) -> list[str]:
        return numbered("Варианты:", self._shown_texts(question))

    @staticmethod
    def _shown_texts(question: Question) -> list[str]:
        """У варианта с легендой («1» — «18 лет») показываем расшифровку."""
        return [question.legend.get(text, text) for text in question.option_texts]

    def _option(self, question: Question, reply: str) -> str | None:
        return pick_by_number(reply, question.option_texts, self._shown_texts(question))


class SingleForm(ChoiceForm):
    types = (QuestionType.SINGLE,)

    def instruction(self, question: Question) -> str:
        return "номер одного верного варианта, например «ОТВЕТ: 2»"

    def values(self, question: Question, reply: str) -> list[str] | None:
        option = self._option(question, reply)
        return None if option is None else [option]


class MultiForm(ChoiceForm):
    types = (QuestionType.MULTI,)

    def instruction(self, question: Question) -> str:
        count = f" (их ровно {question.required_count})" if question.required_count else ""
        return f"номера всех верных вариантов через запятую{count}, например «ОТВЕТ: 1, 3»"

    def values(self, question: Question, reply: str) -> list[str] | None:
        options = [self._option(question, part) for part in re.split(r"[,;|]|\s+и\s+", reply) if part.strip()]
        if not options or None in options or len(set(options)) < len(options):
            return None
        if question.required_count and len(options) != question.required_count:
            return None
        return options


class TextForm(AnswerForm):
    """Поля ввода, пропуски в тексте и ползунки."""

    types = (QuestionType.TEXT,)

    def parts(self, question: Question) -> list[str]:
        if len(question.fields) == 1:
            field = question.fields[0]
            has_place = _SITE_HINT_RE.sub("", field.after).strip() and not field.is_slider or field.label and field.label not in question.text
            return [f"Поле: {self._place(field.label, field.after)}"] if has_place else []
        return numbered("Поля для ответа по порядку:",
                        [self._place(self._before(field), field.after) for field in question.fields])

    @staticmethod
    def _place(before: str, after: str) -> str:
        """Поле вместе с соседними словами: «Обычный год длится ___ дней»."""
        return f"{before} ___ {_SITE_HINT_RE.sub('', after)[:100]}".strip()

    @staticmethod
    def _before(field: InputField) -> str:
        """Подпись поля бывает короткой или обрезанной, а Google нужно всё условие."""
        if not field.before or field.label and field.label.strip("… ") in field.before:
            return field.before or field.label
        return f"{field.before} ({field.label})" if field.label else field.before

    def instruction(self, question: Question) -> str:
        if question.has_numbered_statements:
            return "только номера нужных утверждений в том виде, как просит вопрос; если не сказано — подряд, например «135»"
        kinds = [self._kind(field) for field in question.fields]
        if len(kinds) == 1:
            return f"{kinds[0]}, больше ничего"
        kind = "для каждого — " + kinds[0] if len(set(kinds)) == 1 else "; ".join(
            f"{number}) {kind}" for number, kind in enumerate(kinds, 1))
        return (f"ответы для всех {len(kinds)} полей по порядку через « | », без номеров, "
                f"например «ОТВЕТ: первый | второй» ({kind})")

    @staticmethod
    def _kind(field: InputField) -> str:
        if field.kind:
            return date_example(field.kind)
        if field.is_handmade:
            return "одно число"
        if field.is_slider:
            return f"одно число от {field.min:g} до {field.max:g} с шагом {field.step:g}"
        return "само слово (в нужной форме) или число"

    def values(self, question: Question, reply: str) -> list[str] | None:
        parts = [reply] if len(question.fields) == 1 else reply.split("|")
        values = [clean(_LIST_MARK_RE.sub("", part.strip()) if len(parts) > 1 else part) for part in parts]
        if len(values) != len(question.fields):
            return None
        is_fine = all(value and len(value) <= _MAX_TEXT and (not field.is_slider or self._fits(field, value))
                      for field, value in zip(question.fields, values))
        return values if is_fine else None

    @staticmethod
    def _fits(field: InputField, value: str) -> bool:
        """Число за краем ползунка нельзя подвинуть к краю: это была бы догадка."""
        if not _DECIMAL_RE.fullmatch(value):
            return False
        return field.is_handmade or field.min <= float(re.sub("[−–]", "-", value).replace(",", ".")) <= field.max
