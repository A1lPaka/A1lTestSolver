"""Отрывки из конспекта или текста произведения к вопросам на экране."""
import re

from ..notes import _LIT_ANALYSIS_RE, Reference, _passage_relevant
from ..questions import Question, QuestionRules
from ..text import _REF_STOP, _stems

_MAX_CHARS = 3500   # на все вопросы шага вместе
_LONG_QUOTE_RE = re.compile(r"[«\"“][^»\"”]{15,}[»\"”]")


def _plain(text: str) -> str:
    return text.lower().replace("ё", "е")


class PassagePicker:
    """Подбирает к вопросу отрывки и решает, есть ли в них ответ (тогда поиск в интернете не нужен)."""

    def __init__(self, library: Reference, rules: QuestionRules) -> None:
        self._library = library
        self._rules = rules

    def pick(self, questions: list[Question], is_literary: bool) -> None:
        """Записывает отрывки прямо в вопросы. is_literary — тест по произведению."""
        chars_left = _MAX_CHARS
        for question in questions:
            if chars_left <= 0 or not self._needs_passages(question, is_literary):
                continue
            for passage in self._library.find(question.text, question.all_words()):
                if not _passage_relevant(passage, question):
                    continue
                if len(passage) > chars_left:
                    break
                question.passages.append(passage)
                chars_left -= len(passage)
            question.passages_have_answer = any(self._has_answer(passage, question) for passage in question.passages)

    def _needs_passages(self, question: Question, is_literary: bool) -> bool:
        """Вопрос на смысл без цитаты («Почему Герасим ушёл?», «Тема произведения») — отрывки по словам приходят
        случайные и сбивают; там работают размышления и поиск готового разбора."""
        if not self._library.chunks or self._rules.is_opinion(question):
            return False
        is_analysis = is_literary and _LIT_ANALYSIS_RE.search(question.text)
        return not is_analysis or bool(_LONG_QUOTE_RE.search(question.text))

    def _has_answer(self, passage: str, question: Question) -> bool:
        """Ответ в отрывке: ≥2 слова вопроса, или слово вопроса + ≥2 варианта («Проводники: медь, графит…»)."""
        text = _plain(passage)
        options = sum(self._mentions(text, _plain(option).strip(" .…;,"), _plain(question.text))
                      for option in question.option_texts)
        if question.options and not options:
            return False   # отрывок про тему вопроса, но ни одного варианта в нём нет — ответа там нет
        words = sum(stem in text for stem in {s for s in _stems(question.text) if s not in _REF_STOP})
        return words >= 2 or (words >= 1 and options >= 2)

    @staticmethod
    def _mentions(text: str, option: str, question_text: str) -> bool:
        """Вариант есть в отрывке: целиком без окончания или хоть одним словом, которого нет в вопросе."""
        if len(option) >= 3 and option[:max(3, len(option) - 2)] in text:
            return True
        words = [w for w in re.findall(r"[а-яa-z0-9]{4,}", option) if w[:5] not in question_text]
        return any(word[:max(4, len(word) - 2)] in text for word in words)
