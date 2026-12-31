"""Запрос для режима ИИ и чтение строки «ОТВЕТ:»."""
import re
from dataclasses import replace

from ..page import PassagePicker
from ..privacy import PrivacyFilter
from ..session.rebus import REBUS_STEPS
from ..questions import Question, QuestionRules, without_site_number
from ..run.settings import Settings
from ..session import TestSubject
from ..sources import ReferenceLibrary
from .forms import AnswerForm
from ..page.question_camera import Shot

_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[ \t]*(.*)$", re.I | re.M)
_AT_ONCE = "Ответь одной строкой без пояснений"
_SOLVE = ("Реши кратко по шагам и проверь, что нашёл именно то, о чём спрашивают. "
          "Самая последняя строка — без пояснений и формул")
# Матрицы и узоры: сразу Google решил 8 из 12, а по шагам 32 из 36, но на несколько секунд дольше
_SOLVE_PICTURE = ("Реши кратко по шагам. Если на картинке узор или таблица с пропуском, найди закономерность по строкам и по столбцам, "
                  "опиши, что должно быть на месте пропуска, и сверь с каждым вариантом. "
                  "Самая последняя строка — без пояснений и формул")
_SHORT_TASK = 60   # знаков
_NOT_SEEN = "Если нужного для ответа на картинке не видно, не угадывай, а напиши: «ОТВЕТ: НЕ ВИДНО»."
_DECORATION = ("Картинка может быть просто иллюстрацией. Если вопрос не о ней самой, отвечай по тексту вопроса и своим знаниям. "
               "«ОТВЕТ: НЕ ВИДНО» пиши, только если вопрос о картинке, а нужного на ней нет.")
_WITHOUT_PICTURE = ("Рядом с вопросом была картинка, скорее всего просто иллюстрация. Ответь по тексту вопроса и своим знаниям. "
                    "Если без картинки ответить нельзя, не угадывай, а напиши: «ОТВЕТ: НЕ ВИДНО».")
_NOT_SEEN_RE = re.compile(
    r"(?:услови|текст\w* (?:самого )?вопрос)[^.\n]{0,40}(?:скрыт|закрыт|отсутству|не вид[еан]|неизвестно\b|обрезан)|без условия", re.I)
_EXCUSE_RE = re.compile(
    r"(?:недостаточно|не хватает|нет) (?:\w+ )?(?:данных|информации|сведений|условия)|пришлите|уточните|укажите "
    r"|(?:требуется|нуж[а-яё]+|необходим[а-яё]*)\b.*\b(?:вопрос|данн|услови|значени|период|текст)|(?:из|в|от) вопрос[а-яё]* №?\s*\d"
    r"|(?:невозможно|нельзя|не могу|не удалось) (?:\w+ )?(?:ответить|определить|вычислить|рассчитать|решить|найти|дать)", re.I)
_RETRY = "Прошлый ответ был не по форме или такого варианта нет. Ответь строго по форме."

_HELLO = "Дальше я пришлю вопросы теста, между собой они не связаны. Сейчас ответь одним словом: «Готово»."
_HELLO_NOTES = "Дальше я пришлю конспект по частям и вопросы теста по нему. Сейчас ответь одним словом: «Готово»."
_NOTES_PART = "Конспект, часть {number} из {count}. Запомни её и ответь одним словом: «Готово».\n{text}"
_BY_NOTES = "Если об этом сказано в конспекте выше, отвечай по нему: он важнее других источников."
_DRAWN_OPTIONS = "Варианты ответа — на картинке, их номера от 1 до {count} написаны красным."


class GooglePrompt:
    """Собирает запрос: вопрос, варианты под номерами, нужная форма. Личные данные вырезает."""

    def __init__(self, settings: Settings, subject: TestSubject, library: ReferenceLibrary, rules: QuestionRules,
                 privacy: PrivacyFilter) -> None:
        self._settings = settings
        self._subject = subject
        self._passages = PassagePicker(library, rules, settings.google_passages)
        self._rules = rules
        self._privacy = privacy
        self._notes_parts = library.parts(settings.google_message_chars, settings.google_chat_notes_chars)

    def opening(self) -> list[str]:
        """С чего начать чат: просьба и конспект, если он помещается."""
        parts = [_NOTES_PART.format(number=number, count=len(self._notes_parts), text=self._privacy.clean(text))
                 for number, text in enumerate(self._notes_parts, 1)]
        return [_HELLO_NOTES, *parts] if parts else [_HELLO]

    def build(self, question: Question, form: AnswerForm, shot: Shot | None = None, is_retry: bool = False,
              is_picture_left_out: bool = False) -> str:
        """Пустая строка — в вопросе нет текста. is_picture_left_out — картинка есть, но спрашиваем без неё."""
        text = without_site_number(question.text.lstrip("…")).strip()[-self._settings.google_question_chars:]
        has_words = bool(re.search(r"\w", text))
        if question.picture.holds_question or shot and not has_words:   # «Вопрос #1» и картинка — условия словами нет
            text = "он на приложенной картинке."
        elif not has_words:
            return ""
        elif shot:
            text += " (картинка к вопросу приложена)"
        options = [_DRAWN_OPTIONS.format(count=len(question.options))] if shot and shot.has_options else form.parts(question)
        lines = [f"Вопрос теста: {text}", *options, *self._context(question)]
        if is_retry:
            lines.append(_RETRY)
        is_wordless = shot is not None and (question.picture.holds_question or not has_words)
        start = self._start(question, shot, is_wordless)
        if shot:
            lines.append(_NOT_SEEN if is_wordless or self._rules.asks_about_picture(question) else _DECORATION)
        elif is_picture_left_out:
            lines.append(_WITHOUT_PICTURE)
        lines.append(f"{start}: «ОТВЕТ: » и {form.instruction(question)}.")
        return self._privacy.clean("\n".join(lines))

    def _start(self, question: Question, shot: Shot | None, is_wordless: bool) -> str:
        """Как отвечать: сразу или по шагам."""
        if shot and self._rules.is_rebus(question):   # одной строкой Google отвечает за пару секунд, почти не думая
            return REBUS_STEPS
        if is_wordless and question.options:
            return _SOLVE_PICTURE
        return _SOLVE if is_wordless or self._needs_solution(question, shot) else _AT_ONCE

    def _needs_solution(self, question: Question, shot: Shot | None) -> bool:
        """Задача на расчёт: ответ без решения Google угадывает, и в разных запусках он разный. Короткий пример — нет."""
        text = without_site_number(question.text)
        return (self._rules.is_calculation(question) and not self._rules.is_opinion(question)
                and (shot is not None or len(text) >= _SHORT_TASK))

    def _context(self, question: Question) -> list[str]:
        """Что поможет понять вопрос: произведение, отрывок из конспекта, образ."""
        lines = [question.linked] if question.linked else []
        if self._subject.title_line and not self._subject.literary:
            lines.append(self._subject.title_line)
        if self._subject.literary:
            lines.append(f"Вопрос по произведению: {self._subject.literary}.")
        if self._subject.is_opinion or self._rules.is_opinion(question):
            lines.append("Правильного ответа нет, выбери любой подходящий.")
            if self._settings.persona and not self._settings.has_own_persona:
                lines.append(f"Отвечай от лица персонажа: {self._settings.persona}.")
            return lines
        if self._notes_parts:
            return [*lines, _BY_NOTES]
        notes = self._notes(question)
        return lines + ([f"Отрывок из конспекта, он важнее других источников: {notes}"] if notes else [])

    def _notes(self, question: Question) -> str:
        limit = self._settings.google_notes_chars
        question = replace(question, passages=[])   # общее чтение страницы подобрало мало: там берегут память модели
        self._passages.pick([question], bool(self._subject.literary))
        chosen, left = [], limit
        for passage in question.passages:
            if len(passage) > left:
                break
            chosen.append(passage)
            left -= len(passage)
        return " […] ".join(chosen)


def is_excuse(answer: str) -> bool:
    """После «ОТВЕТ:» не ответ, а объяснение, чего Google не хватило: «недостаточно данных (нужен вопрос 4)»."""
    return bool(_EXCUSE_RE.search(answer))


def is_not_seen(reply: str) -> bool:
    """Google не разглядел условие. Если он после этого всё же назвал ответ, это догадка."""
    return verdict(reply).upper().startswith("НЕ ВИДНО") or bool(_NOT_SEEN_RE.search(reply))


def verdict(reply: str) -> str:
    """То, что стоит после «ОТВЕТ:». Бывает на той же строке или на следующей, а дальше Google дописывает своё."""
    everything = list(_VERDICT_RE.finditer(reply))
    if not everything:
        return ""
    found = everything[-1]   # в решении Google мог написать «ОТВЕТ:» и раньше
    after = found[1].strip() or reply[found.end():].strip().split("\n")[0]
    return after.replace("**", "").strip(" \t«»\"“”").removesuffix(".").strip()
