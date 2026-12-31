"""Чистка списка вопросов: сайт часто показывает лишнее, и его легко принять за вопрос."""
import re

from ..page_phrases import NOT_CONTINUE_RE, RESULT_PAGE_RE, SCORE_RE
from ..text import _norm
from .question import Question, QuestionType, Table

_HINT_ONLY_RE = re.compile(r"^\W*(выберите|отметьте|укажите)\s+(один|одно|несколько|все|\d+)\s+(вариант|ответ)\w*\W*$", re.I)
_REQUIRED_COUNT_RE = re.compile(r"(выберите|отметьте|укажите)\s+(\d+)\s+(вариант|ответ|правильн)", re.I)
_MOVE_BUTTON_RE = re.compile(r"\W*(вверх|вниз|выше|ниже|up|down|move up|move down|[↑↓▲▼⬆⬇])\W*", re.I)
_RETRY_BUTTON_RE = re.compile(r"пройти|начать|в начало|на главную|поделиться", re.I)
_REVIEW_FILTER_RE = re.compile(r"^(все|всё|ошибки|верные|неверные|правильно|неправильно|правильные|неправильные|пропущенные)(\W+\d+\W*)?$", re.I)
# «№ 1 Ваш ответ 3 — верный 3» — строки разбора
_REVIEW_LINE_RE = re.compile(r"ваш ответ\b.*\b(?:верн|правильн)", re.I)
_AD_REPORT_RE = re.compile(r"реклама закрывает|неприемлемая реклама|просмотрено несколько раз", re.I)
_OPTIONS_LABEL_RE = re.compile(r"(?<=[?!.:…])\s*Варианты?\s+ответ(?:а|ов)\s*:?\s*$", re.I)   # подпись над вариантами
_CREDITS_RE = re.compile(r"\s*(Автор|Источник|Теги|Категория)\s*:.*$", re.I)


class QuestionTextCleaner:
    """Убирает из текста вопроса то, что к вопросу не относится: шапку сайта, соседние задания, подписи."""

    def clean(self, text: str) -> str:
        text = (text or "").strip()
        for step in (self._drop_site_header, self._drop_previous_tasks, self._drop_service_labels,
                     self._drop_previous_numbers, self._drop_credits):
            text = step(text)
        return text

    @staticmethod
    def _drop_site_header(text: str) -> str:
        """Меню, таймер и «1 из 8» перед вопросом."""
        counters = list(re.finditer(r"\b\d+\s*(?:из|/|of)\s*\d+\b", text))
        if counters and re.search(r"\d\d:\d\d|Вход|Тесты|Меню|Главная", text[:counters[-1].start()]):
            rest = text[counters[-1].end():].strip()
            if len(rest) >= 8:
                return rest
        return text

    @staticmethod
    def _drop_previous_tasks(text: str) -> str:
        """Над вопросом прихватились вступление и соседние задания — оставляем с последнего «Задание N.»."""
        tasks = list(re.finditer(r"(?:^|(?<=[\s.!?…]))(?:Задание|Вопрос|Задача)\s*№?\s*\d{1,3}\s*[.:)]\s*(?=\S)", text))
        if tasks and tasks[-1].start() > 0 and len(text) - tasks[-1].end() >= 12:
            return text[tasks[-1].start():]
        return text

    @staticmethod
    def _drop_service_labels(text: str) -> str:
        """«Тип ответа: Одиночный выбор…», «Отвеченный ранее вопрос…», «Тест 2 Вопрос 1 из 10 ПРОПУЩЕНО: 0 Вопрос: …»."""
        short = re.sub(r"\s*(?:Тип (?:ответа|вопроса)\s*:|Отвеченный ранее вопрос|Вы можете изменить (?:ваш|свой) ответ).*$",
                       "", text, flags=re.S)
        short = re.sub(r"^(?:.*?\b\d+\s*(?:из|/)\s*\d+.{0,40}?)?Вопрос\s*:\s*", "", short, flags=re.S).strip()
        short = _OPTIONS_LABEL_RE.sub("", short)
        return short if len(short) >= 8 else text

    @staticmethod
    def _drop_previous_numbers(text: str) -> str:
        """«3. Прошлый вопрос… 4. Этот вопрос»: оставляем последний."""
        first = re.match(r"(\d{1,3})\s*[.)]\s", text)
        if not first:
            return text
        following = list(re.finditer(rf"\s{int(first[1]) + 1}\s*[.)]\s+(?=[А-ЯЁA-Z«])", text))
        if following and len(text) - following[-1].end() >= 12:
            return text[following[-1].start():].strip()
        return text

    @staticmethod
    def _drop_credits(text: str) -> str:
        """«Автор: … Источник: …»."""
        short = _CREDITS_RE.sub("", text).strip()
        return short if len(short) >= 5 else text


class QuestionCleaner:
    """Из всего, что нашлось во фрейме, оставляет настоящие вопросы и приводит их в порядок."""

    def __init__(self) -> None:
        self._text_cleaner = QuestionTextCleaner()

    def clean(self, questions: list[Question]) -> list[Question]:
        questions = self._merge_service_fields(questions)
        for question in questions:
            self._read_required_count(question)
        questions = [question for question in questions if not self._is_result_screen(question)
                     and not any(_AD_REPORT_RE.search(text) for text in question.option_texts)]   # жалоба на рекламу
        questions = self._drop_move_buttons(self._drop_duplicate_drag(questions))
        questions = self._drop_duplicate_fields(questions)
        for question in questions:
            text = "Вопрос на картинке" if question.picture.holds_question else self._text_cleaner.clean(question.text)
            question.text = text
            question.full_text = self._text_cleaner.clean(question.full_text)
            self._drop_legend_from_labels(question)
            self._turn_into_table(question)
        return questions

    @staticmethod
    def _merge_service_fields(questions: list[Question]) -> list[Question]:
        """WebAsk: «2 Легкоатлетический вид… Выберите 2 варианта» приходит как поле ввода (служебное поле
        карточки) и варианты с текстом «Выберите несколько вариантов». Склеиваем в один вопрос с вариантами."""
        merged: list[Question] = []
        for question in questions:
            previous = merged[-1] if merged else None
            if previous and QuestionCleaner._is_service_field_of(previous, question):
                question.text, question.full_text = previous.text, previous.full_text
                merged[-1] = question
            else:
                merged.append(question)
        return merged

    @staticmethod
    def _is_service_field_of(previous: Question, question: Question) -> bool:
        """previous — поле «Поиск» или «Другое» в карточке вопроса question."""
        if not question.is_choice or previous.type is not QuestionType.TEXT:
            return False
        if len(previous.fields) != 1 or previous.fields[0].is_slider:
            return False
        start = _norm(previous.text)
        same_text = len(start) > 10 and _norm(question.text).startswith(start[:60])
        return bool(_HINT_ONLY_RE.match(question.text)) or same_text

    @staticmethod
    def _read_required_count(question: Question) -> None:
        """«Выберите 2 варианта»: запоминаем, сколько нужно выбрать."""
        found = _REQUIRED_COUNT_RE.search(question.text)
        if found and question.is_choice:
            question.required_count = int(found[2])
            if question.required_count > 1:
                question.type = QuestionType.MULTI

    @staticmethod
    def _is_result_screen(question: Question) -> bool:
        """«Верных ответов: 20 из 20» и кнопки «Показать ответы | Пройти ещё раз» — экран результата, не вопрос."""
        texts = question.option_texts
        if not question.is_choice or not texts:
            return False
        is_filter = all(_REVIEW_FILTER_RE.search(text) for text in texts)
        if is_filter and any(re.search(r"\d|^ошибки", text, re.I) for text in texts):
            return True   # «Ошибки · 4 | Все» над разбором ответов
        if all(_REVIEW_LINE_RE.search(text) for text in texts):
            return True
        if not all(NOT_CONTINUE_RE.search(text) or _RETRY_BUTTON_RE.search(text) for text in texts):
            return False
        return bool(RESULT_PAGE_RE.search(question.text) or SCORE_RE.search(question.text) or len(texts) <= 3)

    @staticmethod
    def _drop_duplicate_drag(questions: list[Question]) -> list[Question]:
        """Сопоставление списками и тот же блок, распознанный ещё и как перетаскивание: сайт даёт оба способа
        (onlinetestpad). Списки надёжнее — перетаскивание убираем."""
        lists = [{_norm(label) for label in question.row_labels} for question in questions if question.has_lists]

        def is_duplicate(question: Question) -> bool:
            places = {_norm(place.text) for place in question.places}
            return question.type is QuestionType.MATCH_DRAG and bool(places) and any(
                len(places & labels) >= max(2, 0.6 * len(places)) for labels in lists)
        return [question for question in questions if not is_duplicate(question)]

    @staticmethod
    def _drop_move_buttons(questions: list[Question]) -> list[Question]:
        """Кнопки «Вверх | Вниз» у строк списка «расставьте по порядку» — не отдельные вопросы.
        Настоящий вопрос с такими ответами («Куда направлена сила?») остаётся: у него свой текст."""
        ordered = {_norm(question.text) for question in questions if question.type is QuestionType.ORDER}

        def is_buttons(question: Question) -> bool:
            return (question.is_choice and _norm(question.text) in ordered and bool(question.options)
                    and all(_MOVE_BUTTON_RE.fullmatch(text) or not text.strip() for text in question.option_texts))
        return [question for question in questions if not is_buttons(question)]

    @staticmethod
    def _drop_duplicate_fields(questions: list[Question]) -> list[Question]:
        """Поле ввода в карточке вопроса с вариантами («Другое») — не отдельный вопрос: текст у них одинаковый."""
        others = {_norm(question.text) for question in questions if question.type is not QuestionType.TEXT}
        return [question for question in questions
                if question.type is not QuestionType.TEXT or _norm(question.text) not in others]

    @staticmethod
    def _drop_legend_from_labels(question: Question) -> None:
        """Расшифровка номера из той же строки таблицы — не часть подписи строки."""
        for code, meaning in question.legend.items():
            pattern = rf"\s*{re.escape(code)}\s*[).:\-—–]?\s*{re.escape(meaning[:30])}.*$"
            for row in question.rows:
                row.label = re.sub(pattern, "", row.label).strip() or row.label

    @staticmethod
    def _turn_into_table(question: Question) -> None:
        """Варианты «AB = CD: Следует», «AB = CD: Противоречит», «AC = BD: Следует»… — это таблица:
        в каждой строке выбрать один столбец."""
        if not question.is_choice or len(question.options) < 4:
            return
        rows: dict[str, dict[str, int]] = {}
        for index, text in enumerate(question.option_texts):
            found = re.match(r"^(.+?)\s*[:—|]\s+(.+)$", text)
            if not found:
                return
            rows.setdefault(found[1].strip(), {})[found[2].strip()] = index
        columns = {column for row in rows.values() for column in row}
        if len(rows) < 2 or len(columns) < 2 or any(set(row) != columns for row in rows.values()):
            return
        question.type = QuestionType.GRID
        question.table = Table(rows, list(next(iter(rows.values()))))
        question.is_answered = all(any(question.options[i].selected for i in row.values()) for row in rows.values())
