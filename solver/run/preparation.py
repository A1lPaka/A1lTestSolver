"""Подготовка к тесту: конспекты, тема и текст произведения."""
import asyncio

from ..session import TestSubject
from ..sources import BookFinder, Chrome, ChromeTab, LiteraryWork, NotesReader, PdfReader, ReferenceLibrary, TestTitle
from .settings import Settings


class TestPreparation:
    """Собирает всё, что можно узнать до первого вопроса. Не получилось — тест всё равно решается, просто без этого."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, settings: Settings, chrome: Chrome) -> None:
        self._settings = settings
        self._chrome = chrome
        self.subject = TestSubject()                 # о чём тест
        self.library = ReferenceLibrary(settings)    # конспекты и текст произведения
        self.notes = ""                              # что из конспектов вклеить прямо в задание

    async def prepare(self, test_tab: ChromeTab, note_tabs: list[ChromeTab]) -> None:
        await self._read_notes(note_tabs)
        title = TestTitle(test_tab.title)
        work = title.work(await self._chrome.description(test_tab))
        self.subject.topic = title.topic
        self.subject.is_opinion = title.is_opinion
        self._print_mode()
        if work:
            self.subject.literary = work.name
            if self._settings.find_book:
                await self._add_book(work)

    async def _read_notes(self, tabs: list[ChromeTab]) -> None:
        reader = NotesReader(self._chrome.ws_url, PdfReader(self._settings), self.library, self._settings)
        try:
            notes = await reader.read([tab.id for tab in tabs])
        except Exception as error:
            print(f"Не удалось прочитать материалы ({error}), продолжаю без них.")
            return
        self.notes, self.subject.has_whole_notes = notes.text, notes.is_whole

    def _print_mode(self) -> None:
        if self.subject.is_opinion:
            print("Это опрос / тест-личность: правильных ответов нет, поиск в интернете не нужен.")
        if self._settings.persona:
            print("🎭 Режим «в образе»: на вопросы о себе отвечаю " + (
                "своей личностью (без архетипа)" if self._settings.has_own_persona else f"как {self._settings.persona}"))

    async def _add_book(self, work: LiteraryWork) -> None:
        """Находит текст произведения и кладёт его к конспектам."""
        print(f"Ищу текст произведения для справки: {work.query} ...")
        finder = BookFinder(self._chrome.ws_url, work, self._settings)
        try:
            for book in await asyncio.wait_for(finder.find(), self._settings.book_seconds + 60):
                if self.library.add(book.url, book.text):
                    print(f"  📖 взял текст: {book.url} ({len(book.text)} символов)")
                else:
                    print(f"  📖 {book.url}: тот же текст уже есть во вкладке-конспекте — не дублирую")
        except Exception as error:
            print(f"  не удалось найти текст ({error}) — продолжаю без него.")
        if not self.library.sources:
            print("  текст не найден — модель будет отвечать по памяти и поиску.")
