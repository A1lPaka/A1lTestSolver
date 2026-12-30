"""Новый агент на маленьких страницах в скрытом браузере: чего старый не умел, поэтому сравнивать не с чем."""
import asyncio
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from solver.answers import AnswerError, CardDragWriter
from solver.google.google_prompt import is_excuse
from solver.model.click_guard import ClickGuard
from solver.questions import Question
from solver.run.settings import Settings
from solver.session import TestSession, TestSubject
from solver.sources import ReferenceLibrary

PAGES = Path(__file__).resolve().parent / "pages"
FAST = Settings(ai_mode=False, search_enabled=False, next_question_wait=1.5, auto_advance_wait=0.3)

# Самодельные галочки: отметка видна только по цвету
COLOURED = """<main><p>Какие слова пишутся с НН? Выберите все верные варианты</p><div id="all"></div></main><style>
.o{cursor:pointer;padding:8px;background:#fff;color:#000}.zz9{background:#246;color:#fff}</style><script>
for (const t of ['кожа…ый','стекля…ый','ветре…ый','оловя…ый','серебря…ый']) { const e = document.createElement('div');
  e.className = 'o'; e.textContent = t; e.onclick = () => e.classList.toggle('zz9'); all.append(e); }</script>"""
# Нажатое слово получает класс, которого нет у остальных
WORDS = """<main><p>Нажмите на сказуемое.</p><p id="all" style="font-size:22px"></p></main><style>#all span{cursor:pointer;padding:3px}
.yellow{background:#fd5}</style><script>for (const t of ['Над','рекой','медленно','поднимался','туман.']) {
  const e = document.createElement('span'); e.textContent = t; all.append(e, ' ');
  e.onclick = () => all.querySelectorAll('span').forEach(x => x.className = x === e ? 'yellow' : ''); }</script>"""

GAPS = Question.from_page({"type": "match_drag", "text": "[Пропуск 1] и [Пропуск 2]", "gaps": True,
                           "items": [{"id": str(i), "text": text} for i, text in enumerate(["to buy", "locking", "arguing"])],
                           "zones": [{"id": f"z{i}", "text": f"Пропуск {i}"} for i in (1, 2)]})


def play(html: str, then: Callable[[TestSession, Page], Awaitable[None]], settings: Settings = FAST) -> list:
    """Открывает страницу и отдаёт её сессии. html — разметка или имя файла из tests/pages. Возвращает события для окна."""
    events: list = []

    async def run() -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            session = TestSession(settings, TestSubject(), ReferenceLibrary(settings), events.append)
            session.tab.browser, session.tab.page = browser, page
            await (page.goto((PAGES / html).as_uri()) if html.endswith(".html") else page.set_content(html))
            await then(session, page)
            await browser.close()
    asyncio.run(run())
    return events


def test_marks_more_than_half_of_coloured_options() -> None:
    """Когда отмечено три из пяти, «не как у большинства» выглядят пустые варианты: лишнего нажимать нельзя."""
    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        await session.answer(1, ["стекля…ый", "ветре…ый", "оловя…ый"])
        assert await page.locator(".zz9").all_inner_texts() == ["стекля…ый", "ветре…ый", "оловя…ый"]
        now = (await session._reader.read()).questions[0]
        assert [option.text for option in now.options if option.selected] == ["стекля…ый", "ветре…ый", "оловя…ый"]
    play(COLOURED, check)


def test_clicked_word_stays_an_option() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        key = session.shown[0].key
        await session.answer(1, ["поднимался"])
        await page.mouse.move(0, 0)
        now = (await session._reader.read()).questions
        assert [question.key for question in now] == [key] and len(now[0].options) == 5
        assert [option.text for option in now[0].options if option.selected] == ["поднимался"]
    play(WORDS, check)


async def solve(session: TestSession, answers: dict[str, list[str]]) -> list[str]:
    """Отвечает, как модель: answers — кусок текста вопроса → ответ. Возвращает вопросы по порядку."""
    seen = []
    for _ in range(12):
        await session.observe()
        if not session.shown:
            break
        text = session.shown[0].text
        seen.append(text)
        result = await session.answer(1, next(values for part, values in answers.items() if part in text))
        assert not result.error, result.error
    return seen


async def start(page: Page) -> None:
    await page.get_by_role("button").first.click()


def test_questions_in_shadow_dom() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        await session.observe()
        assert len(session._on_page) == 3
        await session.answer(1, [session.shown[0].option_texts[1]] if session.shown[0].options else ["5"])
        assert len(session.book.answers) == 1 and len(session.left_on_page) == 2
    play("12b_shadow_dom.html", check)


def test_tabs_are_opened_one_by_one() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        seen = []
        for _ in range(3):
            await session.observe()
            seen.append(session.shown[0].text)
            await session.answer(1, [session.shown[0].option_texts[0]] if session.shown[0].options else ["5"])
        assert len(set(seen)) == 3
        assert await session.finish_refusal() is None
    play("11a_vkladki.html", check)


def test_unopened_tab_does_not_let_finish() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        await session.observe()
        await session.answer(1, [session.shown[0].option_texts[0]] if session.shown[0].options else ["5"])
        assert "неотвеченные" in await session.finish_refusal()
    play("11a_vkladki.html", check)


def test_question_waits_for_the_one_it_needs() -> None:
    """Вопросу 2 нужно число из вопроса 4: сначала остальные, потом он, и текст вопроса 4 у модели есть."""
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        numbers = []
        for _ in range(5):
            block = await session.observe()
            question = session.shown[0]
            numbers.append(question.text[0])
            if question.text.startswith("2"):
                assert "равен 14 годам" in block
            await session.answer(1, [question.option_texts[0]] if question.options else ["5"])
        assert numbers == ["1", "3", "4", "5", "2"], numbers
    play("11e_vernutsya.html", check)


def test_cards_open_questions() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        seen = []
        for _ in range(3):
            await session.observe()
            seen.append(session.shown[0].text)
            await session.answer(1, [session.shown[0].option_texts[0]] if session.shown[0].options else ["5"])
        assert len(set(seen)) == 3 and not any("Нажмите" in text or "Выберите вопрос" in text for text in seen)
        assert await session.finish_refusal() is None
    play("07a_vopros_v_okne.html", check)


def test_handmade_slider() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        for value in ("12", "20"):
            await session.observe()
            await session.answer(1, [value])
        await session.observe()
        assert session.shown[0].fields[0].is_handmade
        shown = await page.locator(".rg-out").inner_text()
        error = (await session.answer(1, ["100000"])).error
        assert "ползунок ходит от" in error
        low, high = map(float, re.findall(r"от ([\d.]+) до ([\d.]+)", error)[0])
        step = (high - low) / 4
        result = await session.answer(1, [f"{low + step:g}"])
        assert not result.error, result.error
        assert await page.locator(".rg-out").inner_text() != shown
    play("13a_polzunok.html", check)


def test_numbered_fields_are_separate_questions() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        await session.observe()
        assert [question.text[:2] for question in session._on_page][:2] == ["1.", "2."]
        assert all(len(question.fields) == 1 for question in session._on_page)
    play("02a_vvod.html", check)


def test_gaps_in_sentences_stay_together() -> None:
    lines = "".join(f"<p>{number}. He <input> to school every day.</p>" for number in (1, 2, 3))
    async def check(session: TestSession, page: Page) -> None:
        questions = (await session._reader.read()).questions
        assert len(questions) == 1 and len(questions[0].fields) == 3
    play(f"<main><p>Поставьте глагол go в нужную форму</p>{lines}</main>", check)


def test_scale_of_numbers_is_not_a_menu() -> None:
    row = "".join(f"<button class='s'>{number}</button>" for number in range(1, 6))
    async def check(session: TestSession, page: Page) -> None:
        now = await session._reader.read()
        assert len(now.questions) == 2 and not now.menu
    play(f"<main><section><p>Мне нравится математика</p><div>{row}</div></section>"
         f"<section><p>Мне нравится история</p><div>{row}</div></section></main>", check)


def test_next_button_with_long_name() -> None:
    """«Сохранить и продолжить» — это «Далее», а «Узнать, кто я» сдаёт тест: её нажимает только человек."""
    async def check(session: TestSession, page: Page) -> None:
        now = await session._reader.read()
        assert [button.text for button in now.next_buttons] == ["Сохранить и продолжить"]
        assert [button.text for button in now.final_buttons] == ["Узнать, кто я"]
        assert ClickGuard(Settings(), session)._final_refusal("Узнать, кто я") is None   # тест ещё не начат
        await session.observe()
        guard = ClickGuard(Settings(), session)
        assert "нажимает человек" in guard.refusal("Узнать, кто я") and not guard._final_refusal("Узнать ответ")
    play("<main><p>Сколько будет 2 + 2?</p><label><input type=radio name=a>4</label><label><input type=radio name=a>5</label>"
         "<button>Сохранить и продолжить</button><button>Узнать, кто я</button></main>", check)


def test_old_button_is_not_pressed_on_new_page() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        guard = ClickGuard(Settings(), session)
        assert "уже сменилась" not in guard.refusal("Ответить")
        session.tab.has_moved_on = True
        assert "уже сменилась" in guard.refusal("Ответить")
        await session.observe()
        assert "уже сменилась" not in guard.refusal("Ответить")
    play("<main><p>Сколько будет 2 + 2?</p><input><button>Ответить</button></main>", check)


def test_skipped_question_is_not_called_answered() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        now = await session._reader.read()
        session.book.skip(now.questions[0])
        advice = session._navigator._finish_advice(now)
        assert "Без ответа остался" in advice and "Все вопросы" not in advice
    play("<main><p>Сколько будет 2 + 2?</p><input><button>Сдать тест</button></main>", check)


@pytest.mark.parametrize("values, pairs", [
    (["to buy", "locking"], ["to buy → Пропуск 1", "locking → Пропуск 2"]),
    (["to buy → Пропуск 1", "locking → Пропуск 2", "arguing → (no match)"], ["to buy → Пропуск 1", "locking → Пропуск 2"]),
    (["to buy → Пропуск 1", "locking → Пропуск 2", "arguing → лишняя карточка"], ["to buy → Пропуск 1", "locking → Пропуск 2"]),
])
def test_cards_in_order_and_extra_cards(values: list[str], pairs: list[str]) -> None:
    assert CardDragWriter._as_pairs(GAPS, values) == pairs


def test_cards_refusal_says_how_many() -> None:
    with pytest.raises(AnswerError, match="мест 2, в ответе значений 1.*to buy → Пропуск 1"):
        CardDragWriter._as_pairs(GAPS, ["to buy"])


@pytest.mark.parametrize("reply, is_bad", [
    ("требуется период полураспада из вопроса 4", True), ("недостаточно данных (нужен вопрос 4)", True),
    ("невозможно определить", True), ("нужны", False), ("данные", False), ("из-за нехватки кислорода", False), ("42", False),
    ("нужда", False), ("неизвестно", False), ("период полураспада", False),
])
def test_google_excuse_is_not_an_answer(reply: str, is_bad: bool) -> None:
    assert is_excuse(reply) is is_bad
