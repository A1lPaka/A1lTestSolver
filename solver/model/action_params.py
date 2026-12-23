"""Что модель передаёт в каждое действие. Описания полей она читает, поэтому они короткие и английские."""
from pydantic import BaseModel, ConfigDict, Field


class AnswerAction(BaseModel):
    question: int = Field(ge=1, description="Question number N from the block 'ВОПРОСЫ НА СТРАНИЦЕ' (В1 → 1)")
    values: list[str] = Field(
        min_length=1,
        description="One choice: ['exact option text']. Several: all correct options. Text input: ['answer']. "
                    "Matching: ['left → right', ...]. Order: all items in the correct order.",
    )


class DragAction(BaseModel):
    from_index: int = Field(ge=1, description="Index of the element to drag")
    from_text: str = Field(description="Exact visible text of the dragged element")
    to_index: int = Field(ge=1, description="Index of the place to drop it on")
    to_text: str = Field(description="Exact visible text of the drop place ('' if it is empty)")


class VerifiedClickAction(BaseModel):
    model_config = ConfigDict(title="ClickElementAction")
    index: int = Field(ge=1, description="Element index from browser_state")
    text: str = Field(description="Exact visible text of this element from browser_state, e.g. '6,15' or 'Далее'")


class WebSearchAction(BaseModel):
    query: str = Field(description="Short search query: essence of the question + answer options")
