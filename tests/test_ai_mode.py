"""Режим ИИ Google без интернета: чтение сохранённой страницы, запрос, выбор варианта и отказы."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from browser_use.llm.messages import UserMessage
from playwright.async_api import async_playwright

from solver.events import SearchDone, SearchStarted
from solver.model.thinking import ThinkingPolicy
from solver.page import QuestionDescriber
from solver.questions import Question, QuestionRules
from solver.run.settings import Settings
from solver.session import TestSession, TestSubject
from solver.session.ai_adviser import AiAdviser
from solver.session.ai_prompt import AiPrompt
from solver.session.search_planner import SearchPlanner
from solver.sources import AiMode, ReferenceLibrary
from solver.sources.ai_mode_page import AI_MODE_STATE_JS, AiModePage, AiPageState

SAVED_PAGE = Path(__file__).parent / "pages_google" / "ai_mode.html"
WAITING = {"answer": "", "done": False, "page": ""}


def choice(text: str, *options: str, type_: str = "single") -> Question:
    question = Question.from_page({"type": type_, "text": text,
                                   "options": [{"id": f"o{i}", "text": option} for i, option in enumerate(options)]})
    question.key = question.make_key()
    return question


def planner(**subject: Any) -> SearchPlanner:
    return SearchPlanner(TestSubject(**subject), QuestionRules(), ReferenceLibrary(Settings()), Settings())


# --- сохранённая страница ---
def read_saved(change: str = "() => {}") -> AiPageState:
    async def run() -> AiPageState:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            await page.goto(SAVED_PAGE.as_uri())
            await page.evaluate(change)
            state = await AiModePage(page).state()
            await browser.close()
            return state
    return asyncio.run(run())


def test_reads_saved_page() -> None:
    state = read_saved()
    lines = state.answer.split("\n")
    assert state.is_done and not state.trouble
    assert lines[0] == "ОТВЕТ: медь | графит" and lines[1].startswith("Медь (Cu) — проводит ток")
    assert "выделения" not in state.answer and "могут быть ошибки" not in state.answer


def test_answer_without_footer_is_not_done() -> None:
    assert not read_saved("() => document.querySelector('[data-xid=\"Gd7Hsc\"]').remove()").is_done


def test_word_inside_button_is_read() -> None:
    state = read_saved("""() => { const mark = document.querySelector('mark'), button = document.createElement('button');
        mark.replaceWith(button); button.append(mark); }""")
    assert state.answer.startswith("ОТВЕТ: медь | графит")


# --- ожидание и отказы ---
class FakeGooglePage:
    """Страница, которая при каждом взгляде отдаёт следующее состояние, последнее повторяет."""

    def __init__(self, *states: dict, redirect: str = "") -> None:
        self._states, self._redirect = list(states), redirect
        self.url, self.opened = "", []

    async def goto(self, url: str, **_: Any) -> None:
        self.opened.append(url)
        self.url = self._redirect or url

    async def evaluate(self, js: str) -> dict:
        assert js == AI_MODE_STATE_JS
        return self._states.pop(0) if len(self._states) > 1 else self._states[0]


def ai_mode(page: FakeGooglePage, wait: float = 1) -> AiMode:
    async def get(browser: Any) -> FakeGooglePage:
        return page
    ai = AiMode(Settings(ai_mode_wait=wait))
    ai._incognito = SimpleNamespace(get=get)
    return ai


def test_waits_until_answer_is_written() -> None:
    page = FakeGooglePage(WAITING, {"answer": "ОТВЕТ: ме", "done": False, "page": ""},
                          {"answer": "ОТВЕТ: медь", "done": True, "page": ""})
    assert asyncio.run(ai_mode(page).ask(None, "вопрос")) == "ОТВЕТ: медь" and len(page.opened) == 1


@pytest.mark.parametrize("page", [
    FakeGooglePage(WAITING),
    FakeGooglePage({"answer": "ОТВЕТ: ме", "done": False, "page": ""}),
    FakeGooglePage(WAITING, redirect="https://www.google.com/sorry/index?q=1"),
    FakeGooglePage({**WAITING, "page": "Подтвердите, что вы не робот"}),
    FakeGooglePage(WAITING, redirect="https://accounts.google.com/signin"),
], ids=["молчит", "не дописал", "капча", "капча на месте", "вход"])
def test_two_fails_turn_it_off(page: FakeGooglePage) -> None:
    ai = ai_mode(page, wait=0.05)
    assert asyncio.run(ai.ask(None, "вопрос")) == "" and ai.is_available
    assert asyncio.run(ai.ask(None, "вопрос")) == "" and not ai.is_available


# --- кого спрашивать ---
def test_suits_knowledge_and_language() -> None:
    assert planner().suits_ai(choice("Чей храм стоит на холме?", "Аполлона", "Зевса"))
    assert planner().suits_ai(choice("Вставьте артикль. … football match was great yesterday.", "a", "the"))


def test_does_not_suit_others() -> None:
    temple = choice("Чей храм стоит на холме?", "Аполлона", "Зевса")
    assert not planner(is_opinion=True).suits_ai(temple)
    assert not planner(literary="Старая мельница").suits_ai(temple)
    for question in (choice("Какой твой любимый цвет?", "красный", "синий"), choice("Сколько будет 12 + 30?", "42", "43"),
                     choice("Укажите фамилию", "а", "б"), choice("Кто на портрете?", "Картинка 1", "Картинка 2")):
        question.options_are_pictures = question.option_texts[0] == "Картинка 1"
        assert not planner().suits_ai(question)
    temple.passages, temple.passages_have_answer = ["Храм Зевса стоит на холме"], True
    assert not planner().suits_ai(temple)


def test_surname_of_painter_is_not_registration() -> None:
    rules = QuestionRules()
    assert not rules.is_registration_form(choice("Кто написал картину «Мельница»? Введите фамилию."))
    assert all(rules.is_registration_form(choice(text)) for text in ("Введите фамилию и имя", "Какая ваша фамилия?"))


# --- запрос ---
def test_prompt_has_no_personal_data() -> None:
    question = choice("3. Студент: Ветров Иван Группа: ИС-21 ivan@mill.test Школа Лесная. Чей храм стоит на холме?", "Аполлона", "Зевса")
    prompt = AiPrompt(1500, ["", "Школа Лесная"]).build(question)
    assert "Чей храм стоит на холме?" in prompt and "- Аполлона\n- Зевса" in prompt
    assert not any(word in prompt for word in ("Ветров", "Иван", "ИС-21", "ivan@", "Лесная"))


def test_prompt_keeps_words_of_question() -> None:
    assert "Класс: млекопитающие" in AiPrompt(1500, []).build(choice("Класс: млекопитающие. Кто сюда входит?", "кит", "щука"))


# --- совет ---
class FakeAi:
    is_available = True

    def __init__(self, answer: str) -> None:
        self._answer, self.asked = answer, 0

    async def ask(self, browser: Any, prompt: str) -> str:
        self.asked += 1
        return self._answer


def advised(question: Question, answer: str) -> Question:
    asyncio.run(AiAdviser(planner(), FakeAi(answer), Settings()).advise(object(), [question]))
    return question


@pytest.mark.parametrize("options, answer, expected", [
    (("Аполлона", "Зевса"), "ОТВЕТ: Зевса.\nНе Аполлона.", ["Зевса"]),
    (("Аполлона", "Зевса"), "ОТВЕТ: Аполлона или Зевса", []),
    (("Аполлона", "Зевса"), "Скорее всего, Зевса", []),
    (("квАртал", "квартАл"), "ОТВЕТ: кварта́л", ["квартАл"]),
    (("a", "the", "–"), "ОТВЕТ: –", ["–"]),
])
def test_option_is_taken_only_if_clear(options: tuple, answer: str, expected: list) -> None:
    assert advised(choice("Что здесь верно указано?", *options), answer).ai_options == expected


def test_empty_verdict_is_not_an_answer() -> None:
    assert advised(choice("Чей храм стоит на холме?", "Аполлона", "Зевса"), "ОТВЕТ: .\nМогу рассказать подробнее.").ai_answer == ""


def test_several_options() -> None:
    def options(answer: str) -> list[str]:
        return advised(choice("Что проводит ток?", "медь", "графит", "сера", type_="multi"), answer).ai_options
    assert options("ОТВЕТ: медь | графит") == ["медь", "графит"] and options("ОТВЕТ: медь | вода") == []


@pytest.mark.parametrize("answer", ["ОТВЕТ: Зевса", ""])
def test_question_is_asked_once(answer: str) -> None:
    ai = FakeAi(answer)
    adviser = AiAdviser(planner(), ai, Settings())
    for _ in range(3):   # на каждом шаге вопрос со страницы читается заново
        asyncio.run(adviser.advise(object(), [choice("Чей храм стоит на холме?", "Аполлона", "Зевса")]))
    assert ai.asked == 1


def test_model_gets_advice_and_does_not_search() -> None:
    session = TestSession(Settings(), TestSubject(), ReferenceLibrary(Settings()), lambda event: None)
    session.tab.page = SimpleNamespace(is_closed=lambda: False)
    question = advised(choice("Чей храм стоит на холме?", "Аполлона", "Зевса"), "ОТВЕТ: Зевса")
    session.shown = [question]
    thinking = ThinkingPolicy(Settings(), session).decide([UserMessage(content="шаг")])
    assert not thinking.mode and "ИИ" in thinking.reason
    assert session.planner.required_query(question) is None
    assert "в вариантах это «Зевса»" in QuestionDescriber(QuestionRules()).describe(1, question, False, False)
    failed = advised(choice("Чей храм стоит на холме?", "Аполлона", "Зевса"), "")
    assert session.planner.required_query(failed)   # не ответил — обычный поиск


def test_search_is_reported():
    """Окно узнаёт, когда программа ищет. Сломался поиск — конец всё равно придёт, иначе аватар искал бы вечно."""
    events = []

    class BrokenAi(FakeAi):
        async def ask(self, browser, prompt):
            events.append("запрос")
            raise RuntimeError("Chrome закрыт")
    with pytest.raises(RuntimeError):
        asyncio.run(AiAdviser(planner(), BrokenAi(""), Settings(), events.append).advise(
            object(), [choice("Чей храм стоит на холме?", "Аполлона", "Зевса")]))
    assert events == [SearchStarted(), "запрос", SearchDone()]
