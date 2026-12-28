"""Поиск модели на придуманных выдачах: сколько источников, спорят ли они, когда читаются сайты и когда зовут режим ИИ."""
import asyncio
import base64
from typing import Any

import pytest
from playwright.async_api import async_playwright

from fake_chrome import FakeChrome, FakePage, FakeSession, install
from solver.questions import Question, QuestionRules, SearchEvidence
from solver.run.settings import Settings
from solver.session.researcher import Researcher
from solver.session.search_hints import SearchHints
from solver.session.search_report import SearchReport
from solver.sources import EngineAnswer, SearchFindings, Source, SourceKind, WebSearch
from solver.sources.page_scripts import PAGE_TEXT_JS, RESULTS_JS
from solver.sources.search_results import SearchHit, SourceMerger, real_link, site_name

SETTINGS = Settings(search_wait=0.3, search_late_wait=0.1)
GOOGLE, YANDEX, BING = (address.split("{q}")[0] for _, address, _ in SETTINGS.search_engines)
QUESTION = Question.from_page({"type": "single", "text": "Кто зажигал фонарь на старой мельнице?",
                               "options": [{"id": "a", "text": "Тихон"}, {"id": "b", "text": "Прохор"}]})
QUESTION.key = QUESTION.make_key()
TIKHON = "Фонарь на мельнице каждый вечер зажигал Тихон."
TIKHON_TOO = "По воспоминаниям соседей, именно Тихон отвечал за фонарь старой мельницы."
PROKHOR = "Краеведы пишут: фонарь мельницы зажигал сторож Прохор."
EMPTY = "Старая мельница и фонарь: доставка по городу, скидки."
CAPTCHA = {"hits": [], "ai": "", "page": "Подтвердите, что вы не робот"}


def row(site: str, text: str) -> dict[str, str]:
    return {"title": "Мельница", "link": f"https://{site}/a", "address": "", "text": text}


def results(*rows: dict[str, str], ai: str = "") -> FakePage:
    return FakePage(scripts={RESULTS_JS: {"hits": list(rows), "ai": ai, "page": ""}})


def site(text: str) -> FakePage:
    return FakePage(scripts={PAGE_TEXT_JS: text})


class HangingPage(FakePage):
    """Сайт, который открылся и молчит."""

    async def evaluate(self, js: str, argument: Any = None) -> Any:
        await asyncio.Event().wait()


class FakeAdviser:
    """Вместо режима ИИ: называет вариант и считает, сколько раз его спросили."""

    def __init__(self, option: str = "") -> None:
        self._option, self.asked = option, 0

    async def ask(self, browser: Any, question: Question) -> Source | None:
        self.asked += 1
        return Source("ИИ Google", SourceKind.AI, "", f"ОТВЕТ: {self._option}", option=self._option) if self._option else None


class Bench:
    """Поиск с придуманным Chrome."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, sites: dict[str, FakePage], ai: str = "") -> None:
        self.chrome = install(monkeypatch, FakeChrome(sites))
        self.search, self.hints, self.adviser = WebSearch(SETTINGS), SearchHints(QuestionRules()), FakeAdviser(ai)
        self.researcher = Researcher(self.search, self.adviser, self.hints, SearchReport(SETTINGS.search_result_chars))

    def ask(self) -> str:
        text = asyncio.run(self.researcher.find("ws://chrome", None, [QUESTION], QUESTION.text))
        assert not self.chrome.pages, "вкладки остались открытыми"
        return text


# --- все ответили ---
def test_all_engines_agree(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: results(row("a.test", TIKHON)), YANDEX: results(row("b.test", TIKHON_TOO)),
                                BING: results(row("a.test", TIKHON))})
    text = bench.ask()
    assert text.startswith("Результаты поиска") and "Ответили: Google, Яндекс, Bing" in text
    assert "Источники сходятся: «Тихон» — 2 (a.test, b.test)" in text
    assert len(bench.chrome.opened) == 3 and not bench.adviser.asked
    assert "источники сходятся; за этот ответ 2" in bench.hints.explain(QUESTION, ["Тихон"])


def test_same_site_everywhere_is_one_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    same = results(row("a.test", TIKHON))
    text = Bench(monkeypatch, {GOOGLE: same, YANDEX: results(row("www.a.test", TIKHON)), BING: results(row("a.test", TIKHON))}).ask()
    assert "только один сайт: «Тихон» — 1 (a.test)" in text and text.count("• [") == 1


def test_copied_text_is_one_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    text = Bench(monkeypatch, {GOOGLE: results(row("a.test", TIKHON), row("copy.test", TIKHON + " Читать далее"))}).ask()
    assert "только один сайт: «Тихон» — 1 (a.test)" in text


# --- капча и задержки ---
def test_captcha_does_not_stop_others(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: FakePage(scripts={RESULTS_JS: CAPTCHA}), YANDEX: results(row("b.test", TIKHON_TOO)),
                                BING: results(row("a.test", TIKHON))})
    for _ in range(4):
        assert "Источники сходятся" in bench.ask()
    asked = [url for url in bench.chrome.opened if url.startswith(GOOGLE)]
    assert len(asked) == 3 and len(bench.chrome.opened) == 11   # после трёх капч подряд Google не спрашиваем


def test_honest_empty_answer_is_not_a_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    empty = {RESULTS_JS: {"hits": [], "ai": "", "page": "По запросу ничего не найдено"}}
    bench = Bench(monkeypatch, {address: FakePage(scripts=empty) for address in (GOOGLE, YANDEX, BING)})
    for _ in range(4):
        bench.ask()
    assert len(bench.chrome.opened) == 12


def test_late_engine_is_not_awaited(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: results(row("a.test", TIKHON)), YANDEX: HangingPage(), BING: results(row("b.test", TIKHON_TOO))})
    assert "Яндекс (не успел)" in bench.ask()


# --- спор, нет ответа, глубокий поиск ---
def test_dispute_is_shown_to_model(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: results(row("a.test", TIKHON)), YANDEX: results(row("b.test", PROKHOR)),
                                "https://a.test": site(TIKHON), "https://b.test": site(PROKHOR)}, ai="Тихон")
    text = bench.ask()
    assert "СПОРЯТ" in text and TIKHON in text and PROKHOR in text and "ПО НАЙДЕННОМУ" not in text
    assert bench.adviser.asked == 1 and "это ответ ИИ" in text
    assert bench.hints.is_disputed(QUESTION)   # голос ИИ спор не решает


def test_no_answer_is_said_openly(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: results(row("shop.test", EMPTY)), "https://shop.test": site(EMPTY)})
    text = bench.ask()
    assert "НЕ ВИДНО" in text and "сходятся" not in text and bench.adviser.asked == 1


def test_sites_are_read_if_results_are_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: results(row("shop.test", EMPTY), row("youtube.com", EMPTY)),
                                "https://shop.test": site(f"Меню\n{TIKHON} Так продолжалось много лет.")})
    text = bench.ask()
    assert "прочитана сама страница" in text and TIKHON in text and not bench.adviser.asked
    assert "https://youtube.com/a" not in bench.chrome.opened


def test_nothing_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Bench(monkeypatch, {}).ask() == ""


# --- слабые источники ---
def test_ai_and_foreign_tests_do_not_decide(monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(monkeypatch, {GOOGLE: results(row("quiz.test", TIKHON_TOO), ai=TIKHON)}, ai="Тихон")
    text = bench.ask()
    assert "обычные сайты его НЕ подтвердили" in text and "чужими тестами" in text and "это ответ ИИ" in text
    assert not bench.adviser.asked   # блок ИИ в выдаче Google уже ответил то же самое
    assert "https://quiz.test/a" not in bench.chrome.opened


# --- вкладки закрываются всегда ---
def test_silent_site_does_not_leave_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("solver.sources.site_reader._SITE_SECONDS", 0.1)
    Bench(monkeypatch, {GOOGLE: results(row("shop.test", EMPTY)), "https://shop.test": HangingPage()}).ask()


@pytest.mark.parametrize("is_id_late", [False, True], ids=["идёт чтение", "вкладка ещё открывается"])
def test_stop_closes_tabs(monkeypatch: pytest.MonkeyPatch, is_id_late: bool) -> None:
    real_sleep, send = asyncio.sleep, FakeSession.send

    async def slow_send(self: FakeSession, command: str, params: dict | None = None) -> dict:
        answer = await send(self, command, params)
        if is_id_late and command == "Target.createTarget":
            await real_sleep(0.1)   # вкладка уже есть, а программа её id ещё не знает
        return answer

    monkeypatch.setattr(FakeSession, "send", slow_send)
    bench = Bench(monkeypatch, {address: HangingPage() for address in (GOOGLE, YANDEX, BING)})

    async def run() -> None:
        work = asyncio.create_task(bench.researcher.find("ws://chrome", None, [QUESTION], QUESTION.text))
        await real_sleep(0.05)
        assert len(bench.chrome.pages) == 3
        work.cancel()
        await asyncio.wait({work})
        assert work.cancelled() and not bench.chrome.pages

    asyncio.run(run())


# --- мелочи ---
def test_query_has_no_personal_data() -> None:
    search = WebSearch(Settings(registration_name="Ветров Иван"))
    assert search.clean("Ветров Иван ivan@mill.test Кто зажигал фонарь?") == "Кто зажигал фонарь?"


def test_question_without_options_needs_only_facts() -> None:
    evidence = SearchEvidence(Question.from_page({"type": "text", "text": "Кто зажигал фонарь на старой мельнице?"}))
    assert not evidence.is_countable and evidence.has_answer(TIKHON)
    assert not evidence.has_answer("Кто зажигал фонарь на старой мельнице?")


def test_answer_after_question_counts() -> None:
    assert SearchEvidence(QUESTION).supported_option("Кто зажигал фонарь на мельнице? Ответ: Прохор") == "Прохор"


def test_addresses() -> None:
    packed = base64.urlsafe_b64encode("https://ru.mill.test/страница".encode()).decode().rstrip("=")
    assert real_link(f"https://www.bing.com/ck/a?!&&p=1&u=a1{packed}&ntb=1") == "https://ru.mill.test/страница"
    assert site_name("https://ru.wikipedia.org › wiki › Мельница") == "wikipedia.org" and site_name("http://a.com.ua/x") == "a.com.ua"


def test_report_is_short_and_shows_both_sides() -> None:
    hits = [SearchHit(f"site{i}.test", "Заголовок", f"Текст номер {i}. " * 60) for i in range(20)]
    findings = SearchFindings("запрос", [EngineAnswer("Google", hits)], SourceMerger().merge([EngineAnswer("Google", hits)]))
    assert len(SearchReport(3000).build(findings, "")) < 3700


# --- чтение настоящей разметки (упрощённая копия выдач Google и Bing от 2026-12-28) ---
GOOGLE_HTML = """<div id="top"><section><div><strong>Обзор от ИИ</strong></div><div><p>Фонарь на мельнице зажигал Тихон, так пишут
  почти все найденные страницы, и других имён в них не встречается вовсе, хотя полной уверенности в этом нет.</p></div></section></div>
<div id="search"><h2>Результаты поиска</h2>
<div><div><a href="/goto?url=CAES1"><h3>Старая мельница</h3><div>Краевед</div><div>https://www.mill.test › istoria</div></a></div>
  <div>5 авг. 2019 г. — Фонарь зажигал Тихон.</div></div>
<div><div><a href="/goto?url=CAES2"><h3>Лампы оптом</h3><div>https://shop.test › lamp</div></a></div><div>Реклама</div><div>Купить лампу.</div></div>
</div>"""
BING_HTML = """<ol><li><div class="cht_ans_root"><h1>Кто зажигал фонарь</h1><p>Это был Тихон.</p></div></li></ol>
<ol id="b_results"><li><div>mill.test</div><div>https://mill.test › a</div><h2><a href="https://www.bing.com/ck/a?u=a1x">Мельница</a></h2>
  <p>Фонарь зажигал Тихон.</p></li></ol>"""


@pytest.mark.parametrize("html, selector, ai", [(GOOGLE_HTML, "#search", "Фонарь на мельнице"), (BING_HTML, "#b_results", "Кто зажигал")],
                         ids=["Google", "Bing"])
def test_reads_results_page(html: str, selector: str, ai: str) -> None:
    async def run() -> dict:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            await page.set_content(html)
            state = await page.evaluate(RESULTS_JS, selector)
            await browser.close()
            return state

    state = asyncio.run(run())
    assert len(state["hits"]) == 1 and state["ai"].startswith(ai)
    hit = state["hits"][0]
    assert "зажигал Тихон." in hit["text"] and "https" not in hit["text"] and "mill.test" in hit["address"]


