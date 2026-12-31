"""Подготовка к тесту: конспекты, тема и текст произведения."""
import asyncio

from ..events import HumanChoice, HumanPlace, Listener, Note
from ..session import TestSubject
from ..sources import (
    BookFinder, Chrome, ChromeTab, LiteraryWork, NotesReader, NoteTrouble, PdfReader, ReferenceLibrary, TestTitle,
)
from .human_question import HumanQuestion
from .persona_notes import PersonaNotes
from .settings import Settings


class TestPreparation:
    """Собирает всё, что можно узнать до первого вопроса. Не прочитался конспект — ждёт решения человека,
    не нашлось остальное — тест решается без этого."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, settings: Settings, chrome: Chrome, human: HumanQuestion, tell: Listener) -> None:
        self._settings = settings
        self._human = human
        self._tell = tell
        self._chrome = chrome
        self.subject = TestSubject()                 # о чём тест
        self.library = ReferenceLibrary(settings)    # конспекты и текст произведения
        self.notes = ""                              # что из конспектов вклеить прямо в задание
        self.persona_notes = ""                      # справка о персонаже, в образе которого отвечаем

    async def prepare(self, test_tab: ChromeTab, note_tabs: list[ChromeTab]) -> None:
        await self._read_notes(note_tabs)
        title = TestTitle(test_tab.title)
        work = title.work(await self._chrome.description(test_tab))
        self.subject.topic = title.topic
        self.subject.title = title.name
        self.subject.is_opinion = title.is_opinion
        self._tell_mode()
        if self._settings.needs_persona_notes:
            await self._read_about_persona()
        if work:
            self.subject.literary = work.name
            if self._settings.needs_book_text:
                await self._add_book(work)

    async def _read_notes(self, tabs: list[ChromeTab]) -> None:
        reader = NotesReader(self._chrome.ws_url, PdfReader(self._settings, self._tell), self.library, self._settings,
                             self._tell)
        troubles = await reader.read(tabs) if tabs else []
        while troubles and await self._ask_about(troubles) is HumanChoice.RETRY:
            troubles = await reader.read([trouble.tab for trouble in troubles])
        for trouble in troubles:
            self._tell(Note(f"Продолжаю без конспекта «{trouble.tab.name}»: так решил человек."))
        notes = reader.finish()
        self.notes, self.subject.has_whole_notes = notes.text, notes.is_whole

    async def _ask_about(self, troubles: list[NoteTrouble]) -> HumanChoice:
        """Без конспекта ответы были бы хуже, а человек бы об этом не узнал: пусть решит сам."""
        reasons = "\n".join(f"«{trouble.tab.name}»: {trouble.reason}." for trouble in troubles)
        return await self._human.ask(
            f"Конспект не прочитан.\n{reasons}\nИсправьте вкладку и нажмите «{HumanChoice.RETRY.value}» "
            f"или решайте без него.", HumanPlace.NOTES, troubles[0].tab.id, (HumanChoice.RETRY, HumanChoice.SKIP))

    def _tell_mode(self) -> None:
        if self.subject.is_opinion:
            self._tell(Note("Это опрос / тест-личность: правильных ответов нет, поиск в интернете не нужен."))
        if self._settings.persona:
            self._tell(Note("🎭 Режим «в образе»: на вопросы о себе отвечаю " + (
                "своей личностью (без архетипа)" if self._settings.has_own_persona else f"как {self._settings.persona}")))

    async def _read_about_persona(self) -> None:
        self._tell(Note("Спрашиваю у Google, кто этот персонаж ..."))
        self.persona_notes = await PersonaNotes(self._settings).find(self._chrome.ws_url)
        self._tell(Note(f"🎭 Справка о персонаже:\n{self.persona_notes}" if self.persona_notes else
                        "Справки о персонаже нет: модель сыграет его по памяти."))

    async def _add_book(self, work: LiteraryWork) -> None:
        """Находит текст произведения и кладёт его к конспектам."""
        self._tell(Note(f"Ищу текст произведения для справки: {work.query} ..."))
        finder = BookFinder(self._chrome.ws_url, work, self._settings, self._tell)
        try:
            for book in await asyncio.wait_for(finder.find(), self._settings.book_seconds + 60):
                if self.library.add(book.url, book.text):
                    self._tell(Note(f"📖 взял текст: {book.url} ({len(book.text)} символов)"))
                else:
                    self._tell(Note(f"📖 {book.url}: тот же текст уже есть во вкладке-конспекте — не дублирую"))
        except Exception as error:
            self._tell(Note(f"не удалось найти текст ({error}) — продолжаю без него."))
        if not self.library.sources:
            self._tell(Note("текст не найден — модель будет отвечать по памяти и поиску."))
