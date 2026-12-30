"""Что нашлось на странице за один взгляд: вопросы и кнопки."""
from dataclasses import dataclass, field
from typing import Any, Self

from ..questions import Question
from ..text import short


@dataclass
class PageButton:
    """Кнопка на странице теста."""
    text: str
    id: str                    # метка, по которой кнопку можно найти снова
    is_disabled: bool = False
    is_current: bool = False   # пункт меню, который открыт сейчас
    frame: Any = None          # фрейм страницы, где она лежит

    @classmethod
    def from_page(cls, data: dict[str, Any], frame: Any = None) -> Self:
        """Кнопка из словаря, который вернул _ANALYZE_JS."""
        return cls(data["text"], data["id"], bool(data.get("disabled")), bool(data.get("current")), frame)


@dataclass
class PageSnapshot:
    """Вопросы и кнопки на странице в этот момент. Страница сменилась — нужен новый взгляд."""
    questions: list[Question] = field(default_factory=list)
    next_buttons: list[PageButton] = field(default_factory=list)    # «Далее», «Ответить»
    final_buttons: list[PageButton] = field(default_factory=list)   # «Сдать тест»: их программа не нажимает
    menu: list[PageButton] = field(default_factory=list)            # номера, вкладки и карточки, которые открывают вопросы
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

    def joined(self, other: Self) -> Self:
        """Вместе с тем, что нашлось в другой части страницы."""
        return PageSnapshot(self.questions + other.questions, self.next_buttons + other.next_buttons,
                            self.final_buttons + other.final_buttons, self.menu + other.menu, self.counter or other.counter)

    def describe(self) -> list[str]:
        """Для лога: первая строка — о странице, дальше по строке на вопрос."""
        buttons = [f"«{button.text}»" + (" (не нажимается)" if button.is_disabled else "") for button in self.next_buttons]
        buttons += [f"«{button.text}» (последняя)" for button in self.final_buttons]
        if self.menu:
            buttons.append("меню вопросов: " + ", ".join(f"«{short(item.text, 30)}»" for item in self.menu))
        first = f"На странице вопросов: {len(self.questions)}, кнопки: {', '.join(buttons) or 'нет'}"
        return [first + (f", счётчик: {self.counter}" if self.counter else ""), *map(self._describe, self.questions)]

    @staticmethod
    def _describe(question: Question) -> str:
        parts = [("[x] " if option.selected else "[ ] ") + short(option.text, 60) for option in question.options]
        parts += [f"поле «{short(item.label, 40)}»" for item in question.fields]
        parts += [f"список «{short(row.label, 40)}»" + (" (выбран)" if row.chosen else "") for row in question.rows]
        parts += [f"карточка «{short(card.text, 40)}»" + (f" на месте {card.place + 1}" if card.place >= 0 else "")
                  for card in question.cards]
        number = f"№{question.site_number} " if question.site_number else ""
        answered = ", уже отвечен" if question.is_answered else ""
        return f"{number}[{question.type.value}{answered}] {short(question.text)}: {' | '.join(parts) or '—'}"

    def find(self, key: str) -> Question | None:
        return next((question for question in self.questions if question.key == key), None)
