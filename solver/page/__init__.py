"""Страница теста: всё, что программа на ней видит и читает."""
from .describer import PageDescriber, PageView, QuestionDescriber
from .passages import PassagePicker
from .picture_labels import PictureLabels
from .pictures import PictureReader
from .progress import ProgressCounter
from .reader import QuestionReader
from .result import ResultPlace, ResultReader
from .snapshot import PageButton, PageSnapshot
from .test_page import TestPage
from .waiter import QuestionWaiter

__all__ = [
    "PageButton", "PageDescriber", "PageSnapshot", "PageView", "PassagePicker", "PictureLabels", "PictureReader",
    "ProgressCounter", "QuestionDescriber", "QuestionReader", "QuestionWaiter", "ResultPlace", "ResultReader", "TestPage",
]
