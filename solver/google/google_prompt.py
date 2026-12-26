"""Запрос для режима ИИ и чтение строки «ОТВЕТ:»."""
import re

from ..page import PassagePicker
from ..privacy import PrivacyFilter
from ..questions import Question, QuestionRules, without_site_number
from ..run.settings import Settings
from ..session import TestSubject
from ..sources import ReferenceLibrary
from .forms import AnswerForm
from .question_camera import Shot

_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[ \t]*(.*)$", re.I | re.M)
_RETRY = "Прошлый ответ был не по форме или такого варианта нет. Ответь строго по форме."

_DRAWN_OPTIONS = "Варианты ответа — на картинке, их номера от 1 до {count} написаны красным."


class GooglePrompt:
    """Собирает запрос: вопрос, варианты под номерами, нужная форма. Личные данные вырезает."""

    def __init__(self, settings: Settings, subject: TestSubject, library: ReferenceLibrary, rules: QuestionRules,
                 privacy: PrivacyFilter) -> None:
        self._settings = settings
        self._subject = subject
        self._library = library   # конспекты
        self._passages = PassagePicker(library, rules)
        self._rules = rules
        self._privacy = privacy

    def build(self, question: Question, form: AnswerForm, shot: Shot | None = None, is_retry: bool = False) -> str:
        """Пустая строка — в вопросе нет текста."""
        text = without_site_number(question.text.lstrip("…")).strip()[-self._settings.google_question_chars:]
        if question.picture.holds_question:
            text = "он на приложенной картинке."
        elif not re.search(r"\w", text):
            return ""
        elif shot:
            text += " (картинка к вопросу приложена)"
        options = [_DRAWN_OPTIONS.format(count=len(question.options))] if shot and shot.has_options else form.parts(question)
        lines = [f"Вопрос теста: {text}", *options, *self._context(question)]
        if is_retry:
            lines.append(_RETRY)
        lines.append(f"Ответь одной строкой без пояснений: «ОТВЕТ: » и {form.instruction(question)}.")
        return self._privacy.clean("\n".join(lines))

    def _context(self, question: Question) -> list[str]:
        """Что поможет понять вопрос: произведение, отрывок из конспекта, образ."""
        lines = []
        if self._subject.literary:
            lines.append(f"Вопрос по произведению: {self._subject.literary}.")
        if self._subject.is_opinion or self._rules.is_opinion(question):
            lines.append("Правильного ответа нет, выбери любой подходящий.")
            if self._settings.persona and not self._settings.has_own_persona:
                lines.append(f"Отвечай от лица персонажа: {self._settings.persona}.")
            return lines
        notes = self._notes(question)
        return lines + ([f"Отрывок из конспекта, он важнее других источников: {notes}"] if notes else [])

    def _notes(self, question: Question) -> str:
        limit = self._settings.google_notes_chars
        whole = self._library.whole_text(limit)
        if whole:
            return whole if self._passages.is_relevant(whole, question) else ""
        if not question.passages:   # вопрос читали заново — отрывков в нём ещё нет
            self._passages.pick([question], bool(self._subject.literary))
        chosen, left = [], limit
        for passage in question.passages:
            if len(passage) > left:
                break
            chosen.append(passage)
            left -= len(passage)
        return " […] ".join(chosen)


def verdict(reply: str) -> str:
    """То, что стоит после «ОТВЕТ:». Бывает на той же строке или на следующей, а дальше Google дописывает своё."""
    found = _VERDICT_RE.search(reply)
    if not found:
        return ""
    after = found[1].strip() or reply[found.end():].strip().split("\n")[0]
    return after.replace("**", "").strip(" \t«»\"“”").removesuffix(".").strip()
