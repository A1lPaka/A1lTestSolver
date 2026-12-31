"""Источники: вкладки, конспекты, PDF, заголовок теста, книги и поиск. Chrome и сайты придуманные."""
import asyncio

import pytest

from fake_chrome import FakeChrome, FakePage, FakeSession, install
from solver.run.event_printer import EventPrinter
from solver.run.settings import Settings
from solver.page import PassagePicker
from solver.questions import Question, QuestionRules
from solver.sources import (
    BookFinder, Chrome, ChromeTab, ImageSearch, LiteraryWork, NotesReader, PdfReader, ReferenceLibrary, TestTitle,
    UnreadablePdf, WebSearch,
)
from solver.sources import notes_reader
from solver.sources.page_scripts import (
    BOOK_CHAPTERS_JS, IMAGE_RESULTS_JS, MAIN_TEXT_JS, PAGE_TEXT_JS, PDF_VIEWER_TEXT_JS, RESULTS_JS,
    WIKISOURCE_LINKS_JS, WIKISOURCE_RESULT_JS,
)

ENGINES = [address.split("{q}")[0] for _, address, _ in Settings().search_engines]
LAMP = "Мастер Тихон зажигал фонарь на старой мельнице каждый вечер. "
FILLER = "Погода стояла ясная, дорога вела через широкое поле к далёкому лесу. " * 8
# Много разных отрывков: редкое слово видно только в большом тексте
WORDS = "озеро ветер парус берег чайка песок лодка камень туман сосна причал якорь маяк волна".split()
BOOK = "\n".join(f"{' '.join(word + str(i) for word in WORDS)}. ".translate(str.maketrans("0123456789", "абвгдежзик")) * 4
                 for i in range(30))
QUESTION = Question.from_page({"type": "single", "text": "Кто зажигал фонарь на мельнице?",
                               "options": [{"id": "a", "text": "Тихон"}, {"id": "b", "text": "Прохор"}]})


def make_pdf(*pages: list[str]) -> bytes:
    """Маленький PDF. Буквы латинские: для русских пришлось бы вкладывать шрифт."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>",
               "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, lines in enumerate(pages):
        text = "BT /F1 12 Tf 14 TL 50 700 Td " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
        objects += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents {5 + 2 * i} 0 R"
                    "/Resources<</Font<</F1 3 0 R>>>>>>", f"<</Length {len(text)}>>stream\n{text}\nendstream"]
    body, places = "%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        places.append(len(body))
        body += f"{number} 0 obj\n{content}\nendobj\n"
    table = "".join(f"{place:010} 00000 n \n" for place in places)
    return (f"{body}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}"
            f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{len(body)}\n%%EOF").encode()


def test_chrome_lists_only_ordinary_tabs(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {"/json/version": {"webSocketDebuggerUrl": "ws://chrome"},
               "/json": [{"id": "1", "type": "page", "title": "Untitled", "url": "file:///C:/%D0%A2%D0%B5%D0%BC%D0%B0.pdf"},
                         {"id": "2", "type": "page", "title": "Панель", "url": "devtools://x"},
                         {"id": "3", "type": "iframe", "title": "Реклама", "url": "https://ads.test"}]}
    monkeypatch.setattr(Chrome, "_get", lambda self, path: answers[path])
    chrome = Chrome(9223)
    chrome.connect()
    assert chrome.ws_url == "ws://chrome"
    assert [tab.name for tab in chrome.tabs()] == ["Тема.pdf"]


class TestLibrary:
    def test_finds_passage_with_rare_words(self) -> None:
        library = ReferenceLibrary(Settings())
        assert library.is_empty and library.add("Конспект", BOOK + LAMP + BOOK)
        found = library.find("Кто зажигал фонарь на мельнице?")
        assert found and "Тихон" in found[0]
        assert library.find("Чему равна скорость света?") == []
        assert library.knows("фонар") and not library.knows("скоро")

    def test_same_text_is_added_once(self) -> None:
        library = ReferenceLibrary(Settings())
        assert [library.add(name, LAMP + FILLER) for name in ("Вкладка", "Викитека")] == [True, False]
        assert library.sources == ["Вкладка"]

    def test_short_text_is_not_added(self) -> None:
        assert not ReferenceLibrary(Settings()).add("Меню", "Войти")

    def test_picker_marks_question_answered_in_notes(self) -> None:
        library = ReferenceLibrary(Settings())
        library.add("Конспект", BOOK + LAMP + BOOK)
        question = Question.from_page({"type": "single", "text": QUESTION.text, "options": [{"id": "a", "text": "Тихон"}]})
        PassagePicker(library, QuestionRules()).pick([question], is_literary=False)
        assert question.passages and question.passages_have_answer


class TestTitles:
    @pytest.mark.parametrize("title, topic", [
        ("Тест по химии: оксиды - Онлайн тест | Сайт", "химии оксиды"),
        ("Большой тест", ""), ("Большой взрыв", "Большой взрыв"), ("Demo Learning System", ""),
    ])
    def test_topic(self, title: str, topic: str) -> None:
        assert TestTitle(title).topic == topic

    def test_opinion(self) -> None:
        assert TestTitle("Кто ты из героев?").is_opinion and not TestTitle("Тест по химии").is_opinion

    def test_work_and_author(self) -> None:
        work = TestTitle("Тест по сказке «Старая мельница», Ветров А. Б. - Пройти онлайн тест").work()
        assert work == LiteraryWork("Старая мельница", "Ветров")
        assert work.query == "Ветров Старая мельница читать полный текст"

    def test_author_from_description(self) -> None:
        assert TestTitle("Тест по сказу «Старая мельница»").work("по сказу А.Б. Ветрова") == LiteraryWork("Старая мельница", "Ветров")

    def test_quotes_are_not_always_a_book(self) -> None:
        assert TestTitle("Тест «Кто ты из героев»").work() is None

    def test_text_of_the_work(self) -> None:
        work = LiteraryWork("Старая мельница")
        assert work.is_in("Жили они у старой мельницы.") and not work.is_in("Старая дорога и новая мельница.")


class TestPdf:
    def test_page_headers_are_removed(self) -> None:
        text, count = PdfReader(Settings(), EventPrinter().tell).extract(make_pdf(*(["Chapter 1", f"page {n}", f"Fact {n} here", "a", "b"] for n in range(1, 5))))
        assert count == 4 and "Fact 3 here" in text and "Chapter" not in text and "page" not in text

    def test_file_from_link(self, capsys: pytest.CaptureFixture) -> None:
        page = FakePage("https://site.test/notes.pdf", file=make_pdf(["The lamp was lit by Tikhon every single evening"]))
        FakeChrome(tabs=[page])
        assert "Tikhon" in asyncio.run(PdfReader(Settings(), EventPrinter().tell).read(page))
        assert "notes.pdf: страниц 1" in capsys.readouterr().out

    def test_broken_file_is_reported(self) -> None:
        page = FakePage("https://site.test/notes.pdf")
        FakeChrome(tabs=[page])
        with pytest.raises(UnreadablePdf, match="сайт ответил 404"):
            asyncio.run(PdfReader(Settings(), EventPrinter().tell).read(page))

    def test_scan_is_reported(self) -> None:
        page = FakePage("https://site.test/scan.pdf", file=make_pdf(["1"], ["2"]))
        FakeChrome(tabs=[page])
        with pytest.raises(UnreadablePdf, match="почти нет текста.*скан"):
            asyncio.run(PdfReader(Settings(), EventPrinter().tell).read(page))

    def test_viewer_on_page(self) -> None:
        page = FakePage("https://site.test/book", scripts={PDF_VIEWER_TEXT_JS: {"pages": 2, "text": "푎11 " + FILLER}})
        assert asyncio.run(PdfReader(Settings(), EventPrinter().tell).read(page)).startswith("a11 ")


def chosen(chrome: FakeChrome) -> list[ChromeTab]:
    return [ChromeTab(page.id, page._title, page.url) for page in chrome.pages]


class TestNotes:
    @staticmethod
    def read(monkeypatch: pytest.MonkeyPatch, *texts: str) -> tuple:
        chrome = install(monkeypatch, FakeChrome(tabs=[FakePage(title=f"Лекция {i}", scripts={PAGE_TEXT_JS: text})
                                                       for i, text in enumerate(texts, 1)]))
        library = ReferenceLibrary(Settings())
        reader = NotesReader("ws://chrome", PdfReader(Settings(), EventPrinter().tell), library, Settings(), EventPrinter().tell)
        asyncio.run(reader.read(chosen(chrome)))
        return reader.finish(), library

    def test_one_bad_tab_does_not_spoil_others(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Одна вкладка зависла, одна пуста, одну закрыли, а посторонняя закрылась посреди чтения. Хорошая прочитана."""
        class Frozen(FakePage):
            async def evaluate(self, js: str, argument: object = None) -> None:
                await asyncio.Event().wait()

        good, frozen, empty = FakePage(title="Хорошая", scripts={PAGE_TEXT_JS: LAMP + FILLER}), Frozen(title="Зависла"), FakePage(title="Пустая")
        closed, stranger = FakePage(title="Закрыта"), FakePage(title="Чужая")
        chrome = install(monkeypatch, FakeChrome(tabs=[stranger, good, frozen, empty, closed]))
        tabs = chosen(chrome)[1:]
        chrome.close_tab(closed.id)
        real_id = notes_reader.tab_id

        async def tab_id(page: FakePage) -> str:
            if page is stranger:
                raise RuntimeError("Target closed")
            return await real_id(page)

        monkeypatch.setattr(notes_reader, "tab_id", tab_id)
        monkeypatch.setattr(notes_reader, "_ANSWER_WAIT", 0.1)
        library = ReferenceLibrary(Settings())
        reader = NotesReader("ws://chrome", PdfReader(Settings(), EventPrinter().tell), library, Settings(), EventPrinter().tell)
        troubles = asyncio.run(asyncio.wait_for(reader.read(tabs), 5))
        assert [(trouble.tab.title, trouble.reason) for trouble in troubles] == [
            ("Зависла", "страница не отвечает"), ("Пустая", "нет текста"), ("Закрыта", "вкладка закрыта")]
        empty.scripts[PAGE_TEXT_JS] = "Второй лист. " + FILLER
        assert asyncio.run(reader.read([troubles[1].tab])) == []    # человек исправил вкладку
        assert "Мастер Тихон" in reader.finish().text and library.sources == ["Хорошая", "Пустая"]

    def test_short_notes_go_whole(self, monkeypatch: pytest.MonkeyPatch) -> None:
        notes, library = self.read(monkeypatch, LAMP + FILLER, "")
        assert notes.is_whole and notes.text.startswith("--- МАТЕРИАЛ (Лекция 1) ---\nМастер Тихон")
        assert library.sources == ["Лекция 1"]

    def test_similar_notes_are_not_lost(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Лекции по одному шаблону почти одинаковы, но нужны все. Лишняя только точная копия."""
        lectures = [LAMP + FILLER + f" Ответ номер {i}: {i * 7}." for i in range(15)]
        _, library = self.read(monkeypatch, *lectures, lectures[0], "Короткий листок: масло для лампы привозят в пятницу.")
        text = "\n".join(library.parts(5000, 10 ** 6))
        assert len(library.sources) == 16 and all(f"Ответ номер {i}: {i * 7}." in text for i in range(15)) and "в пятницу" in text

    def test_long_notes_are_cut(self, monkeypatch: pytest.MonkeyPatch) -> None:
        notes, _ = self.read(monkeypatch, LAMP + FILLER * 40)
        assert not notes.is_whole and notes.text.endswith(" …") and len(notes.text) < 2600


class TestWebSearch:
    def test_limits(self) -> None:
        search = WebSearch(Settings())
        for _ in range(Settings().max_searches):
            assert not search.is_limit_reached
            search.count("запрос")
            assert search.was_used
            search.answer_given()
        assert search.is_limit_reached and not search.was_used


class TestImageSearch:
    @staticmethod
    def find(text: str, *titles: str) -> tuple:
        chrome = FakeChrome({"https://yandex.ru/images": FakePage(scripts={IMAGE_RESULTS_JS: {"text": text, "titles": list(titles)}})})
        return asyncio.run(ImageSearch(Settings()).find(chrome, "https://site.test/1.png")), chrome

    def test_most_frequent_name(self) -> None:
        label, chrome = self.find("Картинка", "Иван Ветров: портрет", "художник Иван Ветров", "Скачать Обои Даром")
        assert "чаще всего: Иван Ветров" in label.text and not chrome.pages

    def test_captcha(self) -> None:
        label, _ = self.find("Подтвердите, что вы не робот")
        assert label.is_captcha and not label.text


@pytest.mark.parametrize("search", ["книга", "картинка"])
def test_stop_while_tab_is_opening_leaves_nothing(monkeypatch: pytest.MonkeyPatch, search: str) -> None:
    """«Стоп», когда вкладка в Chrome уже есть, а её id программа ещё не знает."""
    real_sleep, send = asyncio.sleep, FakeSession.send
    chrome = install(monkeypatch, FakeChrome())

    async def slow_send(self: FakeSession, command: str, params: dict | None = None) -> dict:
        answer = await send(self, command, params)
        if command == "Target.createTarget":
            await real_sleep(0.1)
        return answer

    async def run() -> None:
        find = (BookFinder("ws://chrome", TestBookFinder.WORK, Settings(), lambda event: None).find() if search == "книга"
                else ImageSearch(Settings()).find(chrome, "https://site.test/1.png"))
        work = asyncio.create_task(find)
        while not chrome.pages:
            await real_sleep(0.01)
        work.cancel()
        await asyncio.wait({work})
        assert work.cancelled() and not chrome.pages

    monkeypatch.setattr(FakeSession, "send", slow_send)
    asyncio.run(run())


class TestBookFinder:
    WORK = LiteraryWork("Старая мельница", "Ветров")
    TEXT = "Ветров. Старая мельница. " + LAMP * 50
    WIKISOURCE = "https://ru.wikisource.org/w/"

    def find(self, monkeypatch: pytest.MonkeyPatch, sites: dict[str, FakePage]) -> tuple:
        chrome = install(monkeypatch, FakeChrome(sites))
        return [book.url for book in asyncio.run(BookFinder("ws://chrome", self.WORK, Settings(), EventPrinter().tell).find())], chrome

    @staticmethod
    def book(text: str, **scripts: object) -> FakePage:
        return FakePage(scripts={BOOK_CHAPTERS_JS: {"text": text, "pages": 1, "seconds": 0}, MAIN_TEXT_JS: text, **scripts})

    @staticmethod
    def results(*links: str, address: str = "") -> FakePage:
        hits = [{"title": "Старая мельница", "link": link, "address": address, "text": "читать онлайн"} for link in links]
        return FakePage(scripts={RESULTS_JS: {"hits": hits, "ai": "", "page": ""}})

    def test_hidden_google_link_is_opened(self, monkeypatch: pytest.MonkeyPatch) -> None:
        link, page = "https://www.google.com/goto?url=CAES1", self.book(self.TEXT)
        page.url = "https://b.test/right"   # сюда Google переводит на самом деле
        found, chrome = self.find(monkeypatch, {link: page, ENGINES[0]: self.results(link, address="https://b.test › right")})
        assert found == ["https://b.test/right"] and not chrome.pages

    def test_video_and_engines_are_not_books(self, monkeypatch: pytest.MonkeyPatch) -> None:
        links = ["https://www.youtube.com/1", "https://ya.ru/images", "https://book.ru/right"]
        found, chrome = self.find(monkeypatch, {ENGINES[0]: self.results(*links), links[2]: self.book(self.TEXT)})
        assert found == [links[2]] and not {*links[:2]} & {*chrome.opened}

    def test_wikisource_comes_first(self, monkeypatch: pytest.MonkeyPatch) -> None:
        url = "https://ru.wikisource.org/wiki/mill"
        found, chrome = self.find(monkeypatch, {self.WIKISOURCE: FakePage(scripts={WIKISOURCE_RESULT_JS: [url]}),
                                                url: self.book(self.TEXT)})
        assert found == [url] and len(chrome.opened) == 2 and not chrome.pages

    def test_fork_page_leads_to_author(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fork, right = "https://ru.wikisource.org/wiki/Старая_мельница", "https://ru.wikisource.org/wiki/2"
        links = [["https://ru.wikisource.org/wiki/3", "Мельницы"], [right, "Старая мельница (Ветров)"]]
        found, _ = self.find(monkeypatch, {self.WIKISOURCE: FakePage(scripts={WIKISOURCE_RESULT_JS: [fork]}),
                                           fork: self.book("", **{WIKISOURCE_LINKS_JS: links}), right: self.book(self.TEXT)})
        assert found == [right]

    def test_other_book_is_skipped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        links = ["https://a.test/other", "https://b.test/right"]
        found, _ = self.find(monkeypatch, {ENGINES[0]: self.results(*links),
                                           links[0]: self.book("Ветров. Старая плотина и мельница. " + FILLER * 5),
                                           links[1]: self.book(self.TEXT)})
        assert found == [links[1]]

    def test_plain_text_is_used_if_chapters_fail(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
        links = ["https://a.test/other", "https://b.test/right"]
        other = self.book("", **{BOOK_CHAPTERS_JS: {"text": FILLER * 5, "pages": 7, "seconds": 3}})
        broken = self.book(self.TEXT, **{BOOK_CHAPTERS_JS: RuntimeError("не успела")})
        for first in ([links[1]], links):   # сбой на первой же странице и после удачной сборки другой
            found, _ = self.find(monkeypatch, {ENGINES[0]: self.results(*first),
                                               links[0]: other, links[1]: broken})
            assert found == [links[1]]
        assert "собрал по главам" not in capsys.readouterr().out


@pytest.mark.parametrize("title, name", [
    ("Тест по истории: от колоний - до войн | Сайт тестов", "Тест по истории: от колоний - до войн"),
    ("Тест по химии: оксиды - Онлайн тест | Online Test Pad", "Тест по химии: оксиды"),
    ("Разминка перед экзаменом", ""),
])
def test_test_name_without_site(title: str, name: str) -> None:
    assert TestTitle(title).name == name
