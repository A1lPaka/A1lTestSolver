"""Отрывки из конспекта или текста произведения к вопросам на экране."""
import re

from ..questions import Question, QuestionRules
from ..sources import ReferenceLibrary
from ..text import _REF_STOP, _stems

_MAX_CHARS = 3500   # на все вопросы шага вместе
_LONG_QUOTE_RE = re.compile(r"[«\"“][^»\"”]{15,}[»\"”]")


def _plain(text: str) -> str:
    return text.lower().replace("ё", "е")


class PassagePicker:
    """Подбирает к вопросу отрывки и решает, есть ли в них ответ (тогда поиск в интернете не нужен)."""

    def __init__(self, library: ReferenceLibrary, rules: QuestionRules, count: int = 0) -> None:
        self._library = library
        self._rules = rules
        self._count = count   # отрывков на вопрос, 0 — как в настройках

    def pick(self, questions: list[Question], is_literary: bool) -> None:
        """Записывает отрывки прямо в вопросы. is_literary — тест по произведению."""
        chars_left = _MAX_CHARS
        for question in questions:
            if chars_left <= 0 or not self._needs_passages(question, is_literary):
                continue
            for passage in self._library.find(question.text, question.all_words(), self._count):
                if not self.is_relevant(passage, question):
                    continue
                if len(passage) > chars_left:
                    break
                question.passages.append(passage)
                chars_left -= len(passage)
            question.passages_have_answer = any(self._has_answer(passage, question) for passage in question.passages)

    def _needs_passages(self, question: Question, is_literary: bool) -> bool:
        """Вопрос на смысл без цитаты («Почему Герасим ушёл?», «Тема произведения») — отрывки по словам приходят
        случайные и сбивают; там работают размышления и поиск готового разбора."""
        if self._library.is_empty or self._rules.is_opinion(question):
            return False
        is_analysis = is_literary and self._rules.asks_meaning(question)
        return not is_analysis or bool(_LONG_QUOTE_RE.search(question.text))

    @staticmethod
    def is_relevant(passage: str, question: Question) -> bool:
        """Отрывок про этот вопрос: в нём есть один из вариантов или хотя бы 2 ключевых слова вопроса.
        Иначе это случайное совпадение («набрал» про турок вместо «Кокованя набрал камней»)."""
        text = _plain(passage)

        def has(option: str) -> bool:
            option = _plain(option).strip(" .…;,")
            return len(option) >= 3 and bool(re.search(rf"(?<!\w){re.escape(option[:max(3, len(option) - 2)])}", text))

        if any(has(option) for option in question.option_texts):
            return True
        # сопоставление / порядок: варианты лежат в строках и элементах — отрывок со словарём, где есть
        # хотя бы два из них («Трубник — мастер…, Ярыжка — чернорабочий»), про этот вопрос
        if sum(has(part) for part in question.row_labels + [card.text for card in question.cards] if part) >= 2:
            return True
        return sum(stem in text for stem in set(_stems(question.text))) >= 2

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
