"""Что нашлось на странице за один взгляд: вопросы и кнопки."""
from dataclasses import dataclass, field
from typing import Any, Self

from ..questions import Question


@dataclass
class PageButton:
    """Кнопка на странице теста."""
    text: str
    id: str                    # метка, по которой кнопку можно найти снова
    is_disabled: bool = False
    frame: Any = None          # фрейм страницы, где она лежит

    @classmethod
    def from_page(cls, data: dict[str, Any], frame: Any = None) -> Self:
        """Кнопка из словаря, который вернул _ANALYZE_JS."""
        return cls(data["text"], data["id"], bool(data["disabled"]), frame)


@dataclass
class PageSnapshot:
    """Вопросы и кнопки на странице в этот момент. Страница сменилась — нужен новый взгляд."""
    questions: list[Question] = field(default_factory=list)
    next_buttons: list[PageButton] = field(default_factory=list)    # «Далее», «Ответить»
    final_buttons: list[PageButton] = field(default_factory=list)   # «Сдать тест»: их программа не нажимает
    counter: str = ""                                               # «3» из «Вопрос 3 из 10»

    @property
    def is_empty(self) -> bool:
        return not (self.questions or self.next_buttons or self.final_buttons)

    @property
    def active_next_buttons(self) -> list[PageButton]:
        """Кнопки «Далее», которые сайт сейчас даёт нажать."""
        return [button for button in self.next_buttons if not button.is_disabled]

    @property
    def keys(self) -> frozenset[str]:
        """Ключи вопросов: по ним видно, сменились ли вопросы."""
        return frozenset(question.key for question in self.questions)

    def find(self, key: str) -> Question | None:
        return next((question for question in self.questions if question.key == key), None)
