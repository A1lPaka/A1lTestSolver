"""Все формы ответа. Новый вид вопроса — новый класс и строка здесь."""
from ..questions import Question
from .forms import AnswerForm, MultiForm, SingleForm, TextForm
from .relation_forms import CardsForm, ListForm, OrderForm, PairsForm, RowListsForm, TableForm

FORMS: tuple[AnswerForm, ...] = (
    SingleForm(), MultiForm(), TextForm(), ListForm(), RowListsForm(), TableForm(), PairsForm(), CardsForm(), OrderForm())


def form_for(question: Question) -> AnswerForm:
    return next(form for form in FORMS if question.type in form.types)
