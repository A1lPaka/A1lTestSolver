"""Что отправить режиму ИИ: только вопрос и варианты, без личных данных."""
import re

from ..privacy import PrivacyFilter
from ..questions import Question, QuestionType, without_site_number

_PAIRS_FORM = "пары «левое → правое» для всех элементов слева, через « | »"
_ANSWER_FORMS = {
    QuestionType.SINGLE: "точный текст верного варианта",
    QuestionType.MULTI: "точные тексты всех верных вариантов через « | »",
    QuestionType.TEXT: "только сам ответ (слово, число или фраза)",
    QuestionType.SELECT: "точный текст верного пункта",
    QuestionType.ORDER: "все элементы в правильном порядке через « | »",
}   # остальные виды — пары


class AiPrompt:
    """Собирает запрос по одному вопросу."""

    def __init__(self, max_chars: int, private_words: list[str]) -> None:
        """private_words — имя и школа из настроек: их не должно быть в запросе."""
        self._max_chars = max_chars
        self._privacy = PrivacyFilter(private_words)

    def build(self, question: Question, title_line: str = "") -> str:
        """Пустая строка — спрашивать не о чем. title_line — название теста: без него «переселенцы и варвары» — кто угодно."""
        text = without_site_number(question.text.lstrip("…")).strip()
        parts = self._parts(question)
        if not re.search(r"[^\W\d_]{2}", text) or (question.type is not QuestionType.TEXT and not parts):
            return ""
        if len(text) > self._max_chars:   # лишнее (шапка сайта) стоит в начале
            text = text[-self._max_chars:].split(" ", 1)[-1]
        count = f" Верных вариантов ровно {question.required_count}." if question.required_count else ""
        form = _ANSWER_FORMS.get(question.type, _PAIRS_FORM)
        return self._privacy.clean("\n".join([
            f"Вопрос теста: {text}{count}", *parts, *([title_line] if title_line else []),
            f"Первой строкой напиши «ОТВЕТ: » и {form}. Второй строкой — одно короткое предложение, почему."]))

    @staticmethod
    def _parts(question: Question) -> list[str]:
        """Варианты, а у сопоставления — что с чем соединять."""
        def listing(title: str, texts: list[str]) -> list[str]:
            texts = [question.legend.get(text, text) for text in texts if text]
            return [title, *(f"- {text}" for text in texts)] if texts else []

        if question.is_choice:
            return listing("Варианты:", question.option_texts)
        if question.type is QuestionType.TEXT:
            return listing("Поля для ответа:", [item.label for item in question.fields if len(question.fields) > 1])
        if question.type is QuestionType.ORDER:
            return listing("Элементы:", [card.text for card in question.cards])
        left, right = {
            QuestionType.PAIRS: (question.pairs.left, question.pairs.right),
            QuestionType.GRID: (list(question.table.rows), question.table.columns),
            QuestionType.MATCH_DRAG: ([card.text for card in question.cards], [place.text for place in question.places]),
        }.get(question.type) or (question.row_labels, AiPrompt._list_items(question))
        if not right:
            return []   # пункты списка неизвестны
        if question.type is QuestionType.SELECT:
            return listing("Варианты:", right)
        return listing("Слева:", left) + listing("Справа:", right)

    @staticmethod
    def _list_items(question: Question) -> list[str]:
        return [item.text for row in question.rows[:1] for item in row.choices] or question.opened_items
