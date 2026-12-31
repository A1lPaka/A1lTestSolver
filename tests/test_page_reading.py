"""Чтение страницы без браузера: разбор найденного, описание для модели, отрывки из конспекта, балл."""
import asyncio
from typing import Any

import pytest
from playwright.async_api import async_playwright

from solver.page import (
    PageButton, PageDescriber, PageSnapshot, PageView, PassagePicker, ProgressCounter, QuestionDescriber, QuestionReader,
    QuestionWaiter,
)
from solver.page.question_lines import QuestionLines
from solver.page.result import ScoreText
from solver.page_js import _ANALYZE_JS
from solver.page_phrases import RESULT_PAGE_RE
from solver.questions import Question, QuestionRules
from solver.questions.cleaner import QuestionTextCleaner
from solver.run.settings import Settings


def question(type_: str = "single", text: str = "Столица Франции?", **parts: Any) -> Question:
    return Question.from_page({"type": type_, "text": text, **parts})


def options(*texts: str) -> list[dict[str, str]]:
    return [{"id": f"o{i}", "text": text} for i, text in enumerate(texts)]


class FakeTab:
    async def shadows(self) -> list:
        return []

    """Вместо вкладки: на каждый взгляд отдаёт следующую заготовленную страницу, последнюю повторяет."""

    def __init__(self, *pages: Any) -> None:
        self._pages = list(pages)
        self.live_test_frame = None
        self.reads = 0

    def frames(self) -> list[str]:
        return ["фрейм"]

    async def run_in_frames(self, frames: list, js: str, make_arg: Any = None, timeout: float = 4) -> list:
        self.reads += 1
        return [self._pages.pop(0) if len(self._pages) > 1 else self._pages[0]]

    async def run_everywhere(self, js: str) -> list:
        return await self.run_in_frames(self.frames(), js)

    async def scroll_test(self) -> None:
        pass


def page(*questions: dict, nav: tuple = (), counter: str = "") -> dict:
    return {"questions": list(questions), "nav": list(nav), "final": [], "counter": counter}


class TestReader:
    def test_finds_questions_and_buttons(self) -> None:
        nav = ({"id": "b1", "text": "Далее", "disabled": True}, {"id": "b2", "text": "Ответить", "disabled": False})
        tab = FakeTab(page({"type": "single", "text": "Столица?", "options": options("Рим", "Осло")}, nav=nav, counter="3"))
        snapshot = asyncio.run(QuestionReader(tab).read())
        assert [q.text for q in snapshot.questions] == ["Столица?"] and snapshot.counter == "3"
        assert [b.text for b in snapshot.active_next_buttons] == ["Ответить"]
        assert snapshot.find(snapshot.questions[0].key) is snapshot.questions[0]

    def test_remembers_text_from_picture(self) -> None:
        data = {"type": "single", "text": "", "textimg": True, "qimg": "b", "picsrc": "1.png", "options": options("1", "2")}
        reader = QuestionReader(FakeTab(page(data)))
        first = asyncio.run(reader.read()).questions[0]
        reader.remember_picture_text(first, "Сколько будет 1 + 1?")
        again = asyncio.run(reader.read()).questions[0]
        assert first.text == again.text == "Сколько будет 1 + 1?" and again.key == first.key

    def test_restores_pair_texts_changed_by_site(self) -> None:
        pairs = {"type": "pairs", "text": "Соедините", "left": ["Ом¹", "Вольт"], "right": ["R¹", "U"]}
        reader = QuestionReader(FakeTab(page(pairs)))
        reader.remember_pairs(["Ом", "Вольт"], ["R", "U"])
        restored = asyncio.run(reader.read()).questions[0].pairs
        assert (restored.left, restored.right) == (["Ом", "Вольт"], ["R", "U"])


class NoResult:
    """Итога теста на странице нет."""

    async def is_result_page(self) -> bool:
        return False

    async def notice_foreign_lines(self) -> None:
        pass


class TestWaiter:
    def test_waits_for_next_question_after_answer(self) -> None:
        tab = FakeTab(page(), page({"type": "single", "text": "Новый?", "options": options("да", "нет")}))
        waiter = QuestionWaiter(tab, QuestionReader(tab), NoResult(), lambda q: False, Settings())
        waiter.answer_given()
        assert [q.text for q in asyncio.run(waiter.wait()).questions] == ["Новый?"]

    def test_does_not_wait_twice_on_same_page(self) -> None:
        tab = FakeTab(page())
        waiter = QuestionWaiter(tab, QuestionReader(tab), NoResult(), lambda q: False, Settings())
        waiter.answer_given()
        asyncio.run(waiter.wait(timeout=0.1))
        reads = tab.reads
        asyncio.run(waiter.wait(timeout=0.1))
        assert tab.reads == reads + 1


class TestWaitBeforeFinish:
    @staticmethod
    def reads(final: list[dict], is_waited: bool) -> int:
        """Сколько раз прочитана страница перед концом теста. Один раз — значит, не ждали."""
        tab = FakeTab(page() | {"final": final})
        waiter = QuestionWaiter(tab, QuestionReader(tab), NoResult(), lambda q: False, Settings())
        waiter.answer_given()
        if is_waited:
            asyncio.run(waiter.wait(timeout=0.1))
        before = tab.reads
        asyncio.run(waiter.wait_before_finish(timeout=0.1))
        return tab.reads - before

    def test_waits_once(self) -> None:
        final = [{"text": "Сдать тест", "id": "f", "disabled": False}]
        assert self.reads(final, is_waited=True) == 1
        assert self.reads(final, is_waited=False) > 1   # на этой странице ещё не ждали
        assert self.reads([], is_waited=True) > 1       # кнопки сдачи нет: вопрос ещё может появиться


def test_progress_keeps_furthest_counter() -> None:
    progress = ProgressCounter(FakeTab([7, 10], [1, 5], None))
    assert [asyncio.run(progress.update()) for _ in range(3)] == [(7, 10)] * 3


def test_page_gives_long_question_whole() -> None:
    """Страница режет длинный вопрос с начала, но рядом отдаёт его целиком. Шапка сайта в него не попадает."""
    end = "Отвечайте про своё состояние в целом, без оглядки на событие. " * 8
    card = (f"<h3>1 Было ли с вами такое событие? {end}</h3>"
            "<label><input type=radio name=a>Да</label><label><input type=radio name=a>Нет</label>")

    async def read() -> dict:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            tab = await browser.new_page()
            await tab.set_content(f"<nav>Меню сайта</nav><main><section>{card}</section></main>")
            found = await tab.evaluate(_ANALYZE_JS, "q")
            await browser.close()
            return found["questions"][0]
    q = Question.from_page(asyncio.run(read()))
    assert q.text.startswith("…") and q.full_text.startswith("1 Было ли с вами такое событие?")


class TestDescriber:
    @staticmethod
    def describe(q: Question, is_stuck: bool = False) -> str:
        return QuestionDescriber(QuestionRules()).describe(1, q, is_literary=False, is_answer_stuck=is_stuck)

    def test_choice(self) -> None:
        assert self.describe(question(options=options("Париж", "Рим"))) == (
            "В1 [один ответ] «Столица Франции?»\n   варианты: «Париж» | «Рим»")

    def test_long_question_keeps_its_beginning(self) -> None:
        end = "слово " * 60
        q = question(text="…" + end, fulltext="Было ли с вами такое? " + end, options=options("Да", "Нет"))
        assert "Было ли с вами такое?" in self.describe(q)

    def test_gaps_are_numbered(self) -> None:
        text = self.describe(question("text", "Небо ___, трава ___", fields=[{"id": "1"}, {"id": "2"}]))
        assert "«Небо [1], трава [2]»" in text and "впиши слово в такой форме" in text

    def test_opened_list_with_search(self) -> None:
        q = question("select", rows=[{"id": "r"}])
        assert "откроются при выборе" in self.describe(q)
        q.opened_items, q.opened_items_are_partial = ["Париж"], True
        assert "варианты: «Париж»" in self.describe(q) and "НЕ все варианты" in self.describe(q)

    def test_stuck_answer_gets_advice(self) -> None:
        assert "Поставь его через click" in self.describe(question(options=options("а", "б")), is_stuck=True)

    def test_final_button_waits_for_all_answers(self) -> None:
        q = question(options=options("Париж", "Рим"))
        snapshot = PageSnapshot([q], final_buttons=[PageButton("Сдать тест", "f")])
        describer = PageDescriber(QuestionDescriber(QuestionRules()), Settings())
        waiting = PageView(snapshot, [q], [q], stuck_keys=set(), has_answers=False, is_literary=False)
        finished = PageView(snapshot, [], [], stuck_keys=set(), has_answers=True, is_literary=False)
        assert "«Сдать тест»: сначала ответь на все вопросы" in describer.describe(waiting)
        assert "видна финальная кнопка «Сдать тест»" in describer.describe(finished)


class FakeLibrary:
    """Конспект из одного отрывка: как отрывки ищутся в большом тексте, здесь не важно."""
    is_empty = False

    def find(self, text: str, all_words: str, count: int = 0) -> list[str]:
        return ["Проводники тока: медь, графит, алюминий и серебро."]


class TestPassages:
    def test_finds_passage_with_answer(self) -> None:
        q = question(text="Какие вещества относятся к проводникам тока?", options=options("медь", "графит", "стекло"))
        PassagePicker(FakeLibrary(), QuestionRules()).pick([q], is_literary=False)
        assert q.passages and q.passages_have_answer

    def test_skips_literary_question_about_meaning(self) -> None:
        q = question(text="Почему медь и графит — тема рассказа?", options=options("медь", "графит"))
        PassagePicker(FakeLibrary(), QuestionRules()).pick([q], is_literary=True)
        assert not q.passages


@pytest.mark.parametrize("text, score", [
    ("Ваш результат: 64.29%", "64.29%"),
    ("Правильных ответов: 9 из 14", "Правильных ответов: 9 из 14"),
    ("Количество баллов 26 Максимально возможное количество баллов 28 Процент 92.86. Результат теста", "26 из 28 баллов (92.86%)"),
    ("Баллов: 1 из 1\nБаллов: 0 из 1", "1 из 2 баллов (сумма по вопросам), 1 из 1 Баллов"),
    ("Результаты теста\nТы — Блум", "Ты — Блум"),
    ("Мой результат\nРезультат\nДафна\nДафна — самая смелая из всей компании. И ещё.", "Дафна — самая смелая из всей компании."),
    ("Какая скидка больше: 50% или 30%?", ""),
])
def test_score_text(text: str, score: str) -> None:
    assert ScoreText(text).find() == score


@pytest.mark.parametrize("line, is_result", [
    ("8. Как верно сравнить дроби 5/6 и 4/5?*", False),
    ("набрано 40 тонн", False),
    ("Верно: 5/6", True),
    ("Верно 5 из 6", True),
    ("Ваш балл: 8 баллов из 10", True),
    ("Правильных ответов: 7 из 10", True),   # экран результата тоже может прочитаться как вопрос
])
def test_question_is_not_result(line: str, is_result: bool) -> None:
    """Слова о результате внутри самого вопроса — не результат, а рядом с ним — результат."""
    lines = QuestionLines()
    lines.remember(question(text="Как верно сравнить дроби 5/6 и 4/5? *", options=options("5/6 больше 4/5", "набрано 40 тонн")))
    lines.remember(question(text="Правильных ответов: 7 из 10. Оцените тест", options=options("1", "2")))
    assert bool(RESULT_PAGE_RE.search(lines.drop_from(f"Далее\n{line}\n35 %"))) is is_result


def test_word_before_dash_is_not_a_verdict() -> None:
    """Вывод теста-личности стоит в начале строки. «Просто вы заплакали - и» — кусок чужого вопроса."""
    assert ScoreText("Ваш результат\nВы — Филин").find() == "Вы — Филин"
    assert ScoreText("Тест пройден\nПросто вы заплакали - и ушли").find() == ""


@pytest.mark.parametrize("text, score", [
    ("Тест пройден!\nВерно 6 из 7\n95%\n2%", "Верно 6 из 7"),
    ("Тест пройден!\nВерно 3 из 4\n75%", "Верно 3 из 4, 75%"),
    ("Ваш результат: 4 из 5 баллов. Самый частый балл: 3 из 5 баллов", "4 из 5 баллов"),
    ("Средний результат\n61%\nВаш результат\n80%", "80%"),
    ("Ваш результат 7 баллов, лучше, чем у других", ""),
])
def test_scores_of_other_people(text: str, score: str) -> None:
    assert ScoreText(text).find() == score


def test_label_above_options_is_not_question_text() -> None:
    clean = QuestionTextCleaner().clean
    assert clean("4 вопрос Кто живёт в дупле? Варианты ответов:") == "4 вопрос Кто живёт в дупле?"
    assert clean("Сколько здесь варианты ответов") == "Сколько здесь варианты ответов"
