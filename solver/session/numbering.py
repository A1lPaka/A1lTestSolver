"""Какой вопрос имела в виду модель."""
import re

from ..questions import OptionMatcher, Question


def find_by_number(questions: list[Question], number: int, values: list[str] | None = None) -> int | None:
    """Номер вопроса в блоке (В1, В2…). Модель часто пишет номер с сайта («10»), а не номер из блока.
    values — её ответ: по нему видно, про этот ли он вопрос. None — такого вопроса в блоке нет."""
    if 1 <= number <= len(questions):
        return number
    for i, question in enumerate(questions, 1):
        text = question.text
        if re.match(rf"^\W*(вопрос\s*)?{number}\b", text.lstrip("…"), re.I) or re.search(rf"·\s*{number}\.", text):
            return i
    if len(questions) == 1 and _fits(questions[0], number, values):
        return 1
    return None


def _fits(question: Question, number: int, values: list[str] | None) -> bool:
    """В блоке один вопрос, а номер чужой: это либо опечатка в номере, либо ответ НАПЕРЁД на вопрос, которого
    ещё нет в блоке (модель видит всю страницу) — его нельзя вписать в текущий."""
    if question.is_choice and question.options and values:
        matcher = OptionMatcher(question.option_texts)
        return all(matcher.closest([value], 0.75) for value in values)
    site_number = re.match(r"^\W*(?:вопрос\s*)?(\d{1,3})\b", question.text.lstrip("…"), re.I)
    return not (site_number and number > int(site_number[1]))   # номер больше текущего — ответ на следующий вопрос
