"""Новый агент на маленьких страницах в скрытом браузере: чего старый не умел, поэтому сравнивать не с чем."""
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from solver.answers import AnswerError, CardDragWriter
from solver.google.google_prompt import is_excuse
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
