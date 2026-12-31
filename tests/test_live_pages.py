"""Новый агент на маленьких страницах в скрытом браузере: чего старый не умел, поэтому сравнивать не с чем."""
import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest
from playwright.async_api import Page, async_playwright

from solver.answers import AnswerError, CardDragWriter
from solver.answers.dropdown import DropdownWriter
from solver.answers.order import OrderWriter
from solver.answers.pairs import PairClickWriter
from solver.events import HumanNeeded
from solver.google.forms_list import form_for
from solver.google.google_prompt import GooglePrompt, is_excuse
from solver.model.click_guard import ClickGuard
from solver.page import PageButton, PageSnapshot
from solver.page.question_camera import QuestionCamera
from solver.page_phrases import SCORE_RE
from solver.privacy import PrivacyFilter
from solver.questions import Question, QuestionRules, QuestionType
from solver.questions.date_value import date_value
from solver.run.settings import Settings
from solver.session import TestSession, TestSubject
from solver.session.answer_book import AnswerBook
from solver.session.last_button import LastButton
from solver.sources import Agreement, ReferenceLibrary, Source, SourceKind, Verdict, VoteCounter
from solver.sources.tables import spell_tables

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


def test_pressed_mark_of_scale_stays_an_option() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        seen = await solve(session, {"49": ["7"], "планет": ["8"], "месяцев": ["3"]})
        assert [text[:2] for text in seen] == ["1.", "2.", "3."]
    play("13b_shkala.html", check)


def test_last_button_of_personality_test_is_left_to_human() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        for _ in range(12):
            await session.observe()
            if not session.shown:
                break
            await session.answer(1, [session.shown[0].option_texts[0]])
        assert len(session.book.log) == 8
        assert await page.get_by_role("button", name="Узнать, кто я").is_visible()
    play("15a_lichnost.html", check)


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


def answer_all(html: str, order: str) -> None:
    """Отвечает на все вопросы и смотрит шаг дальше: тест должен остаться несданным, а закончить его можно."""
    async def check(session: TestSession, page: Page) -> None:
        await start(page)
        for number in order:
            await session.observe()
            assert session.shown[0].text[0] == number
            await session.answer(1, [session.shown[0].option_texts[0]] if session.shown[0].options else ["5"])
        block = await session.observe()
        assert "«Сохранить и продолжить» — НЕ нажимай" in block, block
        assert "нажимает человек" in ClickGuard(Settings(), session).refusal("Сохранить и продолжить")
        assert await session.finish_refusal() is None
        assert not await page.get_by_text("Тест завершён").count()
    play(html, check)


def test_save_and_continue_does_not_submit() -> None:
    """Кнопки «Сдать» нет: когда отвечено всё, тест сдаёт «Сохранить и продолжить». Её нажимает человек."""
    answer_all("11e_vernutsya.html", "13452")


def test_save_on_last_question_does_not_submit() -> None:
    """Последним остался последний по счёту вопрос: здесь тест сдало бы уже первое нажатие."""
    answer_all((PAGES / "11e_vernutsya.html").read_text(encoding="utf-8").replace("указан в вопросе 4", "указан ниже"), "12345")


def test_section_numbers_are_not_question_numbers() -> None:
    """В разделе 1 уже отвечено на вопросы 1–3, а в меню три раздела: «Далее» ведёт к вопросу 4, её нажимаем."""
    book = AnswerBook()
    asked = [Question.from_page({"type": "text", "text": f"{number}. Сколько?", "answered": True}) for number in (1, 2, 3)]
    for question in asked:
        book.add_answer(question, ["5"], False)
    menu = [PageButton(str(number), f"m{number}", is_current=number == 1) for number in (1, 2, 3)]
    now = PageSnapshot(asked[2:], [PageButton("Далее", "n")], menu=menu)
    LastButton(book).hold(now)
    assert now.active_next_buttons and not now.final_buttons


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


def test_human_is_called_when_nothing_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Модель семь раз делает одно и то же: на восьмой раз программа ждёт человека, а не повторяет до бесконечности."""
    monkeypatch.setattr("solver.session.human_help._CHECK_EVERY", 0.1)

    async def check(session: TestSession, page: Page) -> None:
        steps = 0
        while not session.book.log:
            await session.observe()
            waiting = asyncio.ensure_future(session.wait_for_human())
            await asyncio.wait([waiting], timeout=1.5)
            steps += 1
            if not waiting.done():
                await page.locator("input").fill("4")
            await waiting
        assert steps == 7 and session.book.log[0].values == ["ответил человек"]
    events = play("<main><p>Сколько будет 2 + 2?</p><input><p id=t>Осталось 1</p></main><script>setInterval(() => "
                  "t.textContent = 'Осталось ' + Date.now(), 100)</script>", check, replace(FAST, human_answer_pause=0.3))
    assert [event.text for event in events if isinstance(event, HumanNeeded)] == [
        "Программа не может пройти дальше. Ответьте на вопрос сами, дальше программа продолжит."]


def test_refusals_name_what_is_wrong() -> None:
    pairs = Question.from_page({"type": "pairs", "text": "Соедините", "left": ["кот", "пёс"], "right": ["мяу", "гав"]})
    order = Question.from_page({"type": "order", "text": "Порядок", "items": [{"id": i, "text": i} for i in ("утро", "день", "ночь")]})
    lists = Question.from_page({"type": "match", "text": "Списки", "rows": [{"id": i, "label": i} for i in ("кот", "пёс")]})
    for writer, question, values, words in [
        (PairClickWriter, pairs, ["мяу"], "Справа есть: «мяу» | «гав»"), (PairClickWriter, pairs, ["кот → мяу"], "нет пары для: «пёс»"),
        (PairClickWriter, pairs, ["кот → мяу", "пёс → мяу"], "дважды: «мяу»"),
        (DropdownWriter, lists, ["а", "б", "в"], "строк 2, а значений 3"),
    ]:
        with pytest.raises(AnswerError, match=re.escape(words)):
            writer(None, None, None)._plan(question, values)
    with pytest.raises(AnswerError, match="Не хватает: «ночь». Названы дважды: «утро»"):
        OrderWriter(None, None, None)._wanted_order(order, ["утро", "день", "утро"])


def test_same_refused_answer_is_noticed() -> None:
    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        assert "уже был отклонён" not in (await session.answer(1, ["мяу"])).error
        assert "уже был отклонён" in (await session.answer(1, ["мяу"])).error
    play("<main><p>Впишите слова</p><p>He <input> to school and <input> home.</p></main>", check)


@pytest.mark.parametrize("kind, text, value", [
    ("date", "14 июля 1789 года", "1789-07-14"), ("date", "14.07.1789", "1789-07-14"), ("date", "1789-07-14", "1789-07-14"),
    ("date", "July 14, 1789", "1789-07-14"), ("date", "9 мая 1945", "1945-05-09"), ("date", "1/3/2020", "2020-03-01"),
    ("month", "март 1917", "1917-03"), ("month", "03.1917", "1917-03"), ("time", "в 9:30", "09:30"),
    ("datetime-local", "12.04.1961 09:07", "1961-04-12T09:07"),
])
def test_date_is_understood(kind: str, text: str, value: str) -> None:
    assert date_value(kind, text) == value


@pytest.mark.parametrize("text", ["1789", "июль 1789", "31.02.2020", "не знаю", "14.17.1789"])
def test_wrong_date_is_refused(text: str) -> None:
    with pytest.raises(ValueError):
        date_value("date", text)


def test_date_field_is_filled() -> None:
    async def check(session: TestSession, page: Page) -> None:
        assert "14.07.1789" in await session.observe() and session.shown[0].fields[0].kind == "date"
        assert not (await session.answer(1, ["14 июля 1789"])).error
        assert await page.locator("input").input_value() == "1789-07-14"
    play("<main><p>Когда взяли Бастилию?</p><input type=date></main>", check)


def test_human_is_called_when_date_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("solver.session.human_help._CHECK_EVERY", 0.1)

    async def check(session: TestSession, page: Page) -> None:
        for _ in range(3):
            await session.observe()
            await session.answer(1, ["1789"])
        waiting = asyncio.ensure_future(session.wait_for_human())
        await asyncio.sleep(1)
        assert not waiting.done()
        await page.locator("input").fill("1789-07-14")
        await asyncio.wait_for(waiting, 5)
        assert session.book.log[0].values == ["ответил человек"]
    events = play("<main><p>Когда взяли Бастилию?</p><input type=date></main>", check, replace(FAST, human_answer_pause=0.3))
    assert any(isinstance(event, HumanNeeded) and "Дату" in event.text for event in events)


def test_table_of_notes_in_words() -> None:
    assert spell_tables("Виды\nВид\tСлучаев в год\nШахтный\t4\nСтепной\t7\nКонец") == (
        "Виды\nВид: Шахтный; Случаев в год: 4.\nВид: Степной; Случаев в год: 7.\nКонец")
    assert spell_tables("Меню\tПоиск\nТекст") == "Меню\tПоиск\nТекст"


def test_two_sites_against_two_others_is_dispute() -> None:
    def sites(*names: str) -> list[Source]:
        return [Source(name, SourceKind.SITE, "", "") for name in names]
    assert VoteCounter._agreement([sites("a", "b"), sites("c"), sites("d")]) is Agreement.DISPUTE
    assert VoteCounter._agreement([sites("a", "b", "c"), sites("d")]) is Agreement.AGREE


def test_score_does_not_jump_over_line() -> None:
    assert SCORE_RE.findall("9 из 10 верно, вопрос 3\nБаллы") == ["9 из 10 верно"]
    assert SCORE_RE.findall("Итог: 9\nбаллов из 10") == ["9\nбаллов из 10"]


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


# --- сайт с подсказкой «1 ответ» между вопросом и вариантами, рекламой поверх теста и страницей разбора ---
HINTED = """<header>Викторины</header><main class="quiz"><b>Вопрос 1 / 3</b><div class="question"><div>{text}</div>
<div class="body"><div class="answers"><div>{hint}</div><div>{options}</div></div></div></div><button>Далее</button></main>"""


def hinted(text: str, hint: str, kind: str = "radio") -> str:
    options = "".join(f"<div><input type={kind} name=a id=o{i}><label for=o{i}>{name}</label></div>"
                      for i, name in enumerate(["Сыч", "Чиж", "Уж"]))
    return HINTED.format(text=text, hint=hint, options=options)


@pytest.mark.parametrize("hint", ["1 ответ", "Выберите один вариант ответа", "Выберите правильный ответ", "Варианты ответов:"])
def test_hint_above_options_is_not_the_question(hint: str) -> None:
    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        assert "Кто из них не птица?" in session.shown[0].text
        assert "Викторины" not in session.shown[0].text
    play(hinted("Кто из них не птица?", hint), check)


def test_ad_over_the_test_is_closed() -> None:
    """Кнопка «Скрыть» у рекламы появляется через секунду после неё, без закрытия «Далее» не работает."""
    page_html = hinted("Кто из них не птица?", "1 ответ") + """<div class="ad-pause active" id="ad"
      style="position:fixed;inset:0;background:#000c;z-index:999;display:none">Реклама</div><script>
      const next = document.querySelector('main > button');
      next.onclick = () => { if (ad.style.display === 'none') document.querySelector('main').innerHTML = '<p>Конец</p>'; };
      document.querySelector('#o2').onchange = () => { ad.style.display = 'block'; setTimeout(() => {
        const b = document.createElement('button'); b.textContent = 'Скрыть'; b.onclick = () => ad.style.display = 'none';
        ad.append(b); }, 4500); };</script>"""

    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        await session.answer(1, ["Уж"])
        assert await page.get_by_text("Конец").is_visible()
    play(page_html, check)


def test_result_page_leads_nowhere() -> None:
    """После сдачи не нажимаем «Ещё похожие тесты», а «Ошибки | Все» над разбором не считаем вопросом."""
    page_html = """<main id="all"><p>Кто из них не птица?</p><label><input type=radio name=a>Уж</label>
      <label><input type=radio name=a>Чиж</label><button id="next">Далее</button></main><script>window.pressed = 0;
      next.onclick = () => all.innerHTML = `<div>Верно</div><div>3 из 7</div><div class="quiz"><p>Вопросы и ответы · 7</p>
      <div role="radiogroup"><button role="radio" aria-checked="true">Ошибки · 4</button><button role="radio">Все</button></div>
      </div><button onclick="pressed++">Ещё похожие тесты</button>`;</script>"""

    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        await session.answer(1, ["Уж"])
        await session.observe()
        assert not session.shown
        assert await session._finish.is_result()
        await session._finish.refusal()
        assert await page.evaluate("pressed") == 0
    play(page_html, check)


# --- вокруг теста на обычном сайте: оценки, комментарии, ссылки на другие тесты ---
AROUND = """<div class="visit">Верно 41 / С ошибками 26 <ul><li><a style="cursor:pointer" onclick="like()"><i class="fa fa-thumbs-o-up"></i> <span>30</span></a></li>
  <li><a style="cursor:pointer" onclick="dislike()"><i class="fa fa-thumbs-o-down"></i> <span>4</span></a></li></ul></div>
  <div class="comments"><form><textarea></textarea><input type="submit" value="Отправить"></form></div>
  <article><a href="/kino">Продолжи фразу из фильмов</a><a href="/next">Следующий тест</a></article>"""


def test_things_around_the_test_are_not_the_test() -> None:
    async def check(session: TestSession, page: Page) -> None:
        snapshot = await session._reader.read()
        assert [question.option_texts for question in snapshot.questions] == [["Сыч", "Чиж", "Уж"]]
        assert [button.text for button in snapshot.next_buttons] == ["Далее"] and not snapshot.final_buttons
    play(hinted("Кто из них не птица?", "1 ответ") + AROUND, check)


def test_bare_score_with_retry_button_is_result() -> None:
    """Слова «результат» нет: только «4/5», отзыв и кнопка. Вкладки и строки разбора — не вопросы."""
    row = "".join(f"<button>№ {i} Ваш ответ {i} — верный 3</button>" for i in (1, 2, 3))
    html = f"""<main class="quiz"><p>Пять вопросов о птицах: только 5% проходит без ошибок</p><div>4/5</div><p>Почти без ошибок!</p><button>Пройти еще раз</button>
      <p>Ответы</p><div><button>Правильно</button><button>Ошибки</button><button>Все</button></div><p>Сравните</p><div>{row}</div></main>"""

    async def check(session: TestSession, page: Page) -> None:
        assert not (await session._reader.read()).questions
        assert await session.result.is_result_page()
        assert await session.result.score_now() == "4 из 5"
    play(html, check)


def test_score_is_not_taken_from_link_to_other_test() -> None:
    async def check(session: TestSession, page: Page) -> None:
        assert await session.result.score_now() == "75%"
    play("""<main><h2>Вы правильно ответили на 75% вопросов</h2><a href="/kino">Результат: угадайте на 100% этих птиц</a></main>""", check)


def test_score_is_looked_for_where_the_test_was() -> None:
    html = """<h1>Результаты теста удивят: 9 баллов из 10 — редкость</h1><section id="box"><div id="quiz"><p>Кто не птица?</p>
      <label><input type=radio name=a>Уж</label><label><input type=radio name=a>Чиж</label></div></section>
      <script>quiz.onchange = () => box.innerHTML = '<p>Ваш результат</p><b>1 балл из 2</b>';</script>"""

    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        await session.answer(1, ["Уж"])
        assert await session.result.score_now() == "1 балл из 2"
    play(html, check)


@pytest.mark.parametrize("score, after, is_quick", [
    ("", "<p>Ваш результат: 1 балл из 2</p>", True),   # итог появился только в конце: ждать нечего
    ("<p>Правильных ответов: 0 из 2</p>", "<p>Правильных ответов: 1 из 2</p>", False),   # счёт по ходу теста
])
def test_no_long_wait_on_result_page(monkeypatch: pytest.MonkeyPatch, score: str, after: str, is_quick: bool) -> None:
    monkeypatch.setattr("solver.page.waiter._WAIT_WITH_RESULT", 0.5)
    html = f"""<main id="all">{score}<p>Кто из них не птица?</p><label><input type=radio name=a>Уж</label>
      <label><input type=radio name=a>Чиж</label></main><script>all.onchange = () => all.innerHTML = `{after}`;</script>"""

    async def check(session: TestSession, page: Page) -> None:
        await session._waiter.wait()
        await session.observe()
        await session.answer(1, ["Уж"])
        start = time.perf_counter()
        await session._waiter.wait(timeout=3, force=True)
        assert (time.perf_counter() - start < 2.5) is is_quick
        if is_quick:   # второй раз на той же странице не ждём совсем
            start = time.perf_counter()
            await session._waiter.wait_before_finish()
            assert time.perf_counter() - start < 1
    play(html, check)


def test_advert_of_other_tests_is_not_result() -> None:
    """Под тестом список других тестов: их зазывные строки видны и при вопросе, и после него."""
    html = """<main id="all"><p>Кто из них не птица?</p><label><input type=radio name=a>Уж</label>
      <label><input type=radio name=a>Чиж</label></main><p>Сумеешь ответить правильно на 7/9 в этом тесте?</p>
      <script>all.onchange = () => { all.innerHTML = ''; setTimeout(() => all.innerHTML = 'Правильных ответов: 1 из 2', 900); };</script>"""

    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        assert not await session.result.is_result_page()
        await page.get_by_text("Уж").click()
        assert not await session.result.is_result_page()
        await page.wait_for_timeout(1200)
        assert await session.result.is_result_page()
    play(html, check)


def test_score_that_comes_later_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """«Тест завершён» есть сразу, а балл сайт показывает сам чуть позже."""
    monkeypatch.setattr("solver.page.waiter._WAIT_WITH_RESULT", 0.3)
    html = """<main id="all"><p>Кто из них не птица?</p><label><input type=radio name=a>Уж</label>
      <label><input type=radio name=a>Чиж</label></main><script>all.onchange = () => { all.innerHTML = 'Тест завершён';
      setTimeout(() => all.innerHTML = '<p>Ваш результат</p><b>1 балл из 2</b>', 2500); };</script>"""

    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        await session.answer(1, ["Уж"])
        await session._waiter.wait(timeout=5, force=True)
        assert await session.result.final_score() == "1 балл из 2"
    play(html, check)


def test_third_miss_takes_what_search_found() -> None:
    """Ответ модели три раза не из этого вопроса: ставим найденное поиском, а не похожее по буквам."""
    html = """<main><p>Кто живёт в дупле?</p><label><input type=radio name=a>Полярный медведь</label>
      <label><input type=radio name=a>Белка</label></main>"""

    async def check(session: TestSession, page: Page) -> None:
        for _ in range(3):
            await session.observe()
            found = Source("les.test", SourceKind.SITE, "", "В дупле живёт белка")
            session.hints.remember_verdict(session.shown[0], Verdict(Agreement.SINGLE, {"Белка": [found]}))
            await session.answer(1, ["Полярная звезда"])
        assert await page.get_by_label("Белка").is_checked()
    play(html, check)


def test_numbered_statements_with_field_are_not_options() -> None:
    """Номера верных утверждений вписывают в поле: сами строки — условие, нажимать на них незачем."""
    html = """<main><p>Выберите верные утверждения о зверях.</p><ol><li>Кит дышит лёгкими</li><li>Щука дышит лёгкими</li>
      <li>Дельфин кормит детёнышей молоком</li></ol><p>Ответ:</p><div><input type="text" id="field"></div></main>"""

    async def check(session: TestSession, page: Page) -> None:
        await session.observe()
        assert [question.type for question in session.shown] == [QuestionType.TEXT]
        assert "1) Кит дышит лёгкими 2) Щука" in session.shown[0].text
        await session.answer(1, ["13"])
        assert await page.locator("#field").input_value() == "13"
    play(html, check)


def test_list_on_result_page_is_not_question() -> None:
    """Тест сдан, а на странице результата есть список «Показатель»: модель его не заполняет и заканчивает."""
    html = """<main id="all"></main><script>
      let n = 0; const draw = () => { all.innerHTML = n < 2 ? '<p>Сколько ног у зверя номер ' + (n + 1) + '?</p>'
        + ['Две', 'Четыре'].map(name => '<label><input type=radio name=a onchange="n++; draw()">' + name + '</label>').join('')
        : '<h2>Ваш результат: 1 балл из 2</h2><p>Показатель:</p><select><option></option><option>Оценка</option><option>Процент</option></select>'; };
      draw();</script>"""

    async def check(session: TestSession, page: Page) -> None:
        for _ in range(2):
            await session.observe()
            await session.answer(1, ["Две"])
        for _ in range(2):   # и на следующем шаге тоже
            assert "РЕЗУЛЬТАТ" in await session.observe() and not session.shown
        assert await session.finish_refusal() is None
    play(html, check)


@pytest.mark.parametrize("text, has_picture, is_rebus", [
    ("Разгадайте ребус", True, True), ("Какое слово зашифровано на картинке?", True, True),
    ("Кто изображён на картинке?", True, False), ("Расшифруйте слово: 1-15-3", True, False), ("Что такое ребус?", False, False),
])
def test_rebus_needs_word_and_picture(text: str, has_picture: bool, is_rebus: bool) -> None:
    question = Question.from_page({"type": "text", "text": text, "qimg": "q1" if has_picture else ""})
    assert QuestionRules().is_rebus(question) is is_rebus


# в адресе встроенной картинки случайно есть «icon»: это не значок сайта
REBUS = """<main><p>Разгадайте слово, которое зашифровано в ребусе</p><p><img width="300" height="200"
  src="data:image/svg+xml;name=icon,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='200'><rect width='300' height='200' fill='lime'/></svg>"></p>
  <label><input type=radio name=a>Сова</label><label><input type=radio name=a>Лиса</label></main>"""


class RebusAi:
    is_available = True

    def __init__(self, answer: str) -> None:
        self._answer, self.asked = answer, []

    async def ask(self, browser: object, prompt: str, jpeg: bytes | None = None) -> str:
        self.asked.append((prompt, jpeg))
        return self._answer


@pytest.mark.parametrize("answer, is_solved", [("ОТВЕТ: Лиса?\nПроверил: С + ОВА.\nОТВЕТ: Сова", True), ("ОТВЕТ: НЕ ВИДНО", False), ("", False)])
def test_model_gets_rebus_solved_by_google(answer: str, is_solved: bool) -> None:
    async def check(session: TestSession, page: Page) -> None:
        session._rebus._ai_mode = ai = RebusAi(answer)
        for _ in range(2):   # на втором шаге тот же ребус заново не отправляем
            assert ("разгадал его по снимку: Сова." in await session.observe()) is is_solved
        (prompt, jpeg), = ai.asked
        assert "по шагам" in prompt and "- Сова" in prompt and jpeg
    play(REBUS, check)


def test_google_solves_rebus_step_by_step() -> None:
    settings = Settings()
    prompt = GooglePrompt(settings, TestSubject(), ReferenceLibrary(settings), QuestionRules(), PrivacyFilter([]))

    async def check(session: TestSession, page: Page) -> None:
        question = (await session._reader.read()).questions[0]
        shot = await QuestionCamera(PrivacyFilter([])).shoot(question)
        text = prompt.build(question, form_for(question), shot)
        assert "по шагам" in text and "без пояснений: «ОТВЕТ: »" in text and "одной строкой" not in text
    play(REBUS, check)
