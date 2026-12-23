"""Ответы: как поставить на странице то, что решила модель."""
from .base import AnswerError, AnswerWriter
from .cards import CardDragWriter
from .choice import GridWriter, MultiChoiceWriter, SingleChoiceWriter
from .dropdown import DropdownWriter
from .mouse import Mouse
from .order import OrderWriter
from .pairs import PairClickWriter
from .text import TextWriter

# Новый способ ответа добавляется сюда
WRITER_CLASSES: tuple[type[AnswerWriter], ...] = (
    SingleChoiceWriter, MultiChoiceWriter, TextWriter, DropdownWriter, GridWriter, OrderWriter, PairClickWriter,
    CardDragWriter,
)

__all__ = ["AnswerError", "AnswerWriter", "DropdownWriter", "Mouse", "WRITER_CLASSES"]
