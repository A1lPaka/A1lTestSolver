"""Память теста: что отвечено, что не получилось и что пропущено."""
import logging
import re
from dataclasses import dataclass

from ..page import PageSnapshot
from ..questions import Question, QuestionType

_FAILS_TO_SKIP = 3
_NUMBER_RE = re.compile(r"^\W*(?:(?:вопрос|задание|задача)\s*)?№?\s*(\d{1,3})\s*[.):]", re.I)


@dataclass
class AnswerRecord:
    """Один поставленный ответ: строка будущего отчёта."""
    type: QuestionType
    question: str
    values: list[str]
    was_searched: bool     # перед ответом искали в интернете
    after: str = ""        # что было после ответа: нажата «Далее», вопрос сменился сам


class AnswerBook:
    """Ведёт список вопросов теста. Вопросы узнаёт по ключу: на странице они каждый раз находятся заново."""

    def __init__(self) -> None:
        self.answers: dict[str, list[str]] = {}   # ключ вопроса → поставленный ответ
        self.log: list[AnswerRecord] = []         # ответы по порядку: для отчёта
        self.stuck: set[str] = set()              # вопросы, где answer не сработал — ставить через click
        self.last_action_failed = False           # последний ответ или клик не удался: на следующем шаге модель думает
        self._skipped: set[str] = set()           # вопросы, которые скрипт пропустил после трёх неудач
        self._times_seen_skipped: dict[str, int] = {}
        self._fails: dict[str, int] = {}          # сколько раз подряд ответ не встал
        self._leave_tries: dict[str, int] = {}    # сколько раз модель пыталась уйти, не ответив
        self._site_numbers: set[str] = set()      # «3» из «Вопрос 3 из 10»: на какие номера уже ответили

    def is_answered(self, question: Question) -> bool:
        if question.key in self._skipped:
            return True
        if self._fails.get(question.key):
            return False   # последний ответ встал не целиком (часть галочек) — вопрос ещё не готов
        return question.key in self.answers or question.is_answered

    def unanswered(self, snapshot: PageSnapshot) -> list[Question]:
        return [question for question in snapshot.questions if not self.is_answered(question)]

    def unseen_number(self, snapshot: PageSnapshot) -> str:
        """Номер вопроса на экране, если на него ещё не отвечали, а скрипт его не распознал. Иначе ''."""
        number = "" if snapshot.questions else snapshot.counter
        return number if number and self._site_numbers and number not in self._site_numbers else ""

    def is_foreign(self, question: Question) -> bool:
        """Сайт считает вопрос отвеченным, а программа на вопрос с таким номером не отвечала."""
        return bool(question.site_number) and question.site_number not in self._site_numbers and question.key not in self.answers

    @property
    def answered_numbers(self) -> set[str]:
        """Номера вопросов, на которые уже ответили: по ним в меню видно, что открывать незачем."""
        found = [_NUMBER_RE.match(record.question) for record in self.log]
        return self._site_numbers | {number[1] for number in found if number}

    # --- удачи и неудачи ---
    def add_answer(self, question: Question, values: list[str], was_searched: bool) -> AnswerRecord:
        """Возвращает запись для отчёта: в неё потом дописывают, что было после ответа."""
        self._fails.pop(question.key, None)
        self.answers[question.key] = values
        if question.site_number:
            self._site_numbers.add(question.site_number)
        record = AnswerRecord(question.type, question.text, values, was_searched)
        self.log.append(record)
        return record

    def add_fail(self, question: Question) -> bool:
        """True — это уже третья неудача подряд: дальше будет только бесконечный повтор."""
        self._fails[question.key] = self._fails.get(question.key, 0) + 1
        return self._fails[question.key] >= _FAILS_TO_SKIP

    def may_leave(self, question: Question) -> bool:
        """Можно ли уйти, не ответив. Дважды отказываем; если вопрос распознан ошибочно, с третьего раза пропускаем."""
        self._leave_tries[question.key] = self._leave_tries.get(question.key, 0) + 1
        return self._leave_tries[question.key] > 2

    # --- пропущенные вопросы ---
    def skip(self, question: Question) -> None:
        self._skipped.add(question.key)

    def skipped_on(self, snapshot: PageSnapshot) -> list[Question]:
        """Пропущенные вопросы, которые так и остались на странице без ответа."""
        return [question for question in snapshot.questions if question.key in self._skipped and not question.is_answered]

    @property
    def is_started(self) -> bool:
        """С тестом уже работали: ответили или пробовали ответить."""
        return bool(self.answers or self._skipped)

    def return_skipped(self, snapshot: PageSnapshot) -> None:
        """Пропуск не помог: сайт без ответа дальше не пускает — возвращаем вопрос, ответ через click."""
        still_here = [q for q in snapshot.questions if q.key in self._skipped and not q.is_answered]
        if still_here and not self.unanswered(snapshot) and self._times_seen_skipped.get(still_here[0].key):
            for question in still_here:
                self._skipped.discard(question.key)
                self._fails[question.key] = 0
                self.stuck.add(question.key)
            logging.info("↩️  Пропущенный вопрос всё ещё на экране (без ответа дальше не пустит) — возвращаю его.")
        for question in still_here:
            self._times_seen_skipped[question.key] = self._times_seen_skipped.get(question.key, 0) + 1
