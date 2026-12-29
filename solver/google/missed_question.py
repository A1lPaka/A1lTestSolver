"""Вопросы, которых чтение страницы не заметило: самодельная ручка, поле с датой."""
import re

from ..page import PageSnapshot, TestPage
from ..questions import Question
from ..text import _norm

_PAGE_JS = """() => {
  const SITE = 'header,nav,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[role=search]';
  const FIELD = 'input:not([type=hidden]):not([type=button]):not([type=submit]):not([type=search]),select,textarea,'
    + '[contenteditable=true],[role=slider],[role=listbox]';
  const seen = selector => [...document.querySelectorAll(selector)].filter(
    e => !e.disabled && !e.closest(SITE) && e.getBoundingClientRect().height > 1);
  return {text: document.body ? document.body.innerText : '', hasFields: seen(FIELD).length > 0,
    cards: seen('[draggable=true]').map(e => e.innerText || '')};
}"""
# «11. …», «Задание 11. …», «Вопрос №11: …». Слово перед номером важно: «Задание 2» бывает разделом с вопросами «1.», «2.»
_NUMBER = r"(?:(вопрос|задание|задача)\s*№?\s*(?=\d{1,3}[.):])|(?=\d{1,3}[.)]))(\d{1,3})[.):]\s"
_NUMBERED_LINE_RE = re.compile(rf"^\s*{_NUMBER}+(\S.{{8,}})$", re.M | re.I)
_NUMBER_RE = re.compile(rf"^\W*{_NUMBER}", re.I)
_TAIL = 25   # знаков: по концу строки узнаём вопрос, даже если его начало обрезано
UNKNOWN = "без номера"


class MissedQuestion:
    """Уйти со страницы, не заметив вопрос, хуже, чем лишний раз позвать человека."""

    def __init__(self, tab: TestPage) -> None:
        self._tab = tab

    async def find(self, snapshot: PageSnapshot, answered: list[str], values: list[str]) -> str:
        """Номер незамеченного вопроса, UNKNOWN или ''. answered — тексты вопросов, на которые уже ответили,
        values — сами ответы: разложенные по местам карточки остаются на странице и новым вопросом не считаются."""
        placed = _norm(" ".join(values))
        frames = [self._tab.live_test_frame] if self._tab.live_test_frame else self._tab.frames()
        for page in await self._tab.run_in_frames(frames, _PAGE_JS):
            if not page:
                continue
            number = self._next_number(page["text"], snapshot.questions, answered)
            if number:
                return number
            has_new_cards = any(_norm(card) not in placed for card in page["cards"])
            if (page["hasFields"] or has_new_cards) and not snapshot.questions:
                return UNKNOWN
        return ""

    @classmethod
    def _next_number(cls, page_text: str, questions: list[Question], answered: list[str]) -> str:
        """На странице есть «3. …», а программа знает только первый и второй."""
        known: dict[str, set[int]] = {}   # слово перед номером («», «задание») → номера
        for text in [*answered, *(question.text for question in questions)]:
            if found := _NUMBER_RE.match(text):
                known.setdefault((found[1] or "").lower(), set()).add(int(found[2]))
        if not known:
            return ""   # сайт вопросы не нумерует, и строка с номером может быть чем угодно
        texts = _norm(" ".join(part for question in questions for part in cls._own_texts(question)))
        for number, word, line in sorted((int(number), word.lower(), line) for word, number, line in _NUMBERED_LINE_RE.findall(page_text)):
            numbers = known.get(word, set())
            if not numbers or number in numbers or number > max(numbers) + 1:
                continue
            if _norm(line)[-_TAIL:] not in texts:
                return str(number)
            numbers.add(number)
        return ""

    @staticmethod
    def _own_texts(question: Question) -> list[str]:
        """Без текста после поля: там уже начинается следующий вопрос."""
        return [question.text, *question.option_texts, *question.row_labels, *(field.label for field in question.fields),
                *(card.text for card in question.cards), *(place.text for place in question.places),
                *question.pairs.left, *question.pairs.right, *question.table.rows]
