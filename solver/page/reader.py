"""Чтение страницы: какие на ней вопросы и кнопки."""
import logging
from typing import Any

from ..page_js import _ANALYZE_JS
from ..questions import Question, QuestionCleaner, QuestionType
from .question_lines import QuestionLines
from .snapshot import PageButton, PageSnapshot
from .test_page import TestPage


class QuestionReader:
    """Находит вопросы и кнопки. Ничего не нажимает и не решает, что с ними делать."""

    def __init__(self, tab: TestPage) -> None:
        self._tab = tab
        self._cleaner = QuestionCleaner()
        self._picture_texts: dict[str, str] = {}                      # ключ вопроса → текст, прочитанный с картинки
        self._joined_pairs: list[tuple[list[str], list[str]]] = []    # пары, которые уже соединяли: исходные тексты
        self.question_lines = QuestionLines()   # тексты всех увиденных вопросов: по ним результат отличают от условия
        self.is_quiet = False        # не писать в лог, что видно на странице
        self._told: list[str] = []   # что о странице уже записано в лог
        self.reading_number = 0   # какой это по счёту взгляд: из него делаются метки элементов, чтобы не повторялись

    async def read(self) -> PageSnapshot:
        """Когда фрейм с тестом известен — только он; если там пусто (тест перешёл в другой фрейм
        или закончился) — все фреймы, кроме рекламы. Фрейм теста известен после первого ответа."""
        if self._tab.live_test_frame is not None:
            snapshot = await self._read_frames([self._tab.live_test_frame])
            if not snapshot.is_empty:
                self._tell_changes(snapshot)
                return snapshot
        snapshot = await self._read_frames(self._tab.frames())
        # в скрытых частях бывают и чаты сайта, поэтому заглядываем туда, только когда на самой странице вопросов нет
        shadows = [] if snapshot.questions else await self._tab.shadows()
        if shadows:
            snapshot = snapshot.joined(await self._read_frames(shadows))
        self._tell_changes(snapshot)
        return snapshot

    def _tell_changes(self, snapshot: PageSnapshot) -> None:
        """Страницу читаем несколько раз в секунду, поэтому в лог идёт только то, что изменилось."""
        lines = snapshot.describe()
        if self.is_quiet or lines == self._told:
            return
        fresh = [line for line in lines[1:] if line not in self._told]
        same = len(lines) - 1 - len(fresh)
        self._told = lines
        logging.info("👁️ %s", "\n".join([lines[0], *fresh, *([f"без изменений вопросов: {same}"] if same else [])]))

    def remember_picture_text(self, question: Question, text: str) -> None:
        """Вопрос прочитан с картинки: при следующих взглядах сразу подставляем текст. Пусто — прочитать не вышло."""
        self._picture_texts[question.key] = text
        self._use_picture_text(question)

    def is_picture_tried(self, question: Question) -> bool:
        """Картинку этого вопроса уже пробовали прочитать."""
        return question.key in self._picture_texts

    def remember_pairs(self, left: list[str], right: list[str]) -> None:
        """Запоминает тексты пар до соединения: потом сайт допишет к ним номера."""
        if (left, right) not in self._joined_pairs:
            self._joined_pairs.append((left, right))

    async def _read_frames(self, frames: list) -> PageSnapshot:
        self.reading_number += 1
        prefix = f"q{self.reading_number}f"
        results = await self._tab.run_in_frames(frames, _ANALYZE_JS, lambda i: f"{prefix}{i}_", timeout=6)
        snapshot = PageSnapshot()
        for frame, found in zip(frames, results):
            if not found:
                continue
            snapshot.questions += self._questions(found["questions"], frame)
            snapshot.next_buttons += [PageButton.from_page(data, frame) for data in found["nav"]]
            snapshot.final_buttons += [PageButton.from_page(data, frame) for data in found["final"]]
            snapshot.menu += [PageButton.from_page(data, frame) for data in found.get("menu", [])]
            snapshot.counter = snapshot.counter or found.get("counter") or ""
        return snapshot

    def _questions(self, found: list[dict[str, Any]], frame: Any) -> list[Question]:
        questions = self._cleaner.clean([Question.from_page(data, frame) for data in found])
        for question in questions:
            self._restore_pair_texts(question)
            question.key = question.make_key()   # до текста с картинки: иначе ключ одного вопроса менялся бы
            self._use_picture_text(question)
            self.question_lines.remember(question)
        return questions

    def _use_picture_text(self, question: Question) -> None:
        text = self._picture_texts.get(question.key)
        if text:
            question.use_text_from_picture(text)

    def _restore_pair_texts(self, question: Question) -> None:
        """«Лапласа¹», «∇²φ = 0¹»: номер дописал сайт после соединения — возвращаем исходный текст."""
        if question.type is not QuestionType.PAIRS:
            return
        now = question.pairs.left + question.pairs.right
        for left, right in self._joined_pairs:
            was = left + right
            if len(now) == len(was) and all(old in new and len(new) <= len(old) + 4 for new, old in zip(now, was)):
                question.pairs.left, question.pairs.right = left, right
                return
