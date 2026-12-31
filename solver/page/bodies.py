"""Нижняя часть описания вопроса для модели: из чего выбирать и в каком виде ответить."""
import re
from abc import ABC, abstractmethod

from ..questions import Question, QuestionType
from ..questions.date_value import date_example
from ..questions.question import InputField

_GAP_RE = re.compile(r"\.{3,}|…|_{2,}")   # пропуск в тексте: «...» или «___»
_ORDER_TASK_RE = re.compile(r"последовательн|по порядку|в порядке|хронологи|очерёдност|очередност|порядок", re.I)


def _quoted(texts: list[str]) -> str:
    return " | ".join(f"«{text}»" for text in texts)


class QuestionBody(ABC):
    """Описание для одного вида вопросов. Новый вид — новый наследник и строка в ALL_BODIES."""

    @abstractmethod
    def suits(self, question: Question) -> bool:
        """Это описание подходит вопросу."""

    @abstractmethod
    def describe(self, question: Question) -> str:
        """Текст для модели."""


class TableBody(QuestionBody):
    def suits(self, question: Question) -> bool:
        return question.type is QuestionType.GRID

    def describe(self, question: Question) -> str:
        return f"строки: {_quoted(list(question.table.rows))}\n   столбцы: {_quoted(question.table.columns)}"


class PictureOptionsBody(QuestionBody):
    """Варианты-картинки: модель видит их на снимке с номерами."""

    def suits(self, question: Question) -> bool:
        return question.is_choice and question.options_are_pictures

    def describe(self, question: Question) -> str:
        lines = [f"«{option.text}»{self._hint(option.hint)}" for option in question.options]
        return ("варианты — картинки без подписи, см. приложенный снимок: красные номера 1, 2, 3… стоят у вариантов. "
                "Ответ — values=['Картинка N']:\n   " + "\n   ".join(lines))

    @staticmethod
    def _hint(hint: str) -> str:
        if not hint:
            return ""
        return f" — {hint}" if hint.startswith("Яндекс") else f" (файл: {hint})"


class OptionsBody(QuestionBody):
    def suits(self, question: Question) -> bool:
        return question.is_choice

    def describe(self, question: Question) -> str:
        return "варианты: " + _quoted([text if len(text) <= 150 else text[:150] + "…" for text in question.option_texts])


class SliderBody(QuestionBody):
    def suits(self, question: Question) -> bool:
        return question.type is QuestionType.TEXT and question.has_slider

    def describe(self, question: Question) -> str:
        sliders = [f"{i}) «{field.label or 'ползунок'}»" + ("" if field.is_handmade else f" от {field.min:g} до {field.max:g}, шаг {field.step:g}")
                   for i, field in enumerate(question.fields, 1)]
        return "ползунок — values=[число] для каждого ползунка по порядку: " + " | ".join(sliders)


class InputBody(QuestionBody):
    """Поля ввода: отдельное поле или пропуски внутри текста."""

    def suits(self, question: Question) -> bool:
        return question.type is QuestionType.TEXT

    def describe(self, question: Question) -> str:
        has_blanks = any(re.search(r"[а-яёa-z]{2}", field.after, re.I) for field in question.fields)
        if len(question.fields) == 1:
            body = self._one_field(question, has_blanks)
        elif len(_GAP_RE.findall(question.text)) == len(question.fields):
            body, has_blanks = self._numbered_gaps(question), True
        else:
            fields = [f"{i}) {self._in_context(field, field.label)}" for i, field in enumerate(question.fields, 1)]
            body = f"полей: {len(question.fields)} — values по порядку полей: " + " | ".join(fields)
        dates = {date_example(field.kind) for field in question.fields if field.kind}
        if dates:
            body += "\n   Поле-календарь: " + "; ".join(sorted(dates))
        if has_blanks:
            body += ("\n   Это пропуски в тексте: впиши слово в такой форме (род, число, падеж), чтобы оно "
                     "грамматически подходило к словам ДО и ПОСЛЕ пропуска.")
        return body

    def _one_field(self, question: Question, has_blanks: bool) -> str:
        field = question.fields[0]
        if has_blanks:
            place = "пропуск в тексте: " + self._in_context(field, field.label or question.text)
        else:
            place = "поле для ответа" + (f" ({field.label})" if field.label else "")
        if question.has_numbered_statements:
            return place + " — впиши НОМЕРА утверждений, а не их текст; если вопрос не просит иначе — подряд: values=['135']"
        return place + " — values=['ответ']"

    @staticmethod
    def _numbered_gaps(question: Question) -> str:
        """Пропусков в тексте столько же, сколько полей: нумеруем их, чтобы модель не перепутала."""
        numbers = iter(range(1, len(question.fields) + 1))
        text = _GAP_RE.sub(lambda _: f"[{next(numbers)}]", question.text)
        return (f"полей: {len(question.fields)} — пропуски в тексте пронумерованы, values — слово для "
                f"[1], [2], … по порядку: «{text.strip(' *')}»")

    @staticmethod
    def _in_context(field: InputField, before: str) -> str:
        """Пропуск вместе с соседними словами: «…с помощью ___ идентификации…»."""
        before = before[-70:]
        if field.after and not re.fullmatch(r"[\W\d]*", field.after):
            return f"«{before} ___ {field.after}»"
        return f"«{before or '…'}»"


class ListsBody(QuestionBody):
    """Выпадающие списки: один или по списку в каждой строке."""

    def suits(self, question: Question) -> bool:
        return question.has_lists

    def describe(self, question: Question) -> str:
        items = [item.text for item in question.rows[0].choices] or question.opened_items
        rows = ""
        if question.type is QuestionType.MATCH:
            rows = "строки: " + _quoted([self._row_label(row.label, question.legend) for row in question.rows]) + "\n   "
        if question.legend and items:
            return rows + self._items_with_legend(items, question.legend)
        return rows + self._items(question, items) + self._numbers_note(question, items)

    @staticmethod
    def _row_label(label: str, legend: dict[str, str]) -> str:
        """Расшифровка номеров из той же строки таблицы — не часть подписи строки."""
        for code, meaning in legend.items():
            label = re.sub(rf"\s*{re.escape(code)}\s*[).:\-—–]\s*{re.escape(meaning[:40])}.*$", "", label)
        return label.strip()

    @staticmethod
    def _items_with_legend(items: list[str], legend: dict[str, str]) -> str:
        lines = [f"«{item}» — {legend[item]}" if item in legend else f"«{item}»" for item in items]
        return "варианты (номер — что он значит; в ответе пиши номер):\n   " + "\n   ".join(lines)

    @staticmethod
    def _items(question: Question, items: list[str]) -> str:
        body = "варианты: " + (_quoted(items) if items else "(откроются при выборе — напиши текст варианта)")
        if question.opened_items_are_partial:
            body += ("\n   (это НЕ все варианты: список с поиском, показано начало. Знаешь ответ — напиши его, "
                     "даже если здесь его нет: скрипт найдёт сам)")
        return body

    @staticmethod
    def _numbers_note(question: Question, items: list[str]) -> str:
        """В списке одни номера или буквы без расшифровки: объясняем, что они могут значить."""
        if question.legend or not items:
            return ""
        if _ORDER_TASK_RE.search(question.text) and all(re.fullmatch(r"[0-9]{1,2}", item) for item in items):
            return ("\n   (номер = место в последовательности: 1 — первое, 2 — второе…; каждому событию "
                    "строки поставь его место)")
        if all(re.fullmatch(r"[0-9]{1,2}|[А-ЯЁA-Z]", item, re.I) for item in items):
            return ("\n   (что значат номера, скрипт не нашёл — посмотри на странице: screenshot; "
                    "НЕ расставляй номера по порядку наугад)")
        return ""


class OrderBody(QuestionBody):
    def suits(self, question: Question) -> bool:
        return question.type is QuestionType.ORDER

    def describe(self, question: Question) -> str:
        return "элементы (сейчас): " + _quoted([card.text for card in question.cards])


class PairsBody(QuestionBody):
    def suits(self, question: Question) -> bool:
        return question.type is QuestionType.PAIRS

    def describe(self, question: Question) -> str:
        return f"слева: {_quoted(question.pairs.left)}\n   справа: {_quoted(question.pairs.right)}"


class CardsBody(QuestionBody):
    def suits(self, question: Question) -> bool:
        return question.type is QuestionType.MATCH_DRAG

    def describe(self, question: Question) -> str:
        return (f"элементы: {_quoted([card.text for card in question.cards])}"
                f"\n   места: {_quoted([place.text for place in question.places])}")


# Берётся первое подходящее, поэтому частные случаи стоят раньше общих
ALL_BODIES: tuple[QuestionBody, ...] = (
    TableBody(), PictureOptionsBody(), OptionsBody(), SliderBody(), InputBody(), ListsBody(), OrderBody(), PairsBody(),
    CardsBody(),
)
