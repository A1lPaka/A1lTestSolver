"""Ход теста без браузера: память об ответах, номера вопросов, поиск, кнопки и неудачные ответы."""
import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import async_playwright

from solver.answers import WRITER_CLASSES, AnswerError
from solver.events import AnswerGiven, HelpNeeded, HumanDone, HumanNeeded, Listener
from solver.page import PageButton, PageSnapshot, TestPage
from solver.page_js import _PROGRESS_JS
from solver.questions import Question, QuestionRules, QuestionType
from solver.run.settings import Settings
from solver.session import TestSession
from solver.session.answer_book import AnswerBook
from solver.session.answerer import Answerer
from solver.session.navigator import Navigator
from solver.session.numbering import find_by_number
from solver.session.search_hints import SearchHints
from solver.session.search_planner import SearchPlanner
from solver.session.subject import TestSubject
from solver.sources import ReferenceLibrary, Source, SourceKind, VoteCounter, WebSearch


def choice(text: str, *options: str) -> Question:
    question = Question.from_page({"type": "single", "text": text,
                                   "options": [{"id": f"o{i}", "text": option} for i, option in enumerate(options)]})
    question.key = question.make_key()
    return question


def test_every_question_type_has_one_writer() -> None:
    types = [question_type for writer in WRITER_CLASSES for question_type in writer.types]
    assert sorted(types, key=lambda t: t.value) == sorted(QuestionType, key=lambda t: t.value)


class TestAnswerBook:
    def test_failed_question_is_not_answered(self) -> None:
        book, question = AnswerBook(), choice("Столица?", "Рим", "Осло")
        question.is_answered = True   # часть галочек встала, и на странице вопрос выглядит отвеченным
        assert [book.add_fail(question) for _ in range(3)] == [False, False, True]
        assert not book.is_answered(question)
        book.add_answer(question, ["Рим"], was_searched=False)
        assert book.is_answered(question)

    def test_skipped_question_returns_if_site_does_not_let_go(self) -> None:
        book, question = AnswerBook(), choice("Столица?", "Рим", "Осло")
        snapshot = PageSnapshot([question])
        book.skip(question)
        book.return_skipped(snapshot)
        assert book.is_answered(question)       # на первый раз даём странице уйти дальше
        book.return_skipped(snapshot)
        assert not book.is_answered(question) and question.key in book.stuck

    def test_leaving_is_refused_twice(self) -> None:
        book, question = AnswerBook(), choice("Столица?", "Рим")
        assert [book.may_leave(question) for _ in range(3)] == [False, False, True]

    def test_unseen_question_number(self) -> None:
        book, question = AnswerBook(), choice("Столица?", "Рим")
        question.site_number = "3"
        book.add_answer(question, ["Рим"], was_searched=False)
        assert book.unseen_number(PageSnapshot(counter="4")) == "4"
        assert book.unseen_number(PageSnapshot(counter="3")) == ""


class TestNumbering:
    def test_number_from_site(self) -> None:
        questions = [choice("12. Столица Италии?", "Рим"), choice("13. Столица Норвегии?", "Осло")]
        assert [find_by_number(questions, n) for n in (2, 13, 40)] == [2, 2, None]

    def test_answer_to_next_question_is_rejected(self) -> None:
        questions = [choice("Столица Италии?", "Рим", "Осло")]
        assert find_by_number(questions, 5, ["Рим"]) == 1
        assert find_by_number(questions, 5, ["фотосинтез"]) is None


class TestSearchPlanner:
    @staticmethod
    def planner(**subject: Any) -> SearchPlanner:
        return SearchPlanner(TestSubject(**subject), QuestionRules(), ReferenceLibrary(Settings()), Settings())

    def test_topic_helps_only_short_question(self) -> None:
        planner = self.planner(topic="Химия оксиды")
        assert planner.query(choice("3. Какой амфотерный?", "ZnO", "CaO")) == "Химия оксиды Какой амфотерный? ZnO CaO"
        assert planner.query(choice("Когда архиепископ Варлаам умер?", "1500")).startswith("Когда")

    def test_opinion_and_calculation_are_not_searched(self) -> None:
        assert self.planner(is_opinion=True).required_query(choice("Любимый цвет?", "красный", "синий")) is None
        assert self.planner().required_query(choice("Сколько будет 12 + 30?", "42", "43")) is None

    def test_order_is_searched_by_its_cards(self) -> None:
        order = Question.from_page({"type": "order", "text": "Расставьте правителей по времени правления",
                                    "items": [{"text": "Ветров", "id": "1"}, {"text": "Лесной", "id": "2"}]})
        assert "Ветров Лесной" in self.planner().required_query(order)
        assert self.planner(has_whole_notes=True).required_query(order) is None

    def test_stress_has_own_query(self) -> None:
        assert self.planner().required_query(choice("Где верно ударение?", "квАртал", "квартАл")) == "ударение в слове квартал"


def test_search_confirms_stress() -> None:
    hints, question = SearchHints(QuestionRules()), choice("Где верно ударение?", "квАртал", "квартАл")
    source = Source("slovar.test", SourceKind.SITE, "", "Правильно: кварта́л, ударение на второй слог")
    hints.remember_verdict(question, VoteCounter(hints.evidence([question], "ударение")).count([source]))
    assert hints.confirmed_stress(question) == "квартАл"


class FakeReader:
    """Вместо чтения страницы: отдаёт снимки по очереди, последний повторяет."""

    def __init__(self, *snapshots: PageSnapshot) -> None:
        self._snapshots = list(snapshots)

    async def read(self) -> PageSnapshot:
        return self._snapshots.pop(0) if len(self._snapshots) > 1 else self._snapshots[0]


class FakeWaiter:
    def button_pressed(self) -> None:
        pass

    def answer_given(self) -> None:
        pass


class FakeMouse:
    def __init__(self) -> None:
        self.clicked: list[str] = []

    async def click(self, frame: Any, element_id: str, what: str = "") -> str:
        self.clicked.append(element_id)
        return ""


def test_navigator_never_presses_final_button() -> None:
    question = choice("Столица?", "Рим")
    question.is_answered = True
    last = PageSnapshot([question], final_buttons=[PageButton("Сдать тест", "final")])
    mouse, book = FakeMouse(), AnswerBook()
    navigator = Navigator(TestPage(), FakeReader(last), FakeWaiter(), mouse, book, Settings())
    assert "видна финальная кнопка «Сдать тест»" in asyncio.run(navigator.go_on(question, last))
    assert not mouse.clicked


class FakeFrame:
    """Фрейм, где есть только необычные кнопки. Счётчик — «Вопрос N из M» на странице."""

    def __init__(self, *texts: str, progress: list[int] | None = None) -> None:
        self._buttons = [{"id": f"c{i}", "text": text} for i, text in enumerate(texts)]
        self._progress = progress
        self.clicked: list[str] = []

    async def evaluate(self, script: str) -> Any:
        return self._progress if script == _PROGRESS_JS else self._buttons

    def locator(self, selector: str) -> Any:
        text = next(button["text"] for button in self._buttons if button["id"] in selector)

        async def click(timeout: int) -> None:
            self.clicked.append(text)

        return SimpleNamespace(first=SimpleNamespace(click=click))


@pytest.mark.parametrize("texts, counter, progress, clicked", [
    (["Готово"], "", None, []), (["Done"], "", None, []),
    (["Готово"], "10", [10, 10], []), (["Готово"], "3", [3, 10], ["Готово"]),
    (["Проверить пересечение", "Готово"], "", None, ["Проверить пересечение"]),
])
def test_done_button_is_final_without_more_questions(monkeypatch: pytest.MonkeyPatch, texts: list[str], counter: str,
                                                     progress: list[int] | None, clicked: list[str]) -> None:
    frame, tab, snapshot = FakeFrame(*texts, progress=progress), TestPage(), PageSnapshot(counter=counter)
    monkeypatch.setattr(TestPage, "live_test_frame", frame)

    async def everywhere(self: TestPage, script: str) -> list:
        return [await frame.evaluate(script)]

    monkeypatch.setattr(TestPage, "run_everywhere", everywhere)
    navigator = Navigator(tab, FakeReader(snapshot), FakeWaiter(), FakeMouse(), AnswerBook(), Settings())
    assert asyncio.run(navigator.press_continue(snapshot)) == bool(clicked) and frame.clicked == clicked
    assert bool(snapshot.final_buttons) == (texts[-1] not in clicked)


class FakeWriter:
    """Принимает только перечисленные варианты."""
    types = (QuestionType.SINGLE,)

    def __init__(self, *accepted: str) -> None:
        self._accepted = accepted

    async def write(self, question: Question, values: list[str]) -> None:
        if values[0] not in self._accepted:
            raise AnswerError(f"Вариант «{values[0]}» не найден.")


class FakeNavigator:
    async def go_on(self, question: Question, before: PageSnapshot) -> str:
        return ""


class FakeMissed:
    async def number_to_wait(self, snapshot: PageSnapshot) -> str:
        return ""


MISSED = "<p>2. Нажмите на рисунке на хвост кота.</p><svg width=50 height=50></svg>"
KNOWN = "<p>2. Сколько хвостов у кота?</p><label><input type=radio name=b>1</label><label><input type=radio name=b>2</label>"


async def play_first_question(second: str, button: str, then: Callable[[TestSession, list], Awaitable[None]]) -> None:
    """Модель отвечает на первый вопрос, а second — второй вопрос той же страницы."""
    events: list = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        settings = Settings(ai_mode=False, auto_advance_wait=0.2, next_question_wait=1)
        session = TestSession(settings, TestSubject(), ReferenceLibrary(settings), events.append)
        session.tab.browser, session.tab.page = browser, await browser.new_page()
        await session.tab.page.set_content(
            "<main><section><p>1. Сколько ног у кота?</p><label><input type=radio name=a>3</label>"
            f"<label><input type=radio name=a>4</label></section><section>{second}</section>{button}</main>")
        await session.wait_for_human()
        await session.observe()
        assert "ответ поставлен" in (await session.answer(1, ["4"])).extracted_content
        await then(session, events)
        await browser.close()


@pytest.mark.parametrize("second, warnings", [
    (MISSED, ["2"]),
    (KNOWN, []),
    ("", []),
])
def test_model_warns_about_missed_question_once(second: str, warnings: list[str]) -> None:
    """Последняя страница: ждать нечего, «Сдать тест» и так нажимает человек."""
    async def then(session: TestSession, events: list) -> None:
        for _ in range(2):
            await session.wait_for_human()
            await session.observe()
        assert [event.text.split()[1] for event in events if isinstance(event, HelpNeeded)] == warnings
        assert not any(isinstance(event, HumanNeeded) for event in events)
    asyncio.run(play_first_question(second, "<button>Сдать тест</button>", then))


def test_model_waits_for_human_at_missed_question() -> None:
    """Есть «Далее»: программа её не нажимает, пока человек не ответит и не перейдёт сам. Как с Google."""
    button = ("<button onclick=\"window.pressed = true; document.querySelector('main').innerHTML = "
              "'<p>3. Сколько глаз у кота?</p><label><input type=radio name=c>1</label><label><input type=radio name=c>2</label>'\">Далее</button>")

    async def then(session: TestSession, events: list) -> None:
        page = session.tab.page
        assert session.human_question == "2" and "отвечает человек" in await session.finish_refusal()
        waiting = asyncio.ensure_future(session.wait_for_human())
        await asyncio.sleep(2.5)
        assert not waiting.done() and not await page.evaluate("window.pressed")
        assert [event.text.startswith("Вопрос 2 не распознан") for event in events if isinstance(event, HumanNeeded)] == [True]
        await page.get_by_role("button", name="Далее").click()
        await asyncio.wait_for(waiting, 5)
        assert isinstance(events[-1], HumanDone) and not session.human_question
        assert "Сколько глаз" in await session.observe()
    asyncio.run(play_first_question(MISSED, button, then))


class TestAnswerer:
    @staticmethod
    def answerer(question: Question, book: AnswerBook, *accepted: str, tell: Listener = lambda event: None) -> Answerer:
        return Answerer(TestPage(), FakeReader(PageSnapshot([question])), FakeWaiter(), [FakeWriter(*accepted)],
                        FakeNavigator(), book, SearchHints(QuestionRules()), WebSearch(Settings()), FakeMissed(), tell)

    @pytest.mark.parametrize("value", ["Аполлона", "Аполона", "]}**Аполлона**"])
    def test_forgives_typo_and_broken_json(self, value: str) -> None:
        question, book = choice("Чей храм?", "Аполлона", "Зевса"), AnswerBook()
        accepted = ("Аполлона", "**Аполлона")
        result = asyncio.run(self.answerer(question, book, *accepted).answer(1, question, [value]))
        assert not result.error and question.key in book.answers

    def test_gives_up_after_three_fails(self) -> None:
        question, book = choice("Чей храм?", "Аполлона", "Зевса"), AnswerBook()
        answerer = self.answerer(question, book)
        errors = [asyncio.run(answerer.answer(1, question, ["чепуха"])).error for _ in range(3)]
        assert "НЕ поставлен" in errors[0] and "пропустил этот вопрос" in errors[2]
        assert book.is_answered(question) and question.key not in book.answers

    def test_nearest_option_after_three_fails_is_counted(self) -> None:
        question, book = choice("Чей храм?", "Аполлона", "Зевса"), AnswerBook()
        events = []
        answerer = self.answerer(question, book, "Аполлона", tell=events.append)
        results = [asyncio.run(answerer.answer(1, question, ["храм бога Аполл"])) for _ in range(3)]
        assert [bool(result.error) for result in results] == [True, True, False]
        assert "Аполлона" in results[2].extracted_content and not book.last_action_failed
        assert book.is_answered(question) and [record.values for record in book.log] == [["Аполлона"]]
        assert isinstance(events[0], HelpNeeded) and events[1:] == [AnswerGiven("Чей храм?", ["Аполлона"])]
