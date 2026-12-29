"""События: что программа сообщает о ходе теста.

Агент не знает, кто его слушает: консоль печатает события словами, окно показывает по-своему.
"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum


class Stage(Enum):
    """Этапы запуска, по порядку."""
    PREPARING = "подготовка"            # конспекты, тема, текст произведения
    CONNECTING = "подключение"          # агент подключается к вкладке с тестом
    SOLVING = "решение"
    READING_SCORE = "поиск результата"
    UNLOADING = "выгрузка модели"


class Outcome(Enum):
    """Чем кончился запуск."""
    DONE = "готово"
    STOPPED = "остановлено"
    FAILED = "ошибка"


@dataclass(frozen=True)
class StageStarted:
    stage: Stage


@dataclass(frozen=True)
class Note:
    """Подробность, которую полезно знать, но делать ничего не нужно: «notes.pdf: страниц 12»."""
    text: str


@dataclass(frozen=True)
class QuestionShown:
    """Модель получила новый вопрос."""
    number: str   # номер с сайта; если его там нет — какой это вопрос по счёту
    text: str


@dataclass(frozen=True)
class AnswerGiven:
    """Ответ стоит на странице."""
    question: str
    values: list[str]


@dataclass(frozen=True)
class HelpNeeded:
    """Программа не уверена или не справилась: человеку стоит посмотреть на вопрос самому. Тест при этом идёт дальше."""
    text: str


@dataclass(frozen=True)
class SearchStarted:
    """Программа ищет ответ в интернете. Закончит — придёт SearchDone."""


@dataclass(frozen=True)
class SearchDone:
    """Поиск закончен, чем бы он ни кончился."""


@dataclass(frozen=True)
class ThinkingStarted:
    """ИИ получил вопрос и думает над ответом. Закончит — придёт ThinkingDone. Бывает и внутри поиска."""


@dataclass(frozen=True)
class ThinkingDone:
    """Больше не думает: ответил, не смог или его остановили."""


class HumanPlace(Enum):
    """Где человеку нужно что-то сделать."""
    TEST = "вкладка с тестом"
    GOOGLE = "вкладка Google"
    NOTES = "вкладка с конспектом"


class HumanChoice(Enum):
    """Что человек может решить. Значение — надпись на кнопке."""
    RETRY = "Проверить снова"
    SKIP = "Без конспекта"


@dataclass(frozen=True)
class HumanNeeded:
    """Работа стоит и ждёт человека. Когда он всё сделает, придёт HumanDone."""
    text: str
    place: HumanPlace
    tab_id: str = ""   # эта вкладка в Chrome; пусто — не узнали
    choices: tuple[HumanChoice, ...] = ()   # кнопки: пока одну не нажмут, работа стоит; пусто — программа поймёт сама


@dataclass(frozen=True)
class HumanDone:
    """Человек справился, работа пошла дальше."""


@dataclass(frozen=True)
class ErrorHappened:
    """Работа прервана ошибкой. После неё всё равно придёт Finished."""
    text: str


@dataclass(frozen=True)
class Finished:
    """Всегда последнее событие и всегда одно: модель уже выгружена, от Chrome программа отключилась."""
    outcome: Outcome
    summary: str = ""       # ответы по вопросам; пусто — до решения дело не дошло
    score: str = ""         # результат на странице; пусто — не найден
    seconds: float = 0.0


Event = (StageStarted | Note | QuestionShown | AnswerGiven | HelpNeeded | SearchStarted | SearchDone | ThinkingStarted
         | ThinkingDone | HumanNeeded | HumanDone | ErrorHappened | Finished)
Listener = Callable[[Event], None]   # кому сообщать; вызывается в том же потоке, где работает агент


@contextmanager
def searching(tell: Listener) -> Iterator[None]:
    """Пока выполняется то, что внутри with, идёт поиск. SearchDone придёт и после ошибки, и после «Стоп»."""
    tell(SearchStarted())
    try:
        yield
    finally:
        tell(SearchDone())


@contextmanager
def thinking(tell: Listener) -> Iterator[None]:
    """Пока выполняется то, что внутри with, ИИ думает. ThinkingDone придёт и после ошибки, и после «Стоп»."""
    tell(ThinkingStarted())
    try:
        yield
    finally:
        tell(ThinkingDone())
