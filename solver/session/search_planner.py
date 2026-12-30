"""Что искать в интернете и когда поиск обязателен."""
import re

from ..questions import Question, QuestionRules, QuestionType, StressQuestion, without_site_number
from ..run.settings import Settings
from ..solvers import all_solvers
from ..sources import ReferenceLibrary
from ..text import _REF_STOP, _stems
from .subject import TestSubject

# служебные хвосты сайта («Выберите один из 6 вариантов ответа:») — шум для поисковика
_SITE_PHRASES_RE = re.compile(
    r"\s*(?:Выберите\s+(?:один|несколько)\s+из\s+\d+\s+вариант\w*\s+ответ\w*|"
    r"Можно\s+выбрать\s+несколько\s+вариантов|Варианты\s+ответов|Запишите\s+ответ|Введите\s+ответ)\s*:?\s*", re.I)
# к вопросу прилипли кнопки сайта: всё до них — хвост прошлого текста
_BUTTONS_RE = re.compile(r'^.*(?:<\s*Предыдущий|Пропустить\s*>)\s*(?:Ответить|Сдать тест|\s)*(?:Внимание!.*?нажать кнопку "Ответить"\.)?', re.S)
_NAME_INSIDE_RE = re.compile(r"(?<=[а-яёa-z,]\s)[А-ЯЁA-Z][а-яёa-z]{2,}")   # имя собственное в середине вопроса
_SHORT_TITLED = (QuestionType.ORDER, QuestionType.MATCH_DRAG)   # «Расставьте этапы»: по заголовку тему не узнать


class SearchPlanner:
    """Решает, нужно ли проверить вопрос поиском, и составляет запрос."""

    def __init__(self, subject: TestSubject, rules: QuestionRules, library: ReferenceLibrary,
                 settings: Settings) -> None:
        self._subject = subject
        self._rules = rules
        self._library = library
        self._settings = settings
        self._solvers = all_solvers()

    def is_opinion(self, question: Question) -> bool:
        """Вопрос о самом проходящем (тесты-личности, опросы): «Какой твой любимый цвет?»."""
        return self._subject.is_opinion or self._rules.is_opinion(question)

    def needs_no_search(self, question: Question) -> bool:
        """Опрос или расчёт: в интернете ответа нет."""
        return self.is_opinion(question) or self._rules.is_calculation(question)

    def is_in_notes(self, question: Question) -> bool:
        """Вопрос по теме конспекта, который модель получила целиком. Посторонние вопросы (тест на эрудицию
        с чужим конспектом) сюда не попадают — для них поиск в интернете остаётся обязательным."""
        if not self._subject.has_whole_notes:
            return False
        stems = {stem for stem in _stems(without_site_number(question.text)) if stem not in _REF_STOP}
        found = sum(1 for stem in stems if self._library.knows(stem))
        return bool(stems) and found >= min(2, len(stems)) and found >= len(stems) * 0.5

    def suits_ai(self, question: Question) -> bool:
        """Вопрос на знание или на язык, который режим ИИ поймёт по одному тексту."""
        if self.needs_no_search(question) or self._rules.is_registration_form(question):
            return False
        if any(solver.hint(question.text) for solver in self._solvers):
            return False   # точно посчитал скрипт
        if self.is_in_notes(question) or (question.passages and question.passages_have_answer):
            return False
        return not question.needs_picture and not self._needs_title(question)

    def _needs_title(self, question: Question) -> bool:
        """«Почему он ушёл?»: без названия произведения ИИ ответит о чужой книге, а кроме вопроса ему ничего
        не отправляется. Обычный поиск название добавляет."""
        title = self._subject.literary
        return bool(title) and title.lower() not in question.text.lower()

    def required_query(self, question: Question) -> str | None:
        """Запрос для обязательной проверки или None, если она не нужна."""
        if question.picture.holds_question or question.picture.is_subject and not question.picture.was_read:
            return None   # искать нечего: ответ на картинке, её видит только модель. По самой картинке ищет PictureLabels
        stress = StressQuestion(question)
        if stress.is_about_stress:
            return stress.search_query
        return self.query(question) if self._must_check(question) else None

    def _must_check(self, question: Question) -> bool:
        if self._rules.is_language_gap(question):
            return False   # решается по грамматике: такого предложения в интернете нет
        if self._rules.asks_spelling(question):
            return True
        if self.is_opinion(question) or self._rules.is_registration_form(question):
            return False   # опрос и форма регистрации — искать нечего
        if self._is_about_meaning(question):
            return True    # «тема», «почему ушёл», «что символизирует» — в тексте прямо не сказано
        if self.is_in_notes(question) or (self._subject.has_whole_notes and question.type in _SHORT_TITLED):
            return False   # весь конспект уже у модели; если темы там нет, она вызовет поиск сама
        if question.passages and question.passages_have_answer:
            return False   # деталь сюжета — ответ в отрывках из текста
        return self._is_risky(question)

    def _is_about_meaning(self, question: Question) -> bool:
        """Смысл произведения. Не про приёмы (метафора, эпитет): их видно в самом тексте."""
        return bool(self._subject.literary and self._rules.asks_meaning(question)
                    and not self._rules.is_about_tropes(question))

    def _is_risky(self, question: Question) -> bool:
        """Вопросы, где модель уверенно ошибается."""
        # любой вопрос на знание (кроме расчётов) сверяем с интернетом
        if self._settings.verify_all_knowledge and not self._rules.is_calculation(question):
            return True
        # варианты-картинки: модель выбирает по памяти и легко путает (Хрущёв ↔ Брежнев)
        if question.options_are_pictures or self._rules.asks_date(question):
            return True
        # тест по произведению, а текста нет: детали сюжета модель выдумывает
        return bool(self._subject.literary) and (question.is_choice or question.type is QuestionType.TEXT)

    # --- запрос ---
    def query(self, question: Question) -> str | None:
        """Запрос для поиска: текст вопроса и варианты."""
        text = without_site_number(question.text.lstrip("…").replace("*", " ")).strip()
        text = _SITE_PHRASES_RE.sub(" ", _BUTTONS_RE.sub("", text)).strip()
        options = self._option_words(question)
        if self._is_empty_title(question, text):
            text += " " + self._row_words(question)
            options = options or [item.text for item in question.rows[0].items]
        if len(text) > 180:
            text = text[-180:].split(" ", 1)[-1]   # не с середины слова («е нашей страны…»)
        # варианты-номера («1», «2») поисковику пусты — их смысл («18 лет», «Лебезятников») в легенде
        parts = [self._context(text), text, *(question.legend.get(option, option) for option in options[:5])]
        return re.sub(r"\s+", " ", " ".join(parts)).strip()[:250] or None

    @staticmethod
    def _is_empty_title(question: Question, text: str) -> bool:
        """Заголовок сопоставления («Описание», «Герой романа») для поисковика пуст — суть в строках."""
        return question.type is QuestionType.MATCH and bool(question.rows) and len(_stems(text)) < 4

    @staticmethod
    def _row_words(question: Question) -> str:
        """Короткие строки (имена, термины) — все сразу; длинные (описания) — только первая."""
        labels = question.row_labels
        return " ".join(labels) if all(len(label) <= 40 for label in labels) else labels[0][:120]

    @staticmethod
    def _option_words(question: Question) -> list[str]:
        if question.options_are_pictures:
            return []   # варианты «Картинка N» в запросе бесполезны — только суть вопроса
        return {
            QuestionType.PAIRS: question.pairs.left,
            QuestionType.GRID: list(question.table.rows),
            QuestionType.ORDER: [card.text for card in question.cards],
            QuestionType.MATCH_DRAG: [card.text for card in question.cards],
        }.get(question.type, question.option_texts)

    def _context(self, text: str) -> str:
        """Произведение или тема, если без них запрос ищет что попало («Какой из них амфотерный?»)."""
        if self._subject.literary and self._subject.literary.lower() not in text.lower():
            return self._subject.literary
        stems = _stems(text)
        is_clear = (set(_stems(self._subject.topic)) & set(stems)
                    or len([stem for stem in stems if stem not in _REF_STOP]) >= 7   # длинный вопрос сам себя описывает
                    or _NAME_INSIDE_RE.search(text))                                 # «архиепископ Варлаам» — точный запрос
        return "" if is_clear else self._subject.topic
