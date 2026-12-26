"""Формы ответа, где что-то с чем-то соединяют или расставляют: списки, таблицы, пары, перетаскивание, порядок."""
import re
from string import ascii_uppercase

from ..questions import Question, QuestionType, is_pair
from ..questions.question import Row
from ..text import clean
from .forms import AnswerForm, numbered, pick_by_number

_LINK_RE = re.compile(r"\s*([A-ZА-Я]|\d{1,2})\s*[).]?\s*(?:→|⟶|->|=>|[-—–:=])\s*([A-ZА-Я]|\d{1,2})\s*[).]?\s*", re.I)
_LOOKALIKE = str.maketrans("АВСЕНКМОРТХ", "ABCEHKMOPTX")   # русские буквы, которые не отличить от латинских
_ORDER_TASK_RE = re.compile(r"последовательн|по порядку|в порядке|хронологи|очерёдност|очередност|порядок", re.I)
_CODE_RE = re.compile(r"\d{1,2}|[А-ЯЁA-Z]", re.I)
_ALL_SHOWN = 20   # столько пунктов читается из самодельного списка: ровно столько — значит, могли увидеть не все


def _numbers(count: int) -> list[str]:
    return [str(number) for number in range(1, count + 1)]


def _lettered(title: str, texts: list[str]) -> list[str]:
    return [title, *(f"{letter}) {text}" for letter, text in zip(ascii_uppercase, texts))]


def _links(reply: str, left: list[str], right: list[str]) -> dict[int, int] | None:
    """«A → 2, B → 1» → {0: 1, 1: 0}. None — не по форме, нет такого номера или у левого два ответа."""
    links: dict[int, int] = {}
    for part in re.split(r"[,;|]", reply.strip(" ,;|")):
        found = _LINK_RE.fullmatch(part)
        if not found:
            return None
        first, second = (label.upper().translate(_LOOKALIKE) for label in found.groups())
        if first not in left or second not in right or left.index(first) in links:
            return None
        links[left.index(first)] = right.index(second)
    return links


def _as_pairs(links: dict[int, int], left: list[str], right: list[str]) -> list[str]:
    return [f"{left[first]} → {right[second]}" for first, second in sorted(links.items())]


class ListForm(AnswerForm):
    """Один выпадающий список. Если видны не все пункты (список с поиском), просим сам ответ словами."""

    types = (QuestionType.SELECT,)

    @staticmethod
    def items(question: Question, row: Row) -> list[str]:
        return [item.text for item in row.choices] or question.opened_items

    @staticmethod
    def is_partial(question: Question, row: Row) -> bool:
        return not row.choices and (question.opened_items_are_partial or len(question.opened_items) >= _ALL_SHOWN)

    def obstacle(self, question: Question) -> str:
        return "" if self.items(question, question.rows[0]) else "Не вижу, что внутри выпадающего списка."

    def parts(self, question: Question) -> list[str]:
        if self.is_partial(question, question.rows[0]):
            return []
        return numbered("Варианты:", self._shown(question))

    def _shown(self, question: Question) -> list[str]:
        return [question.legend.get(text, text) for text in self.items(question, question.rows[0])]

    def instruction(self, question: Question) -> str:
        if self.is_partial(question, question.rows[0]):
            return "сам ответ в именительном падеже, больше ничего"
        return "номер одного верного варианта, например «ОТВЕТ: 2»"

    def values(self, question: Question, reply: str) -> list[str] | None:
        if self.is_partial(question, question.rows[0]):
            answer = clean(reply)
            return [answer] if 0 < len(answer) <= 100 else None
        item = pick_by_number(reply, self.items(question, question.rows[0]), self._shown(question))
        return None if item is None else [item]


class RowListsForm(ListForm):
    """Выпадающий список в каждой строке. Пункты бывают общие или у каждой строки свои."""

    types = (QuestionType.MATCH,)

    def obstacle(self, question: Question) -> str:
        if any(not self.items(question, row) or self.is_partial(question, row) for row in question.rows):
            return "Не вижу всех пунктов выпадающих списков."
        codes = self.items(question, question.rows[0])
        if question.legend or _ORDER_TASK_RE.search(question.text) or not all(map(_CODE_RE.fullmatch, codes)):
            return ""
        is_explained = all(re.search(rf"(?<!\w){re.escape(code)}\s*[).:—–]", question.text) for code in codes)
        return "" if is_explained else "В списках одни номера или буквы, а что они значат, не вижу."

    def _is_common(self, question: Question) -> bool:
        return all(self.items(question, row) == self.items(question, question.rows[0]) for row in question.rows)

    def parts(self, question: Question) -> list[str]:
        labels = [self._label(row) for row in question.rows]
        if self._is_common(question):
            note = [_PLACES_NOTE] if self._is_order(question) else []
            return [*numbered("Строки:", labels), *numbered("Варианты:", self._shown(question)), *note]
        return numbered("Строки, у каждой свои варианты:", [
            f"{label}: " + "; ".join(f"{i} — {text}" for i, text in enumerate(self.items(question, row), 1))
            for label, row in zip(labels, question.rows)])

    @staticmethod
    def _label(row: Row) -> str:
        """Когда на странице несколько вопросов со списками, подпись строки — это целый вопрос, и он обрезан."""
        if row.label.endswith("…") and row.before:
            return row.before
        return row.label or row.before or "(без подписи)"

    def _is_order(self, question: Question) -> bool:
        items = self.items(question, question.rows[0])
        return not question.legend and items == _numbers(len(items)) and bool(_ORDER_TASK_RE.search(question.text))

    def instruction(self, question: Question) -> str:
        return (f"для каждой из {len(question.rows)} строк номер варианта в виде «строка → вариант» через запятую, "
                "например «ОТВЕТ: 1 → 3, 2 → 1»")

    def values(self, question: Question, reply: str) -> list[str] | None:
        items = [self.items(question, row) for row in question.rows]
        links = _links(reply, _numbers(len(question.rows)), _numbers(max(map(len, items))))
        if links is None or len(links) < len(items) or any(second >= len(items[first]) for first, second in links.items()):
            return None
        chosen = [items[first][second] for first, second in sorted(links.items())]
        # подписи строк бывают одинаковыми или пустыми, поэтому передаём по порядку строк
        return _as_pairs(links, question.row_labels, items[0]) if any(map(is_pair, chosen)) and self._is_common(question) else chosen


_PLACES_NOTE = "Номер варианта — место строки в последовательности: 1 — первое, 2 — второе."


class TableForm(AnswerForm):
    """Таблица: в каждой строке один столбец."""

    types = (QuestionType.GRID,)

    def parts(self, question: Question) -> list[str]:
        return [*numbered("Строки таблицы:", list(question.table.rows)), *numbered("Столбцы:", question.table.columns)]

    def instruction(self, question: Question) -> str:
        return (f"для каждой из {len(question.table.rows)} строк номер одного столбца в виде «строка → столбец» "
                "через запятую, например «ОТВЕТ: 1 → 3, 2 → 1»")

    def values(self, question: Question, reply: str) -> list[str] | None:
        rows, columns = list(question.table.rows), question.table.columns
        links = _links(reply, _numbers(len(rows)), _numbers(len(columns)))
        return _as_pairs(links, rows, columns) if links and len(links) == len(rows) else None


class PairsForm(AnswerForm):
    """Соединить пары кликами."""

    types = (QuestionType.PAIRS,)

    def obstacle(self, question: Question) -> str:
        return "Слишком много пар." if len(question.pairs.left) > len(ascii_uppercase) else ""

    def parts(self, question: Question) -> list[str]:
        return [*_lettered("Слева:", question.pairs.left), *numbered("Справа:", question.pairs.right)]

    def instruction(self, question: Question) -> str:
        return "пару для каждой буквы через запятую, например «ОТВЕТ: A → 2, B → 1»"

    def values(self, question: Question, reply: str) -> list[str] | None:
        left, right = question.pairs.left, question.pairs.right
        links = _links(reply, list(ascii_uppercase[:len(left)]), _numbers(len(right)))
        if not links or len(links) < len(left):
            return None
        is_repeated = len(set(links.values())) < len(links)
        return None if is_repeated and len(left) <= len(right) else _as_pairs(links, left, right)


_EXTRA = "0"   # вместо места у лишней карточки
_CARDS_EXAMPLE = "ОТВЕТ: A → 2, B → 0, C → 1"


class CardsForm(AnswerForm):
    """Перетащить карточки на места: пары, корзины, слова в пропуски."""

    types = (QuestionType.MATCH_DRAG,)

    def obstacle(self, question: Question) -> str:
        if question.picture.holds_codes:
            return "Что значат буквы на карточках, видно только на картинке."
        cards = [card.text for card in question.cards]
        if len(cards) > len(ascii_uppercase) or not all(cards) or not question.places:
            return "Не могу разобрать карточки в этом вопросе."
        return ""

    def parts(self, question: Question) -> list[str]:
        cards = _lettered("Карточки:", [card.text for card in question.cards])
        return [*cards, *numbered("Места:", [place.text for place in question.places])]

    def instruction(self, question: Question) -> str:
        kind = "в каждый пропуск одна карточка" if question.has_gaps else "на одном месте может быть несколько карточек"
        return (f"место для каждой из {len(question.cards)} карточек в виде «карточка → место» через запятую, {kind}, "
                f"у лишней карточки место 0, например «{_CARDS_EXAMPLE}»")

    def values(self, question: Question, reply: str) -> list[str] | None:
        cards, places = [card.text for card in question.cards], [place.text for place in question.places]
        links = _links(reply, list(ascii_uppercase[:len(cards)]), [*_numbers(len(places)), _EXTRA])
        if not links or len(links) < len(cards):   # о карточке промолчали — это не значит, что она лишняя
            return None
        placed = {card: place for card, place in links.items() if place < len(places)}
        is_one_each = len(set(placed.values())) == len(placed)
        has_empty = len(set(placed.values())) < len(places)
        if question.has_gaps and (has_empty or not is_one_each):
            return None
        # лишние карточки бывают, только когда на каждом месте лежит ровно по одной
        if not placed or len(placed) < len(cards) and (has_empty or not is_one_each):
            return None
        return _as_pairs(placed, cards, places)


class OrderForm(AnswerForm):
    """Расставить по порядку."""

    types = (QuestionType.ORDER,)

    def parts(self, question: Question) -> list[str]:
        return numbered("Элементы:", [card.text for card in question.cards])

    def instruction(self, question: Question) -> str:
        return (f"номера всех {len(question.cards)} элементов в правильном порядке через запятую, "
                "например «ОТВЕТ: 3, 1, 2»")

    def values(self, question: Question, reply: str) -> list[str] | None:
        numbers = re.split(r"\s*(?:[,;]|→|->|\s)\s*", reply.strip())
        if sorted(numbers) != sorted(_numbers(len(question.cards))):
            return None
        return [question.cards[int(number) - 1].text for number in numbers]
