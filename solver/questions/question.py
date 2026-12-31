"""Вопрос теста и его части. Здесь только данные: что нашлось на странице."""
import re
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any, Self

from ..text import _norm

# Номер вопроса с сайта: «3.», «17 вопрос», «Вопрос 3.», «Задание №3:» — не часть условия
_SITE_NUMBER_RE = re.compile(r"^\W*(?:(?:вопрос|задани[ея]|задача)\s*(?:[№#]\s*)?\d{1,3}(?!\d)\s*[.):]?\s*"
                             r"|\d{1,3}\s*[.)]?\s+(?:вопрос\b\s*)?)", re.I)
_TIMER_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b|осталось[^.]{0,30}", re.I)
_PICTURE_NAME_RE = re.compile(r"(Картинка|Вариант) \d+")
# «Выберите верные утверждения. 1) … 2) … 3) …» и поле под ними: в поле ждут номера, а не сами утверждения
_STATEMENTS_RE = re.compile(r"(?:выбер|отмет|укаж|какие|верн|номер|цифр).*?(?<!\S)1\)\s.+?(?<!\S)2\)\s.+?(?<!\S)3\)\s", re.I | re.S)

PICTURE_MARK = "|картинки:"   # дальше в ключе вопроса идёт отпечаток его картинок


def picture_mark(question: "Question") -> str:
    """Отпечаток картинок вопроса из его ключа. '' — картинок нет."""
    return question.key.partition(PICTURE_MARK)[2]


def without_site_number(text: str) -> str:
    """Условие без номера вопроса: «13 У прямоугольника…» — 13 не число из задачи."""
    return _SITE_NUMBER_RE.sub("", text)


def is_picture_name(text: str) -> bool:
    """«Картинка 3»: так скрипт сам называет варианты без текста."""
    return bool(_PICTURE_NAME_RE.fullmatch(text))


class QuestionType(Enum):
    """Вид вопроса: от него зависит, как на вопрос отвечают."""
    SINGLE = "single"          # один вариант
    MULTI = "multi"            # несколько вариантов
    TEXT = "text"              # поле ввода или ползунок
    SELECT = "select"          # один выпадающий список
    MATCH = "match"            # несколько выпадающих списков
    GRID = "grid"              # таблица: в каждой строке один столбец
    ORDER = "order"            # расставить по порядку
    PAIRS = "pairs"            # соединить пары кликами
    MATCH_DRAG = "match_drag"  # перетащить карточки на места


class _PagePart:
    """Часть вопроса, которую JavaScript страницы присылает словарём. Метка id нужна, чтобы найти элемент снова."""

    # как поле называется в JavaScript, если не так же, как здесь
    _PAGE_NAMES: dict[str, str] = {}

    @classmethod
    def from_page(cls, data: dict[str, Any]) -> Self:
        """Берёт только известные поля: чего страница не прислала, остаётся пустым."""
        names = {f.name: cls._PAGE_NAMES.get(f.name, f.name) for f in fields(cls)}
        return cls(**{name: data[key] for name, key in names.items() if data.get(key) is not None})


@dataclass
class Option(_PagePart):
    """Вариант ответа."""
    text: str
    id: str = ""
    input_id: str = ""        # кружок или галочка; пусто — вариант самодельный
    selected: bool = False
    image_url: str = ""       # вариант-картинка: адрес для поиска по картинке
    hint: str = ""            # что известно о картинке

    _PAGE_NAMES = {"input_id": "iid", "selected": "sel", "image_url": "img"}


@dataclass
class InputField(_PagePart):
    """Поле ввода или ползунок."""
    id: str = ""
    label: str = ""
    after: str = ""           # текст сразу после поля: нужен для пропусков внутри предложения
    before: str = ""          # весь текст перед полем: на одной странице это может быть отдельный вопрос
    is_slider: bool = False
    min: float = 0
    max: float = 100
    step: float = 1
    is_handmade: bool = False   # самодельный ползунок: края и шаг неизвестны, пока его не подвинешь

    kind: str = ""              # поле-календарь: date, month, time или datetime-local; пусто — обычное

    _PAGE_NAMES = {"is_slider": "slider", "is_handmade": "knob"}


@dataclass
class ListItem(_PagePart):
    """Пункт обычного выпадающего списка."""
    text: str
    index: int = 0
    is_placeholder: bool = False   # «Выберите…» — не ответ

    _PAGE_NAMES = {"index": "i", "is_placeholder": "ph"}


@dataclass
class Row(_PagePart):
    """Строка с выпадающим списком. У самодельного списка пункты неизвестны, пока его не откроют."""
    id: str = ""
    select_id: str = ""       # обычный <select>; пусто — список самодельный
    label: str = ""
    chosen: bool = False
    before: str = ""          # весь текст перед списком: подпись label бывает обрезана
    items: list[ListItem] = field(default_factory=list)

    _PAGE_NAMES = {"select_id": "sid", "items": "options"}

    @classmethod
    def from_page(cls, data: dict[str, Any]) -> Self:
        row = super().from_page(data)
        row.items = [ListItem.from_page(item) for item in row.items]
        return row

    @property
    def choices(self) -> list[ListItem]:
        """Пункты, которые можно выбрать."""
        return [item for item in self.items if not item.is_placeholder]


@dataclass
class Card(_PagePart):
    """Карточка, которую переставляют или перетаскивают."""
    text: str
    id: str = ""
    code: str = ""            # на самой карточке только буква или номер, а text — их расшифровка
    place: int = -1           # номер места, где карточка лежит сейчас; -1 — ещё нигде
    up: str = ""              # кнопки «вверх» и «вниз», если есть
    down: str = ""

    _PAGE_NAMES = {"place": "at"}


@dataclass
class Place(_PagePart):
    """Место, куда перетаскивают карточку."""
    text: str
    id: str = ""
    code: str = ""


@dataclass
class Picture(_PagePart):
    """Картинка в самом вопросе (не в вариантах)."""
    block_id: str = ""            # что снимать для модели; пусто — картинки нет
    close_up_id: str = ""         # только сами картинки, без вариантов
    source: str = ""              # отличает друг от друга вопросы без текста
    url: str = ""                 # адрес для поиска по картинке
    holds_question: bool = False  # весь текст вопроса на картинке
    holds_codes: bool = False     # на картинке расшифровка букв с карточек
    is_subject: bool = False      # вопрос именно про картинку, а не просто иллюстрация
    was_read: bool = False        # модель уже переписала вопрос с картинки текстом
    is_attached: bool = False     # снимок приложен к этому шагу
    search_hint: str = ""         # что нашёл поиск по картинке
    rebus_answer: str = ""        # как ребус разгадал Google

    _PAGE_NAMES = {"block_id": "qimg", "close_up_id": "picbox", "source": "picsrc", "url": "qimgsrc",
                   "holds_question": "textimg", "holds_codes": "codesimg", "is_subject": "qvisual"}


@dataclass
class PairColumns:
    """Два столбца для вопроса «соедините пары»."""
    left: list[str] = field(default_factory=list)
    right: list[str] = field(default_factory=list)
    box_id: str = ""
    tag: str = ""             # каким тегом сделаны элементы


@dataclass
class Table:
    """Таблица: строка → столбец → номер варианта в Question.options."""
    rows: dict[str, dict[str, int]] = field(default_factory=dict)
    columns: list[str] = field(default_factory=list)


@dataclass
class Question:
    """Один вопрос на странице. Заполнены только те части, которые нужны его виду."""
    type: QuestionType
    text: str                 # у длинного вопроса — только конец («…»): по нему вопрос узнают
    full_text: str = ""       # он же целиком, для модели; пусто — text и так целый
    key: str = ""             # по нему вопросы отличаются друг от друга, см. make_key
    frame: Any = None         # фрейм страницы, где лежит вопрос
    is_answered: bool = False
    site_number: str = ""     # «3» из «Вопрос 3 из 10»
    required_count: int = 0   # «Выберите 2 варианта»

    options: list[Option] = field(default_factory=list)
    options_are_pictures: bool = False
    options_box_id: str = ""
    fields: list[InputField] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    opened_items: list[str] = field(default_factory=list)  # пункты самодельного списка: видны, только если его открыть
    opened_items_are_partial: bool = False                 # список с поиском показал только начало
    legend: dict[str, str] = field(default_factory=dict)   # в списке одни номера: номер → что он значит
    cards: list[Card] = field(default_factory=list)
    cards_box_id: str = ""
    pool_id: str = ""         # где лежат неразложенные карточки; пусто — все уже на местах
    places: list[Place] = field(default_factory=list)
    places_box_id: str = ""
    linked: str = ""         # другой вопрос теста, на который ссылается этот, вместе с ответом
    has_gaps: bool = False    # карточки тащат в пропуски внутри текста
    pairs: PairColumns = field(default_factory=PairColumns)
    table: Table = field(default_factory=Table)
    picture: Picture = field(default_factory=Picture)

    passages: list[str] = field(default_factory=list)   # отрывки из конспекта к этому вопросу
    passages_have_answer: bool = False

    @classmethod
    def from_page(cls, data: dict[str, Any], frame: Any = None) -> Self:
        """Вопрос из словаря, который вернул _ANALYZE_JS."""
        return cls(
            type=QuestionType(data["type"]), text=data.get("text") or "", full_text=data.get("fulltext") or "", frame=frame,
            is_answered=bool(data.get("answered")), site_number=data.get("counter") or "",
            options=[Option.from_page(item) for item in data.get("options") or []],
            options_are_pictures=bool(data.get("images")), options_box_id=data.get("blk") or "",
            fields=[InputField.from_page(item) for item in data.get("fields") or []],
            rows=[Row.from_page(item) for item in data.get("rows") or []], legend=data.get("legend") or {},
            cards=[Card.from_page(item) for item in data.get("items") or []], cards_box_id=data.get("container") or "",
            pool_id=data.get("pool") or "",
            places=[Place.from_page(item) for item in data.get("zones") or []], places_box_id=data.get("zroot") or "",
            has_gaps=bool(data.get("gaps")),
            pairs=PairColumns(data.get("left") or [], data.get("right") or [], data.get("box") or "", data.get("tag") or ""),
            picture=Picture.from_page(data),
        )

    @property
    def is_choice(self) -> bool:
        """Отвечают выбором из вариантов на странице."""
        return self.type in (QuestionType.SINGLE, QuestionType.MULTI)

    @property
    def has_lists(self) -> bool:
        """Отвечают выпадающими списками."""
        return self.type in (QuestionType.SELECT, QuestionType.MATCH)

    @property
    def has_slider(self) -> bool:
        return any(item.is_slider for item in self.fields)

    @property
    def has_date(self) -> bool:
        return any(item.kind for item in self.fields)

    @property
    def needs_picture(self) -> bool:
        """Без картинки вопрос не понять. Переписанный с картинки текстом — обычный вопрос."""
        picture = self.picture
        return (picture.holds_question or picture.holds_codes or self.options_are_pictures
                or (picture.is_subject and not picture.was_read))

    @property
    def has_numbered_statements(self) -> bool:
        """В единственное поле надо вписать номера утверждений из условия."""
        return self.type is QuestionType.TEXT and len(self.fields) == 1 and bool(_STATEMENTS_RE.search(self.text))

    @property
    def option_texts(self) -> list[str]:
        return [option.text for option in self.options]

    @property
    def row_labels(self) -> list[str]:
        return [row.label for row in self.rows]

    def use_text_from_picture(self, text: str) -> None:
        """Вопрос прочитан с картинки: дальше он ведёт себя как обычный текстовый."""
        self.text = text
        self.picture.holds_question = False
        self.picture.was_read = True
        self.picture.block_id = ""

    def all_words(self) -> str:
        """Текст вопроса и всех его частей: по нему ищут отрывки в конспекте."""
        parts = [self.text, *self.option_texts, *self.row_labels]
        parts += [item.text for row in self.rows[:1] for item in row.items]
        parts += [*self.legend.values(), *(card.text for card in self.cards), *(item.label for item in self.fields)]
        return " ".join(part for part in parts if part and not is_picture_name(part))

    def make_key(self) -> str:
        """Ключ вопроса: вид, текст без таймера и варианты."""
        text = _norm(_TIMER_RE.sub("", self.text))
        if self.picture.holds_question or self.picture.holds_codes:
            # слов в вопросе нет — разные вопросы отличает только номер на сайте или сама картинка
            text += "|#" + (self.site_number or self.picture.source)
        if self.type is QuestionType.MATCH_DRAG and not (self.has_gaps or self.picture.holds_codes):
            return "|".join([self.type.value, *self._key_parts()])   # текст меняется, пока карточки двигают
        return "|".join([self.type.value, text, *self._key_parts()])

    def _key_parts(self) -> list[str]:
        """Что в вопросе не меняется после ответа. Порядок карточек меняется, поэтому они отсортированы."""
        if self.is_choice or self.type is QuestionType.GRID:
            return self.option_texts
        if self.type is QuestionType.TEXT:
            return [*(item.label for item in self.fields), str(len(self.fields))]
        if self.has_lists:
            return [*self.row_labels, *(item.text for row in self.rows[:1] for item in row.items)]
        if self.type is QuestionType.ORDER:
            return sorted(card.text for card in self.cards)
        if self.type is QuestionType.PAIRS:
            return self.pairs.left + self.pairs.right
        return sorted(place.text for place in self.places)
