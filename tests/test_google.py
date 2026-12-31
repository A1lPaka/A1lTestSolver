"""Решатель «Google ИИ-поиск»: Google подставной, страницы теста настоящие (tests/pages), в скрытом браузере."""
import asyncio
import io
import re
from collections.abc import Callable
from pathlib import Path
from random import Random
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from playwright.async_api import Page, async_playwright

from drag_page import KEY, LEFT, RIGHT, drag_page
from page_player import PagePlayer
from solver.events import (
    AnswerGiven, Event, HelpNeeded, HumanDone, HumanNeeded, HumanPlace, ThinkingDone, ThinkingStarted,
)
from solver.google import GoogleSolver
from solver.google.exact_answer import ExactAnswer
from solver.google.forms_list import form_for
from solver.google.google_chat import GoogleChat
from solver.google.google_prompt import GooglePrompt, verdict
from solver.session.missed_question import MissedQuestion
from solver.page.question_camera import QuestionCamera
from solver.page import PageSnapshot
from solver.page.describer import QuestionDescriber
from solver.page_js import _ANALYZE_JS
from solver.privacy import PrivacyFilter
from solver.questions import Question, QuestionRules
from solver.run.settings import Settings
from solver.run.preparation import TestPreparation
from solver.session import TestSubject
from solver.sources import ReferenceLibrary
from solver.sources.ai_mode_page import AiModePage, AiPageState

PAGES = Path(__file__).resolve().parent / "pages"
FINAL_BUTTON = re.compile(r"клик: .*(сдать|завершить|закончить|готово\b|проверить ответы)", re.I)


def question(type_: str, text: str, **parts: Any) -> Question:
    found = Question.from_page({"type": type_, "text": text, **parts})
    found.key = found.make_key()
    return found


def choice(text: str, *options: str, type_: str = "single", **parts: Any) -> Question:
    return question(type_, text, options=[{"id": f"o{i}", "text": option} for i, option in enumerate(options)], **parts)


# --- разбор ответа ---
@pytest.mark.parametrize("reply, answer", [
    ("ОТВЕТ: 2\nХотите, объясню подробнее?", "2"),
    ("ОТВЕТ:\n2, 4\nМогу разобрать делители.", "2, 4"),
    ("**ОТВЕТ: since**.", "since"),
    ("Думаю, что второй.", ""),
    ("ОТВЕТ:", ""),
])
def test_verdict(reply: str, answer: str) -> None:
    assert verdict(reply) == answer


@pytest.mark.parametrize("reply, values", [
    ("2", ["Юпитер"]), ("2)", ["Юпитер"]), ("2) Юпитер", ["Юпитер"]), ("Вариант 2", ["Юпитер"]), ("юпитер", ["Юпитер"]),
    ("4", None), ("0", None), ("2, 3", None), ("2-3", None), ("2.5", None), ("2) Марс", None), ("Сатурн", None), ("", None),
])
def test_single(reply: str, values: list[str] | None) -> None:
    planet = choice("Какая планета больше?", "Марс", "Юпитер", "Венера")
    assert form_for(planet).values(planet, reply) == values


@pytest.mark.parametrize("reply, count, values", [
    ("1, 3", 0, ["11", "2"]), ("1 и 3", 2, ["11", "2"]), ("3", 0, ["2"]),
    ("1, 3", 3, None), ("1, 7", 0, None), ("1, 1", 0, None), ("", 0, None),
])
def test_multi(reply: str, count: int, values: list[str] | None) -> None:
    primes = choice("Какие числа простые?", "11", "15", "2", type_="multi")
    primes.required_count = count
    assert form_for(primes).values(primes, reply) == values


def test_text_and_slider() -> None:
    gaps = question("text", "Сутки длятся ___ часа, год ___ дней", fields=[{"id": "a"}, {"id": "b"}])
    slider = question("text", "35 % от 240", fields=[{"id": "a", "slider": True, "min": 0, "max": 100, "step": 1}])
    form = form_for(gaps)
    assert form.values(gaps, "24 | 365") == form.values(gaps, "1) 24 | 2) 365") == ["24", "365"]
    assert form.values(gaps, "24") is None and form.values(gaps, "24 | ") is None
    assert form.values(slider, "84") == ["84"] and form.values(slider, "840") is None and form.values(slider, "много") is None
    assert "от 0 до 100 с шагом 1" in form.instruction(slider)


def test_links_and_order() -> None:
    cards = question("match_drag", "Разложите", items=[{"id": t, "text": t} for t in ("кит", "щука", "орёл")],
                     zones=[{"id": t, "text": t} for t in ("рыбы", "птицы")])
    form = form_for(cards)
    assert form.values(cards, "A → 0, B → 1, C → 2") == ["щука → рыбы", "орёл → птицы"]   # кит лишний
    assert form.values(cards, "А -> 1; В — 1; С: 2") == ["кит → рыбы", "щука → рыбы", "орёл → птицы"]   # русские А, В, С
    assert all(form.values(cards, bad) is None for bad in (
        "B → 1, C → 2", "A → 0, B → 1, C → 1", "A → 0, B → 0, C → 0", "A → 3, B → 1, C → 2", "D → 1", "A → 1, A → 2", "кит → рыбы", ""))
    order = question("order", "По порядку", items=[{"id": t, "text": t} for t in ("два", "три", "один")])
    assert form_for(order).values(order, "3, 1, 2") == form_for(order).values(order, "3 → 1 → 2") == ["один", "два", "три"]
    assert all(form_for(order).values(order, bad) is None for bad in ("3, 1", "3, 1, 1", "3, 1, 4", "один, два, три", ""))


def lists(text: str, *items: list[str], labels: tuple[str, ...] = ("H", "O")) -> Question:
    return question("match", text, rows=[{"id": label, "sid": "s", "label": label, "options": [
        {"i": i, "text": item} for i, item in enumerate(row)]} for label, row in zip(labels, items)])


def test_lists_in_rows() -> None:
    own = lists("Вставьте слова", ["is", "are"], ["in", "on", "at"])
    form = form_for(own)
    assert form.values(own, "1 → 2, 2 → 3") == ["are", "at"] and "2) O: 1 — in; 2 — on; 3 — at" in form.parts(own)
    assert form.values(own, "1 → 3, 2 → 1") is None and form.values(own, "1 → 2") is None   # в первой строке пунктов два
    assert form.obstacle(lists("Соотнесите", ["А", "Б"], ["А", "Б"])) and not form.obstacle(own)
    assert not form.obstacle(lists("Соотнесите. А) газ Б) металл", ["А", "Б"], ["А", "Б"]))
    dates = lists("Расставьте события по порядку", ["1", "2"], ["1", "2"])
    assert not form.obstacle(dates) and "1 — первое" in form.parts(dates)[-1]


# --- запрос ---
def prompt_maker(settings: Settings = Settings(), notes: str = "", **subject: Any) -> GooglePrompt:
    library, rules = ReferenceLibrary(settings), QuestionRules()
    library.add("конспект", notes)
    return GooglePrompt(settings, TestSubject(**subject), library, rules,
                        PrivacyFilter([settings.registration_name, settings.registration_school]))


def test_prompt_has_no_private_data() -> None:
    asked = choice("Студент: Иванов Иван Группа: ИС-21 ivan@mail.test Какая планета больше?", "Марс", "Юпитер")
    prompt = prompt_maker(Settings(registration_name="Пётр Смирнов")).build(asked, form_for(asked))
    assert "Какая планета больше?\nВарианты:\n1) Марс\n2) Юпитер\n" in prompt and "«ОТВЕТ: 2»" in prompt
    assert not re.search("Иванов|ИС-21|mail|Смирнов", prompt)


def test_prompt_takes_only_suitable_passage() -> None:
    notes = ("Мастер Тихон каждый вечер зажигал фонарь на старой мельнице у реки. Масло для лампы привозили из города. "
             "Дети прибегали смотреть на огонёк и слушать истории мастера о далёких странах и больших кораблях. "
             "Поезда северной ветки ходят строго по расписанию. Кондуктор проверяет билеты у каждого пассажира. "
             "Зимой вагоны отапливают углём, а летом открывают окна, чтобы в купе было не слишком жарко и душно. "
             "На станции продают пирожки, чай и свежие газеты, поэтому стоянка длится целых пятнадцать минут. ")
    notes += " ".join(f"Комната {i}: стоит шкаф высотой {i * 3} см, рядом кресло и ковёр размером {i * 7} см." for i in range(60))
    asked = choice("Кто зажигал фонарь на старой мельнице?", "Тихон", "Ефим")
    other = choice("Какой газ нужен для горения?", "Азот", "Кислород")
    maker = prompt_maker(Settings(google_chat_notes_chars=100), notes=notes)   # такой конспект в чат не помещается
    assert len(maker.opening()) == 1
    prompt = maker.build(asked, form_for(asked))
    assert "Мастер Тихон" in prompt and len(prompt) < 2500
    assert "Отрывок" not in maker.build(other, form_for(other))


def test_long_notes_give_many_passages() -> None:
    """Конспект, который не поместился в чат: к вопросу идут отрывки из разных его мест, а не только три."""
    chance, syllables = Random(1), "ба ве ги до жу за ки ло му не по ру са ту фе хо".split()

    def story() -> str:
        return " ".join("".join(chance.choices(syllables, k=4)) for _ in range(50)) + ". "
    notes = " ".join(story() + (f"Маяк номер {i} построил мастер Ефим из посёлка {i}." if i % 10 == 0 else "") for i in range(60))
    asked = question("text", "Какие маяки построил мастер Ефим?", fields=[{"id": "a"}])
    prompt = prompt_maker(Settings(google_chat_notes_chars=100), notes=notes).build(asked, form_for(asked))
    assert prompt.count("построил мастер Ефим из посёлка") >= 5 and len(prompt) < 5000


def test_notes_go_to_chat_in_parts() -> None:
    notes = "Пишите на notes@mail.test. " + " ".join(f"Правило {i}: число {i} записано в таблице под своим номером." for i in range(300))
    maker = prompt_maker(notes=notes)
    hello, *parts = maker.opening()
    text = " ".join(part.partition("\n")[2] for part in parts).replace("\n", " ")
    assert len(hello) < 300 and len(parts) > 2 and all(len(part) < 5200 for part in parts)
    assert text.count("Правило") == 300 and "записано в таблице" in parts[-1] and "mail" not in text   # ничего не потеряно и не повторено
    asked = choice("Под каким номером число 7?", "7", "8")
    assert "в конспекте выше" in maker.build(asked, form_for(asked)) and "Правило" not in maker.build(asked, form_for(asked))


def test_prompt_for_book_and_persona() -> None:
    asked = choice("Почему герой ушёл?", "Обиделся", "Устал")
    about_me = choice("Какой твой любимый цвет?", "Синий", "Зелёный")
    maker = prompt_maker(Settings(persona="пират"), literary="Чайка")
    assert "по произведению: Чайка" in maker.build(asked, form_for(asked)) and "пират" not in maker.build(asked, form_for(asked))
    assert "от лица персонажа: пират" in maker.build(about_me, form_for(about_me))


# --- точный расчёт ---
MATRIX = "Найдите определитель матрицы A = [[2, 3], [4, 1]]"


@pytest.mark.parametrize("asked, google, values", [
    (choice(MATRIX, "10", "-10", "14"), ["10"], ["-10"]),
    (choice(MATRIX, "10", "−10", "14"), ["−10"], ["−10"]),
    (choice(MATRIX, "10", "14"), ["10"], ["10"]),                              # такого варианта нет: молчим
    (choice("Найдите определитель матрицы 2A, если A = [[2, 3], [4, 1]]", "-40", "-10"), ["-40"], ["-40"]),
    (choice("При каком k определитель [[2, 3], [4, 1]] равен k?", "3", "-10"), ["3"], ["3"]),
    (question("text", MATRIX, fields=[{"id": "a"}]), ["10"], ["-10"]),
    (question("text", "Решите систему x + y = 3; x - y = 2 и найдите y", fields=[{"id": "a"}]), ["1"], ["0.5"]),
    (question("text", "Решите систему x + y = 3; x - y = 2 и найдите y", fields=[{"id": "a"}]), ["1/2"], ["1/2"]),
    (question("text", "Решите систему x + y = 3; x - y = 2. Найдите x + 2y", fields=[{"id": "a"}]), ["3,5"], ["3,5"]),
])
def test_exact_answer(asked: Question, google: list[str], values: list[str]) -> None:
    assert ExactAnswer().check(asked, google) == values


# --- прохождение страниц ---
class FakeGoogle:
    """Вместо GoogleChat. answers — слова вопроса и верные ответы; номера берёт из самого запроса, как настоящий."""

    def __init__(self, answers: dict[str, list[str]], *first_replies: AiPageState | str) -> None:
        self._answers = answers
        self._first = list(first_replies)   # что ответить на первые запросы вместо верного
        self.prompts: list[str] = []
        self.shots: list[bytes | None] = []
        self.late = ""   # что допишет, пока ждём человека

    @property
    def is_still_thinking(self) -> bool:
        return bool(self.late)

    async def late_answer(self) -> str:
        answer, self.late = self.late, ""
        return answer

    def use_opening(self, messages: list[str]) -> None:
        self.opening = messages

    async def ask(self, browser: Any, prompt: str, jpeg: bytes | None = None) -> AiPageState:
        self.prompts.append(prompt)
        self.shots.append(jpeg)
        reply = self._first.pop(0) if self._first else self._reply(prompt)
        return reply if isinstance(reply, AiPageState) else AiPageState(reply, True)

    async def close(self) -> None:
        pass

    def _for_place(self, before: str) -> str:
        """Поле узнаём по ближайшим словам перед ним."""
        words = max((words for words in self._answers if words in before), key=before.rfind)
        return self._answers[words][0]

    def _reply(self, prompt: str) -> str:
        if "Поля для ответа" in prompt:
            places = re.findall(r"^\d+\) (.*?) ___", prompt, re.M)
            places = [prompt.split(f"[{place}]")[0] if f"[{place}]" in prompt else place for place in places]
            return "ОТВЕТ:\n" + " | ".join(self._for_place(place) for place in places) + "\nХотите, объясню?"
        wanted = next(answers for words, answers in self._answers.items() if words in prompt.split("\n")[0])
        labels = {text: label for label, text in re.findall(r"^(\w+)\) (.*)$", prompt, re.M)}
        if "Элементы:" in prompt:
            return "ОТВЕТ: " + ", ".join(labels[text] for text in wanted)
        if "→" in prompt:
            pairs = [pair.split(" → ") for pair in wanted]
            if "Карточки:" in prompt:   # о лишних карточках нужно сказать отдельно
                cards = prompt.split("Карточки:\n")[1].split("\nМеста:")[0].split("\n")
                labels["лишняя"] = "0"
                pairs += [[card[3:], "лишняя"] for card in cards if card[3:] not in [left for left, _ in pairs]]
            return "ОТВЕТ:\n" + ", ".join(f"{labels[left]} → {labels[right]}" for left, right in pairs) + "\nХотите ещё?"
        numbers = labels
        if "написаны красным" in prompt:
            return "ОТВЕТ: " + ", ".join(wanted)
        if "Варианты:" in prompt:
            return "ОТВЕТ: " + ", ".join(numbers[text] for text in wanted) + "\nХотите, объясню?"
        return "ОТВЕТ:\n" + " | ".join(wanted) + "\nХотите, объясню?"


# После работы программы человек жмёт последнюю кнопку теста, и страница сама пишет балл.
# «Проверить…» программа нажимает сама (так часто называется кнопка ответа): тогда балл уже на экране
# Второе нажатие — для окна «Вы уверены?». Кнопки рекламы и баннера cookie не считаются.
FINISH_JS = """() => { for (let i = 0; i < 2; i++) if (!document.body.innerText.includes('Результат: '))
  [...document.querySelectorAll('button')].filter(b => b.innerText !== 'Назад' && b.offsetParent && !b.closest('.veil,.cook')).pop()?.click(); }"""


async def solve(name: str | Path, google: FakeGoogle, listen: Callable[[Page, Event], Any] = lambda page, event: None,
                stop_at_human: bool = False, seconds: float = 35, **settings: Any) -> SimpleNamespace:
    """Проходит страницу до конца. listen — человек: может вмешаться, получив событие.
    stop_at_human — человек не пришёл, и через секунду нажали «Стоп»."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        play, page = await PagePlayer(browser, (name if isinstance(name, Path) else PAGES / f"{name}.html").as_uri(), 0)._open()
        events, tasks = [], []

        def tell(event: Event) -> None:
            events.append(event)
            if stop_at_human and isinstance(event, HumanNeeded):
                asyncio.get_running_loop().call_later(1.2, work.cancel)
            act = listen(page, event)
            if act is not None:
                tasks.append(asyncio.ensure_future(act))

        solver = GoogleSolver(Settings(auto_advance_wait=0.2, next_question_wait=2, human_answer_pause=1, **settings), tell)
        solver._chat = google

        async def attach(ws_url: str, tab_id: str) -> None:
            solver._tab.browser, solver._tab.page = browser, page
        solver._tab.attach = attach
        await solver.connect("", SimpleNamespace(id="t"), TestPreparation(Settings(), None, None, tell))
        work = asyncio.ensure_future(solver.run())
        await asyncio.wait({work}, timeout=seconds)
        for task in tasks:
            if task.done():
                task.result()   # у «человека» не получилось — это ошибка самого теста
        error = "не закончил" if not work.done() else "остановлен" if work.cancelled() else work.exception()
        work.cancel()
        inputs = await page.evaluate("""() => [...document.querySelectorAll('input')].map(e =>
            /radio|checkbox/.test(e.type) ? (e.checked ? '+' + e.closest('label').innerText.trim() : '') : e.value).filter(Boolean)""")
        found = SimpleNamespace(events=events, inputs=inputs, actions=list(play.actions), error=error, prompts=google.prompts, shots=google.shots,
                                answers=[record.values for record in solver.answers], is_right=False, report="")
        if error is None:
            await page.evaluate(FINISH_JS)
            found.report = await page.evaluate("() => document.body.innerText")
            found.is_right = bool(re.search(r"Результат: (\d+) из \1 ", found.report))
        await browser.close()
        assert not [action for action in found.actions if FINAL_BUTTON.search(action)], "нажата кнопка сдачи теста"
        return found


RADIO = {"7 × 8": ["50"], "простые": ["11", "2", "13"], "кровь": ["Сердце"], "материки": ["Африка", "Антарктида", "Южная Америка"],
         "часть речи": ["Наречие"], "космос": ["Юрий Гагарин"]}
RADIO_DONE = ["+50", "+11", "+2", "+13", "+Сердце", "+Африка", "+Антарктида", "+Южная Америка", "+Наречие", "+Юрий Гагарин"]
TEXTS = {"положительный корень": ["7"], "переход вещества": ["сублимация"], "Бастилии": ["14 июля 1789"], "выпадет ровно": ["0,375"],
         "Отцы и дети": ["Тургенев"], "серной кислоты": ["98"]}


def test_one_and_many() -> None:
    done = asyncio.run(solve("01a_radio_checkbox", FakeGoogle(RADIO)))
    assert done.error is None and done.inputs == RADIO_DONE and len(done.prompts) == 6
    assert not any(isinstance(event, HumanNeeded) for event in done.events)


def test_typed_answers_and_date() -> None:
    """Дату программа ставит сама, человека не зовёт."""
    done = asyncio.run(solve("02a_vvod", FakeGoogle(TEXTS)))
    assert done.error is None and done.inputs == ["0,375", "Тургенев", "98"]
    assert done.answers == [["7"], ["сублимация"], ["14 июля 1789"], ["0,375"], ["Тургенев"], ["98"]]
    assert "Чему равна молярная масса" in done.prompts[-1]   # начало вопроса не обрезано
    assert not [event for event in done.events if isinstance(event, HumanNeeded)] and done.is_right, done.report


def test_all_sliders_even_handmade() -> None:
    done = asyncio.run(solve("13a_polzunok", FakeGoogle({"5x": ["12"], "293": ["20"], "числа 180": ["25"]})))
    assert done.error is None and done.answers == [["12"], ["20"], ["25"]] and done.is_right, done.report
    assert not [event for event in done.events if isinstance(event, HelpNeeded)]


def test_unknown_last_question(tmp_path: Path) -> None:
    """Последний вопрос программа не распознаёт: здесь ручка ничем не выдаёт, что её двигают. Молчать об этом нельзя."""
    page = (PAGES / "13a_polzunok.html").read_text(encoding="utf-8").replace("cursor: grab;", "").replace("rg-knob", "rg-dot")
    (tmp_path / "page.html").write_text(page, encoding="utf-8")
    done = asyncio.run(solve(tmp_path / "page.html", FakeGoogle({"5x": ["12"], "293": ["20"]})))
    assert done.error is None and done.answers == [["12"], ["20"]]
    assert [event.text for event in done.events if isinstance(event, HelpNeeded)] == [
        "Вопрос 3 не распознан. Ответьте на него сами перед сдачей теста."]


def test_second_try_and_one_request_per_question() -> None:
    google = FakeGoogle(RADIO, "ОТВЕТ: 9")
    done = asyncio.run(solve("01a_radio_checkbox", google))
    assert done.inputs == RADIO_DONE and len(done.prompts) == 7
    assert "не по форме" in done.prompts[1] and "7 × 8" in done.prompts[1]


@pytest.mark.parametrize("replies", [[AiPageState(trouble="просит вход")], ["ОТВЕТ: 9", "Не знаю"]])
def test_human_answers_instead(replies: list) -> None:
    async def click(page: Page) -> None:
        await page.get_by_text("62", exact=True).click()

    google = FakeGoogle(RADIO, *replies)
    done = asyncio.run(solve("01a_radio_checkbox", google, lambda page, event: click(page) if isinstance(event, HumanNeeded) else None))
    assert done.error is None and done.inputs == ["+62", *RADIO_DONE[1:]] and done.answers[0] == ["ответил человек"]
    assert [event.place for event in done.events if isinstance(event, HumanNeeded)] == [HumanPlace.TEST]
    assert sum(isinstance(event, HumanDone) for event in done.events) == 1


@pytest.mark.parametrize("is_human_first", [False, True])
def test_late_answer_is_used_unless_human_was_first(is_human_first: bool) -> None:
    async def click(page: Page) -> None:
        await page.get_by_text("62", exact=True).click()

    google = FakeGoogle(RADIO, AiPageState(trouble="слишком долго думает"))
    ask = google.ask

    async def ask_slowly(*args: Any) -> AiPageState:
        state = await ask(*args)
        google.late = "ОТВЕТ: 1" if state.trouble else ""
        return state
    google.ask = ask_slowly
    done = asyncio.run(solve("01a_radio_checkbox", google,
                             lambda page, event: click(page) if is_human_first and isinstance(event, HumanNeeded) else None))
    assert done.error is None and sum(isinstance(event, HumanDone) for event in done.events) == 1
    assert (done.answers[0] == ["ответил человек"]) == is_human_first and (done.inputs[0] == "+62") == is_human_first
    assert done.inputs[1:] == RADIO_DONE[1:] and len(done.prompts) == 6


def test_nobody_answers_and_stop_works() -> None:
    """Человек не пришёл: программа ничего не ставит наугад, а остановка срабатывает и во время ожидания."""
    google = FakeGoogle(RADIO, AiPageState(trouble="не открылся"))
    done = asyncio.run(solve("01a_radio_checkbox", google, stop_at_human=True))
    assert done.error == "остановлен" and done.inputs == [] and not any(isinstance(e, AnswerGiven) for e in done.events)


# --- чат с Google ---
class FakeChatPage:
    """Вместо AiModePage. troubles — что случится на сообщениях по порядку, '' — всё в порядке."""

    def __init__(self, *troubles: str) -> None:
        self.troubles, self.said, self.chats, self.is_blocked = list(troubles), [], 0, False

    def __call__(self, window: Any) -> "FakeChatPage":
        return self

    def is_in(self, window: Any) -> bool:
        return True

    async def open(self, prompt: str, timeout: float) -> None:
        self.chats += 1
        await self.say(prompt, timeout)

    async def say(self, text: str, timeout: float, jpeg: bytes | None = None) -> None:
        self.said.append(text)
        self.trouble = self.troubles.pop(0) if self.troubles else ""

    async def state(self) -> AiPageState:
        return AiPageState(trouble=self.trouble) if self.trouble else AiPageState("ОТВЕТ: 2", True)

    async def tab_id(self) -> str:
        return "вкладка Google"


def chat_with(page: FakeChatPage, monkeypatch: pytest.MonkeyPatch) -> tuple[GoogleChat, list[Event]]:
    events: list[Event] = []

    def tell(event: Event) -> None:
        events.append(event)
        if isinstance(event, HumanNeeded):
            page.trouble = ""   # человек прошёл капчу

    solver = GoogleSolver(Settings(), tell)
    solver._tab.page = SimpleNamespace(is_closed=lambda: False)

    async def get(browser: Any) -> None:
        return None
    solver._chat._window = SimpleNamespace(get=get)
    solver._chat.use_opening(["привет", "конспект"])
    monkeypatch.setattr("solver.google.google_chat.AiModePage", page)
    return solver._chat, events


def test_thinking_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """Окно узнаёт, когда Google думает. Страница сломалась — конец всё равно придёт, иначе аватар думал бы вечно."""
    page = FakeChatPage()
    chat, events = chat_with(page, monkeypatch)
    asyncio.run(ask_all(chat, "первый"))
    assert events == [ThinkingStarted(), ThinkingDone()] * 3   # привет, конспект, вопрос

    async def broken() -> AiPageState:
        raise RuntimeError("вкладку закрыли")
    page.state = broken
    events.clear()
    assert asyncio.run(chat.ask(None, "второй")).trouble
    assert events and events[-1] == ThinkingDone() and events.count(ThinkingStarted()) == events.count(ThinkingDone())


async def ask_all(chat: GoogleChat, *prompts: str) -> list[AiPageState]:
    return [await chat.ask(None, prompt) for prompt in prompts]


def test_one_chat_for_whole_test(monkeypatch: pytest.MonkeyPatch) -> None:
    page = FakeChatPage()
    chat, _ = chat_with(page, monkeypatch)
    assert all(state.answer for state in asyncio.run(ask_all(chat, "первый", "второй")))
    assert page.said == ["привет", "конспект", "первый", "второй"] and page.chats == 1


@pytest.mark.parametrize("troubles, is_answered, chats", [(["не дописал"], True, 2), (["не дописал", "", "", "не дописал"], False, 3),
                                                         (["просит вход"], False, 2)])
def test_failure_is_repeated_once_in_new_chat(monkeypatch: pytest.MonkeyPatch, troubles: list[str], is_answered: bool, chats: int) -> None:
    page = FakeChatPage("", "", *troubles)
    chat, _ = chat_with(page, monkeypatch)
    first, second = asyncio.run(ask_all(chat, "первый", "второй"))
    assert bool(first.answer) == is_answered and second.answer and page.chats == chats
    assert page.said[:3] == ["привет", "конспект", "первый"] and page.said[-1] == "второй"


def test_slow_answer_is_waited_for_in_same_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    """Google думает дольше срока: чат не бросаем, а когда допишет — берём ответ и продолжаем в нём же."""
    page = FakeChatPage()
    chat, _ = chat_with(page, monkeypatch)
    chat._wait, chat._long_wait = 0.2, 0.5
    usual = page.state

    async def thinking() -> AiPageState:
        return AiPageState("Думаю", is_started=True) if page.said[-1] == "первый" else await usual()

    async def check() -> None:
        page.state = thinking
        assert (await chat.ask(None, "первый")).trouble and chat.is_still_thinking and await chat.late_answer() == ""
        page.state = usual
        assert await chat.late_answer() == "ОТВЕТ: 2" and not chat.is_still_thinking
        assert (await chat.ask(None, "второй")).answer
    asyncio.run(check())
    assert page.said == ["привет", "конспект", "первый", "второй"] and page.chats == 1


def test_captcha_waits_for_human(monkeypatch: pytest.MonkeyPatch) -> None:
    page = FakeChatPage("", "", "капча")
    chat, events = chat_with(page, monkeypatch)
    state, = asyncio.run(ask_all(chat, "вопрос"))
    assert state.answer == "ОТВЕТ: 2" and page.chats == 2   # после капчи чат начат заново, вместе с конспектом
    events = [event for event in events if not isinstance(event, ThinkingStarted | ThinkingDone)]
    assert [type(event) for event in events] == [HumanNeeded, HumanDone] and events[0].place is HumanPlace.GOOGLE
    assert events[0].tab_id == "вкладка Google"   # её откроет щелчок по уведомлению


def test_closed_captcha_window_is_not_waited_for() -> None:
    """Человек закрыл окно с капчей: адрес у закрытой страницы прежний, но ждать в ней уже нечего."""
    page = SimpleNamespace(url="https://www.google.com/sorry/index", is_closed=lambda: True)
    state = asyncio.run(AiModePage(page).state())
    assert state.trouble and not state.is_captcha and not state.needs_human   # значит, чат начнётся в новом окне


# --- вопросы картинками ---
CARDS = """<!DOCTYPE html><meta charset="utf-8"><style>.card{display:inline-block;position:relative;width:200px;height:140px;cursor:pointer;border:1px solid #ccc}
.card.active{border-color:#00f}.zoom{position:absolute;top:8px;left:8px;width:36px;height:36px}.error{opacity:0;height:20px}
.helper{position:absolute;left:-9999px;width:20px}</style><main id="quiz"><button onclick="draw()">Начать</button></main><script>
let n = 0;
function draw() {
  document.getElementById('quiz').innerHTML = n > 2 ? '<h2>Спасибо!</h2><p id="log">' + log.join() + '</p>' : `<img alt="" width="600" height="300" src="${PIC('gray')}">
    <div class="title">Вопрос #${n + 1}<span>*</span></div><div><input class="helper" type="text" tabindex="-1" aria-hidden="true">` +
    ['red', 'lime', 'blue', 'gray'].map((c, i) => `<div class="card" role="button" tabindex="0" onclick="pick(this, ${i + 1})"><img alt="${i + 1}" width="180" height="120" src="${PIC(c)}">
      <svg class="zoom" role="button" tabindex="0" aria-label="Открыть в отдельном окне" onclick="event.stopPropagation(); log.push('лупа')"><rect width="36" height="36"/></svg></div>`).join('') +
    '<div class="error" role="alert"></div></div>';
}
const log = [], PIC = c => `data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='200'><rect width='300' height='200' fill='${c}'/></svg>`;
function pick(card, i) { log.push(i); card.classList.add('active'); setTimeout(() => { n++; draw(); }, 150); }
</script>"""


def test_picture_cards_with_zoom_button(tmp_path: Path) -> None:
    """Матрицы WebAsk: в карточке кнопка-лупа, рядом служебное поле и прозрачный блок, а вместо условия — «Вопрос #1»."""
    page = tmp_path / "cards.html"
    page.write_text(CARDS, encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 4", "ОТВЕТ: 2", "ОТВЕТ: 3")))
    assert done.answers == [["4"], ["2"], ["3"]] and len(done.prompts) == 3 and all(done.shots)
    assert "на приложенной картинке" in done.prompts[0] and "от 1 до 4" in done.prompts[0]
    assert "лупа" not in " ".join(done.actions)


EXAM = """<!DOCTYPE html><meta charset="utf-8"><style>.link{cursor:pointer}</style><main><p>Работа из двух заданий.</p>
<div><div class="link">Версия для печати и копирования</div><div class="link">Наверх</div></div>
<div><p>Задание 1. В тре\u00adуголь\u00adни\u00adке ABC угол C равен 90°, CH — вы\u00adсо\u00adта, <img class="tex" width="60" height="20" alt="AB = 13," src="PIC">
<img class="tex" width="60" height="20" alt="тан\u00adгенс A = 5." src="PIC"> Най\u00adди\u00adте BH.</p><input type="text"></div></main>"""


def test_exam_with_hyphens_and_formula_pictures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Сайт ЕГЭ: невидимые переносы («вы-со-та» — не «вы»), формулы картинками, служебные ссылки, обычный снимок зависает."""
    async def hang(*args: Any, **kwargs: Any) -> bytes:
        raise TimeoutError("Timeout 3000ms exceeded")
    monkeypatch.setattr("playwright.async_api.Locator.screenshot", hang)
    page = tmp_path / "exam.html"
    page.write_text(EXAM.replace("PIC", PICTURE.format("lime")), encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 12,5")))
    assert done.answers == [["12,5"]] and "высота, AB = 13, тангенс A = 5. Найдите BH" in done.prompts[0]
    assert "Правильного ответа нет" not in done.prompts[0]
    colors = Image.open(io.BytesIO(done.shots[0])).convert("RGB").getcolors(1 << 24)
    assert any(green > 200 and red < 60 for _, (red, green, blue) in colors)


def test_task_is_solved_not_guessed(tmp_path: Path) -> None:
    """Задача: Google просят решить, берётся последняя строка «ОТВЕТ:», начало условия не теряется,
    а прижатый к краю график (float) не обрезается."""
    story = "Стрелок стреляет по мишени, пока не попадёт. " * 9
    page = tmp_path / "task.html"
    page.write_text(f"""<!DOCTYPE html><meta charset="utf-8"><main><button onclick="this.remove()">Начать</button><h1>Работа</h1><div><div><p>Начало условия. {story}</p>
<p><img style="float:right" width="300" height="400" src="{PICTURE.format('lime')}"><img class="tex" width="60" height="20" alt="f левая круглая скобка x правая круглая скобка = 3" src="{PICTURE.format('blue')}">
Найдите значение при x = 12 и округлите до 5 знаков.</p></div><div style="clear:both">Ответ: <input type="text"></div></div>
<button onclick="document.title='сдано'">Сохранить</button></main>""", encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 9\nПроверим: сумма равна 14.\nОТВЕТ: 14")))
    prompt = done.prompts[0]
    assert done.error is None and done.answers == [["14"]] and "Реши кратко" in prompt
    assert "Начало условия" in prompt and "f(x) = 3" in prompt and "клик: Сохранить" not in done.actions
    shot = Image.open(io.BytesIO(done.shots[0])).convert("RGB")
    green = [y for y in range(shot.height) if any(shot.getpixel((x, y))[1] > 200 > 60 > shot.getpixel((x, y))[0] for x in range(0, shot.width, 9))]
    assert len(green) >= 250   # картинка 300×200 в рамке 300×400 видна вся


def test_numbered_statements_reach_google_and_model(tmp_path: Path) -> None:
    """Номера утверждений рисует браузер. Без них номера верных не назвать, а без начала вопроса — непонятно, что искать."""
    items = "".join(f"<li>Зверь по имени {name} живёт в лесу, спит в норе, а зимой ищет под снегом еду и греется</li>"
                    for name in ("Барсук", "Хомяк", "Крот", "Ёжик", "Лис", "Волк"))
    page = tmp_path / "statements.html"
    page.write_text(f"""<!DOCTYPE html><meta charset="utf-8"><main><button onclick="this.remove()">Начать</button><div><p>Выберите верные утверждения о зверях.</p>
<ol>{items}</ol><p>Ответ:</p><input type="text"></div><button>Сохранить</button></main>""", encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 124")))
    assert done.error is None and done.answers == [["124"]]
    assert "о зверях. 1) Зверь по имени Барсук" in done.prompts[0] and "6) Зверь по имени Волк" in done.prompts[0]
    assert "номера нужных утверждений" in done.prompts[0]
    text = "Выберите верные утверждения о зверях. " + " ".join(f"{number}) {'Барсук спит в норе ' * 5}" for number in range(1, 7))
    shown = QuestionDescriber(QuestionRules()).describe(1, question("text", text, fields=[{"id": "a"}]), False, False)
    assert "«Выберите верные" in shown and "НОМЕРА" in shown


RESULT = """<!DOCTYPE html><meta charset="utf-8"><main id="quiz"><button onclick="draw()">Начать</button></main><script>
let n = 0;
const ask = (text, names) => '<div class="question"><p>' + text + '</p>' + names.map(name =>
  '<label><input type="radio" name="v" onchange="setTimeout(() => { n++; draw(); }, 100)">' + name + '</label>').join('') + '</div>';
function draw() {
  document.getElementById('quiz').innerHTML = n < 2 ? ask('Сколько ног у зверя номер ' + (n + 1) + '?', ['Две', 'Четыре'])
    : '<h2>Ваш результат: 2 балла из 12</h2>' + ask('Ваш балл:', ['0', '1', '2']);
}</script>"""


def test_result_page_is_not_touched(tmp_path: Path) -> None:
    """Тест сдан: «Ваш балл: 0 1 2» на странице результата — не вопрос."""
    page = tmp_path / "result.html"
    page.write_text(RESULT, encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 1", "ОТВЕТ: 2")))
    assert done.error is None and done.answers == [["Две"], ["Четыре"]] and len(done.prompts) == 2


FRACTIONS = RESULT.replace("'Сколько ног у зверя номер ' + (n + 1) + '?'", "TEXTS[n]").replace("n < 2", "n < 4").replace(
    "let n = 0;", "let n = 0; const TEXTS = ['Сколько ног у зверя?', 'Сколько ног у птицы?', 'Как верно сравнить дроби 5/6 и 4/5?', 'Сколько ног у рыбы?'];")


def test_question_like_result_is_answered(tmp_path: Path) -> None:
    """«Как верно сравнить дроби 5/6 и 4/5?» похоже на «верно 5/6», но это вопрос: тест идёт дальше до настоящего результата."""
    page = tmp_path / "fractions.html"
    page.write_text(FRACTIONS, encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 1", "ОТВЕТ: 2", "ОТВЕТ: 1", "ОТВЕТ: 2")))
    assert done.error is None and done.answers == [["Две"], ["Четыре"], ["Две"], ["Четыре"]] and len(done.prompts) == 4


LATE_SITE = """<!DOCTYPE html><meta charset="utf-8"><main><button onclick="this.remove(); draw()">Начать</button><p id="head"></p><p id="old"></p><div id="quiz"></div></main><script>
let n = 0, left = [];
const old = text => { document.getElementById('old').innerText = text; };
function draw() {
  n++;
  document.getElementById('head').innerText = n > 4 ? '' : 'Вопрос ' + n + ' из 4';
  document.getElementById('quiz').innerHTML = n > 4 ? '<h2>Спасибо!</h2>' : '<div>' + QUESTION + ['Два', 'Три', 'Пять'].map(name =>
    '<label><input type="radio" name="v' + n + '" onchange="old(\\'Отвеченный ранее вопрос. Вы можете изменить ваш ответ.\\')">' + name + '</label>').join('') + '</div><button onclick="next()">Далее</button>';
}
function next() { if (!document.querySelector(':checked')) document.title += ' пропущен ' + n; draw(); setTimeout(() => old(''), 900); }
</script>"""


def test_stale_answered_note_does_not_skip_question(tmp_path: Path) -> None:
    """Надпись «Отвеченный ранее вопрос» исчезает позже, чем сменился вопрос: следующий всё равно не пропускаем."""
    page = tmp_path / "late.html"
    page.write_text(LATE_SITE.replace("QUESTION", "'<p>Сколько хвостов у зверя по имени Номер-' + n + '?</p>'"), encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 1", "ОТВЕТ: 2", "ОТВЕТ: 3", "ОТВЕТ: 1")))
    assert done.answers == [["Два"], ["Три"], ["Пять"], ["Два"]] and not any(isinstance(event, HumanNeeded) for event in done.events)


def test_question_answered_before_is_left_alone(tmp_path: Path) -> None:
    """Надпись не исчезает — на вопрос ответили ещё до программы, его не трогаем и на нём не застреваем."""
    page = tmp_path / "before.html"
    page.write_text(LATE_SITE.replace("QUESTION", "'<p>Сколько хвостов у зверя по имени Номер-' + n + '?</p>'")
                    .replace("setTimeout(() => old(''), 900)", "if (n !== 2) old('')"), encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 1", "ОТВЕТ: 3", "ОТВЕТ: 1")))
    assert done.answers == [["Два"], ["Пять"], ["Два"]] and not any(isinstance(event, HumanNeeded) for event in done.events)


@pytest.mark.parametrize("second", ["ОТВЕТ: 2", "Текст вопроса скрыт серым прямоугольником, чаще всего верно третье.\nОТВЕТ: 3"])
def test_unseen_picture_is_shot_again_and_never_guessed(tmp_path: Path, second: str) -> None:
    """Картинка сначала закрыта серой заглушкой. Google не увидел условие — новый снимок, а догадку не ставим."""
    svg = "data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%22300%22 height=%22120%22><rect x=%2240%22 y=%2230%22 width=%22200%22 height=%2250%22 fill=%22blue%22/></svg>"
    question = f"""'<p>Что изображено на рисунке ' + n + '?</p><div style="position:relative;width:300px;height:120px"><img width="300" height="120" src="{svg}"><i style="position:absolute;inset:0;background:#ccc"></i></div>'"""
    page = tmp_path / "cover.html"
    page.write_text(LATE_SITE.replace("QUESTION", question).replace("  n++;", "  n++; setTimeout(() => document.querySelector('i')?.remove(), 800);"), encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "Не вижу.\nОТВЕТ: НЕ ВИДНО", second), stop_at_human=second != "ОТВЕТ: 2") if second != "ОТВЕТ: 2"
                       else solve(page, FakeGoogle({}, "ОТВЕТ: НЕ ВИДНО", second, "ОТВЕТ: 1", "ОТВЕТ: 1", "ОТВЕТ: 1")))
    first = Image.open(io.BytesIO(done.shots[0])).convert("RGB")
    assert any(blue > 200 and red < 90 for _, (red, green, blue) in first.getcolors(1 << 20))   # заглушку переждали
    assert "НЕ ВИДНО" in done.prompts[0]
    if second == "ОТВЕТ: 2":
        assert done.answers == [["Три"], ["Два"], ["Два"], ["Два"]]
    else:
        assert done.answers == [] and "не видит условие" in [event.text for event in done.events if isinstance(event, HumanNeeded)][0]


@pytest.mark.parametrize("site", [
    {"engine": "mouse", "init": "wrong", "busy": "refuse"},     # всё лежит неверно, на занятое место не пускает
    {"engine": "html5", "init": "right", "busy": "refuse"},     # уже всё верно: трогать нечего
    {"engine": "pointer", "init": "part", "letters": False},
    {"engine": "kit", "init": "empty"},                         # место выбирает по карточке и с задержкой
    {"engine": "hold", "init": "wrong", "busy": "swap"},        # карточку нужно подержать; занятые меняются местами
    {"engine": "pointer", "gap": 900, "slow": 700},             # места не видны вместе с карточками, сайт отвечает не сразу
])
def test_cards_on_different_sites(tmp_path: Path, site: dict[str, Any]) -> None:
    google = FakeGoogle({"ног у кота": ["Четыре"]})
    usual = google._reply

    def reply(prompt: str) -> str:
        if "Карточки:" not in prompt:
            return usual(prompt)
        letters = {text: letter for letter, text in re.findall(r"^([A-Z])\) (.*)$", prompt, re.M)}
        places = {text: number for number, text in re.findall(r"^(\d)\) (.*)$", prompt, re.M)}
        return "ОТВЕТ: " + ", ".join(f"{letters[RIGHT[card]]} → {places[LEFT[place]]}" for place, card in enumerate(KEY))
    google._reply = reply
    page = tmp_path / "cards.html"
    page.write_text(drag_page(**site), encoding="utf-8")
    done = asyncio.run(solve(page, google))
    assert "итог " + ",".join(map(str, KEY)) in done.actions and len(done.prompts) == 2
    assert not any(isinstance(event, HumanNeeded) for event in done.events)


PICTURE = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='200'><rect width='300' height='200' fill='{}'/></svg>"
SITE = """<!DOCTYPE html><meta charset="utf-8"><body style="margin:0">
<div style="position:fixed;top:0;left:0;width:100%;height:150px;background:#f00">Иванов Иван</div>
<div class="who">Студент: Иванов Иван, ИС-21, ivan@mail.test</div><div style="height:60px"></div><main id="quiz"></main><script>
const colors = COLORS; let n = 0;
function draw() {
  document.getElementById('quiz').innerHTML = `<div class="question"><p>Какого цвета фигура на рисунке?</p>
    <div>CAPTION<img width="300" height="200" src="${colors[n]}"></div>
    <label><input type="radio" name="v">Зелёная</label><label><input type="radio" name="v">Синяя</label></div>
    <button onclick="next()">${n < colors.length - 1 ? 'Далее' : 'Сдать тест'}</button>`;
}
function next() { if (n < colors.length - 1) { n++; draw(); } }
draw();</script>"""


def site(folder: Path, *colors: str, caption: str = "") -> Path:
    page = folder / "site.html"
    addresses = [PICTURE.format(color) if color else "нет_такой.png" for color in colors]
    page.write_text(SITE.replace("COLORS", repr(addresses)).replace("CAPTION", caption), encoding="utf-8")
    return page


def test_shot_has_only_picture_and_same_text_is_not_same_question(tmp_path: Path) -> None:
    done = asyncio.run(solve(site(tmp_path, "lime", "blue"), FakeGoogle({}, "ОТВЕТ: 1", "ОТВЕТ: 2")))
    assert done.error is None and done.answers == [["Зелёная"], ["Синяя"]]
    for jpeg, color in zip(done.shots, [(0, 255, 0), (0, 0, 255)], strict=True):
        colors = Image.open(io.BytesIO(jpeg)).convert("RGB").resize((60, 40), Image.Resampling.NEAREST).getcolors()
        seen = {max(((sum(abs(a - b) for a, b in zip(rgb, known)), known) for known in KNOWN), key=lambda pair: -pair[0])[1]
                for count, rgb in colors if count > 20}
        assert seen == {(255, 255, 255), color}   # красной шапки с именем на снимке нет
    assert not re.search("Иванов|ИС-21|mail", "".join(done.prompts))


def test_page_does_not_flicker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Всё помещается на экран: один снимок на вопрос, страница не меняется. Фон позади и уголок таймера не мешают."""
    async def separate(*args: Any) -> bytes:
        raise AssertionError("части сняты по отдельности")
    monkeypatch.setattr("solver.page.question_camera.QuestionCamera._take", separate)
    page = tmp_path / "cards.html"
    page.write_text(CARDS + """<div style="position:fixed;inset:0;z-index:-1;background:#fff"></div>
<div style="position:fixed;left:590px;top:0;width:90px;height:20px;background:#f00">19:45</div>""", encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: 4", "ОТВЕТ: 2", "ОТВЕТ: 3")))
    assert done.answers == [["4"], ["2"], ["3"]] and all(done.shots)
    assert "найди закономерность" in done.prompts[0]   # условие нарисовано: Google просят решить по шагам
    top = Image.open(io.BytesIO(done.shots[0])).convert("RGB")
    assert not any(red > 200 and green < 60 for red, green, _ in (top.getpixel((x, y)) for x in range(top.width) for y in range(60)))


async def shoot_in_frame(folder: Path, page_html: str) -> bytes:
    """Снимок первого вопроса из фрейма на странице page_html."""
    outer = folder / "outer.html"
    outer.write_text('<!DOCTYPE html><meta charset="utf-8">' + page_html, encoding="utf-8")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome")
        page = await browser.new_page(viewport={"width": 1100, "height": 800})
        await page.goto(outer.as_uri())
        frame = page.frames[-1]
        await frame.click("button")
        found = (await frame.evaluate(_ANALYZE_JS, "q"))["questions"][0]
        shot = await QuestionCamera(PrivacyFilter([])).shoot(Question.from_page(found, frame))
        await browser.close()
    return shot.jpeg


@pytest.mark.parametrize("is_separate", [False, True])
def test_test_inside_frame_is_shot_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_separate: bool) -> None:
    """Тест в рамке ниже края экрана: ни в одном способе съёмки варианты не выходят пустыми."""
    if is_separate:
        async def nothing(*args: Any) -> list[bytes]:
            return []
        monkeypatch.setattr("solver.page.question_camera.QuestionCamera._take_together", nothing)
    (tmp_path / "inner.html").write_text(CARDS, encoding="utf-8")
    shot = asyncio.run(shoot_in_frame(tmp_path, '<p style="height:900px">текст</p><iframe src="inner.html" width="900" height="1500"></iframe>'))
    picture = Image.open(io.BytesIO(shot)).convert("RGB")
    rows = [y for y in range(picture.height) if len(set(picture.crop((0, y, picture.width, y + 1)).get_flattened_data())) > 1]
    assert rows and max(rows) > picture.height * 0.8   # низ снимка, где варианты, не белый


KNOWN = [(255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255)]


@pytest.mark.parametrize("color, caption, reason", [
    ("", "", "не загрузилась"),
    ("lime", '<img width="300" height="200" src="data:image/svg+xml,<svg xmlns=\'http://www.w3.org/2000/svg\'/>"><p>Петров Пётр</p>', "личные данные"),
])
def test_bad_shot_is_not_sent(tmp_path: Path, color: str, caption: str, reason: str) -> None:
    done = asyncio.run(solve(site(tmp_path, color, caption=caption), FakeGoogle({}), stop_at_human=True))
    needed = [event.text for event in done.events if isinstance(event, HumanNeeded)]
    assert done.prompts == [] and done.answers == [] and reason in needed[0]


GOOGLE = """<!DOCTYPE html><meta charset="utf-8"><textarea hidden></textarea><div id="cookies" style="position:fixed;inset:0;background:#fff">
<button onclick="document.getElementById('cookies').remove()">Отклонить все</button></div><textarea id="box"></textarea>
<button data-xid="input-plate-send-button" hidden disabled></button>
<button data-xid="input-plate-send-button" id="send" hidden disabled onclick="send()">Отправить</button><script>
let picture = '';
const box = document.getElementById('box'), button = document.getElementById('send');
box.onpaste = e => { const file = e.clipboardData.files[0]; button.hidden = false; button.disabled = true;
  setTimeout(() => { picture = file.type + file.size; button.disabled = false; }, 400); };
box.oninput = () => { if (!document.getElementById('cookies') && !picture) button.hidden = button.disabled = false; };
function send() {
  const answer = 'ОТВЕТ: ' + picture + '|' + box.value.length;
  picture = box.value = '';
  setTimeout(() => document.body.insertAdjacentHTML('beforeend',
    '<div data-container-id="main-col"><p>' + answer + '</p><p data-xid="Gd7Hsc">Подвал</p></div>'), 300);
}
</script>"""


def test_talking_to_google() -> None:
    """В одном чате: длинный текст, потом снимок. Прошлый ответ за новый не принимается, окно о cookie не мешает."""
    async def talk() -> list[str]:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            await page.route("**/*", lambda route: route.fulfill(body=GOOGLE, content_type="text/html"))
            google, answers = AiModePage(page), []
            for text, jpeg in (("ж" * 5000, None), ("вопрос", b"1234567"), ("ещё", None)):
                await (google.say(text, 5, jpeg) if answers else google.open(text, 5))
                while not (state := await google.state()).is_done:
                    await asyncio.sleep(0.05)
                answers.append(state.answer)
            await browser.close()
            return answers
    assert asyncio.run(talk()) == ["ОТВЕТ: |5000", "ОТВЕТ: image/jpeg7|6", "ОТВЕТ: |3"]


# --- кнопки перехода ---
@pytest.mark.parametrize("text, is_pressed", [("Вернуться", False), ("Назад", False), ("Сохранить", False), ("Пауза", False),
                                              ("Проверить пересечение", True)])
def test_never_goes_back(text: str, is_pressed: bool) -> None:
    """Все вопросы отвечены, «Далее» нет: кнопку с необычным текстом нажимает, но не «Вернуться»."""
    async def run() -> tuple[bool, str]:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            await page.set_content(f"<button onclick=\"document.title = 'нажата'\">{text}</button>")
            solver = GoogleSolver(Settings(), lambda event: None)
            solver._tab.browser, solver._tab.page = browser, page
            solver._tab.test_frame = page.main_frame
            result = await solver._navigator.press_continue(PageSnapshot()), await page.title()
            await browser.close()
            return result
    assert asyncio.run(run()) == (is_pressed, "нажата" if is_pressed else "")


# --- списки, таблицы, пары, порядок, перетаскивание ---
def pairs(left: list[str], right: list[str], key: list[int]) -> list[str]:
    return [f"{text} → {right[index]}" for text, index in zip(left, key)]


BASKETS = {
    "классам": pairs(["Пингвин", "Дельфин", "Акула", "Летучая мышь", "Щука", "Страус"], ["Млекопитающие", "Птицы", "Рыбы"], [1, 0, 2, 0, 2, 1]),
    "водоёмы": pairs(["Байкал", "Енисей", "Амур", "Балхаш"], ["Реки", "Озёра"], [1, 0, 0, 1])}


# --- большие страницы целиком ---
# Ответы Google по порядку вопросов. Верно ли всё понято и поставлено, решает сама страница: полный балл или нет.
WHOLE = {
    # поля в тексте, списки с одинаковыми и разными строками, карточки, слова в пропуски, порядок, таблица, ползунок
    "22a_angliyskiy_slozhnyy": [
        "3", "4", "1", "2, 4, 5, 7", "2, 5, 6", "Had", "will have been | had not told | to have left | would not be",
        "of | with | from | at", "1 → 3, 2 → 1, 3 → 4, 4 → 2, 5 → 3, 6 → 4", "1 → 4, 2 → 6, 3 → 5, 4 → 1, 5 → 2",
        "A → 3, B → 4, C → 5, D → 0, E → 1, F → 2", "4, 8, 6, 3, 7, 2, 5, 1",
        "A → 0, B → 0, C → 3, D → 2, E → 4, F → 1, G → 0, H → 0", "1 → 1, 2 → 2, 3 → 3, 4 → 1, 5 → 3, 6 → 2", "5",
        "A → 3, B → 4, C → 2, D → 1"],
    # по пять вопросов на экране, порядок кнопками «Вверх» и «Вниз», формула, списки
    "23a_znaniya": ["Осло", "1, 3, 5", "3", "(2x + 3x^2)e^(3x)", "0,15", "3, 5, 2, 1, 4", "6", "4", "1, 3, 5",
                    "1 → 1, 2 → 4, 3 → 2, 4 → 3", "4", "8", "LOGIC", "1", "1, 3, 5", "4", "4", "Андрагогика", "1"],
    # картинка над полем, варианты-картинки, всё на картинке, вопрос совсем без текста
    "24a_kartinki": ["-3", "3", "4", "4, 2, 3, 1", "6000", "2", "-57", "1", "2", "3"],
}


def whole_page(name: str) -> SimpleNamespace:
    done = asyncio.run(solve(name, FakeGoogle({}, *(f"ОТВЕТ: {reply}" for reply in WHOLE[name])), seconds=100))
    assert done.error is None and not any(isinstance(event, HumanNeeded | HelpNeeded) for event in done.events)
    assert len(done.prompts) == len(WHOLE[name])   # один вопрос — один запрос
    assert done.is_right, "страница не приняла ответ"
    return done


def test_whole_english_page() -> None:
    """Задание, начало длинного текста и места пропусков доходят до Google, а подписи сайта — нет."""
    asked = [prompt.split("\nОтветь одной строкой")[0] for prompt in whole_page("22a_angliyskiy_slozhnyy").prompts]
    assert "Поставьте глаголы" in asked[6] and "1) 1) By next June they ___ (be) married" in asked[6]
    assert "один предлог. The finance director was accused [Пропуск 1] hiding" in asked[7] and "not acted alone" in asked[7]
    assert "Выберите артикль" in asked[8] and "[Пропуск 6] happiness does not depend on the weather" in asked[8]
    assert "Перетащите к каждой реплике" in asked[10] and asked[10].count("It wasn’t me") == 1
    assert "we stopped [Пропуск 1] some petrol" in asked[12]
    assert "Сколько ошибок в тексте? Одна ошибка" in asked[14] and "there tomorrow." in asked[14]
    assert not [text for text in asked if re.search("Тип ответа|ПРОПУЩЕНО|из 16|Внимание!|Предыдущий", text)]


def test_whole_knowledge_page() -> None:
    whole_page("23a_znaniya")


def test_whole_picture_page() -> None:
    """К каждому вопросу приложен снимок. Отмеченный вариант выглядит иначе, но второй раз о нём не спрашиваем.
    У трёх вопросов текста на странице нет совсем, среди них сортировка."""
    done = whole_page("24a_kartinki")
    assert all(done.shots)
    assert ["он на приложенной картинке" in prompt for prompt in done.prompts] == [n in (4, 7, 10) for n in range(1, 11)]
    assert "от 1 до 4" in done.prompts[1] and "от 1 до 4" in done.prompts[2]


def test_whole_page_with_ads() -> None:
    """Реклама и ложные кнопки. Пары кликами, самодельный список, порядок и слова перетаскиванием, таблица, справка.
    Вопрос 11 (нажать место на рисунке) программа не распознаёт: предупреждает о нём, и это единственный недостающий балл."""
    replies = ["1/4", "A → 4, B → 1, C → 2, D → 3", "1", "1, 3, 5", "60", "5, 1, 3, 4, 2", "1 → 3, 2 → 1, 3 → 2, 4 → 3",
               "A → 3, B → 0, C → 2, D → 1, E → 0", "0,67", "2", "1/2"]
    done = asyncio.run(solve("16b_smeshannyy_tyazhelyy", FakeGoogle({}, *(f"ОТВЕТ: {reply}" for reply in replies)), seconds=100))
    assert done.error is None and not any(isinstance(event, HumanNeeded) for event in done.events)
    assert [event.text for event in done.events if isinstance(event, HelpNeeded)] == [
        "Вопрос 11 не распознан. Ответьте на него сами перед сдачей теста."]
    assert len(done.prompts) == 11 and "остаться 0,7" in done.prompts[8]   # справку раскрывать не нужно: текст уже в запросе
    assert "Результат: 11 из 12 " in done.report and re.search(r"тройную точку воды\.\s+нет ответа", done.report)
    assert "Клики по рекламе: 0" in done.report


# --- остальные виды вопросов ---
def test_scale() -> None:
    done = asyncio.run(solve("13b_shkala", FakeGoogle({"49": ["7"], "планет": ["8"], "месяцев": ["3"]})))
    assert done.error is None and not any(isinstance(event, HumanNeeded | HelpNeeded) for event in done.events)
    assert done.answers == [["7"], ["8"], ["3"]] and len(done.prompts) == 3
    assert done.is_right, "страница не приняла ответ"


def test_lists_on_one_page() -> None:
    """Шесть разных вопросов со списками читаются как один: у каждой строки свои варианты."""
    done = asyncio.run(solve("03a_select", FakeGoogle({}, "ОТВЕТ: 1 → 1, 2 → 2, 3 → 4, 4 → 3, 5 → 2, 6 → 4")))
    assert done.error is None and done.is_right and len(done.prompts) == 1


def test_list_with_search() -> None:
    """Видна только часть пунктов: просим ответ словами, на странице его находит поиск."""
    done = asyncio.run(solve("03c_spisok_s_poiskom", FakeGoogle({}, "ОТВЕТ: Танзания", "ОТВЕТ: Сурьма")))
    assert done.error is None and done.is_right and "Варианты:" not in done.prompts[0]


AD_LIST = """<!DOCTYPE html><meta charset="utf-8"><style>.face,.item,.ad{cursor:pointer}.menu{border:1px solid}
.veil{position:fixed;inset:0;background:#0008}.veil[hidden]{display:none}.box{position:relative;width:300px}</style>
<main><button onclick="this.remove(); document.getElementById('quiz').hidden = false">Начать</button><div id="quiz" hidden><div class="question">
<p>1. Какая планета самая большая?</p><div class="box"><div class="face" tabindex="0">Нажмите, чтобы выбрать</div></div></div></div></main>
<div class="veil" hidden><button class="x" onclick="this.parentElement.remove()">×</button><div class="ad"><p>Реклама</p><h2>Подарок студенту!</h2><span>ПРОДОЛЖИТЬ</span></div></div><script>
const face = document.querySelector('.face'), veil = document.querySelector('.veil');
let menu = null;
face.onclick = () => {
  if (menu) { menu.remove(); menu = null; return; }
  setTimeout(() => { veil.hidden = false; }, 150);
  menu = document.createElement('div'); menu.className = 'menu';
  for (const name of ['Марс', 'Юпитер', 'Венера']) {
    const item = document.createElement('div'); item.className = 'item'; item.innerText = name;
    item.onclick = () => { face.innerText = name; menu.remove(); menu = null; };
    menu.append(item);
  }
  PARENT.append(menu);
};
</script>"""


@pytest.mark.parametrize("parent", ["face.parentElement", "document.body"])
def test_ad_is_not_list_item(tmp_path: Path, parent: str) -> None:
    """Реклама всплыла, пока список открывался: её слова — не пункты списка. Список бывает и рядом с полем, и в конце страницы."""
    page = tmp_path / "ad.html"
    page.write_text(AD_LIST.replace("PARENT", parent), encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({"планета": ["Юпитер"]})))
    assert re.findall(r"^\d\) (.*)$", done.prompts[0], re.M) == ["Марс", "Юпитер", "Венера"]
    assert done.answers == [["Юпитер"]] and not any(isinstance(event, HumanNeeded) for event in done.events)


def test_link_to_other_site_is_not_answer(tmp_path: Path) -> None:
    """Небольшая реклама стоит в коде рядом со списком, но её слова ведут на чужой сайт. Пункты-ссылки самого сайта остаются."""
    ad = """<div class="ad" hidden><a href="https://shop.example/gift">Подарок студенту!</a><a href="https://shop.example"><span>Купить</span></a></div>"""
    page = tmp_path / "links.html"
    html = AD_LIST.replace("PARENT", "document.body").replace("veil.hidden = false", "document.querySelector('.ad[hidden]').hidden = false")
    html = html.replace('<div class="veil" hidden>', ad + '<div class="veil" hidden>').replace("item = document.createElement('div')", "item = document.createElement('a')")
    page.write_text(html.replace("item.className = 'item';", "item.className = 'item'; item.href = '#';"), encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({"планета": ["Юпитер"]})))
    assert re.findall(r"^\d\) (.*)$", done.prompts[0], re.M) == ["Марс", "Юпитер", "Венера"]
    assert done.answers == [["Юпитер"]]


def test_button_in_link_to_other_site_is_not_option(tmp_path: Path) -> None:
    page = tmp_path / "button.html"
    page.write_text("""<!DOCTYPE html><meta charset="utf-8"><main><button onclick="this.remove(); document.getElementById('quiz').hidden = false">Начать</button>
<div id="quiz" class="question" hidden><p>1. Какая планета самая большая?</p><div><button onclick="pick(this)">Марс</button><button onclick="pick(this)">Юпитер</button>
<button onclick="pick(this)">Венера</button><a href="https://shop.example/"><button>Купить телескоп</button></a></div></div></main>
<script>function pick(b) { b.className = 'selected'; }</script>""", encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({"планета": ["Юпитер"]})))
    assert re.findall(r"^\d\) (.*)$", done.prompts[0], re.M) == ["Марс", "Юпитер", "Венера"] and done.answers == [["Юпитер"]]


@pytest.mark.parametrize("known, page_text, missed", [
    (["Задание 10. Решите задачу", "Задание 12. Найдите вычет"], "Задание 11. Нажмите на рисунке точку\nЗадание 12. Найдите вычет", "11"),
    (["1. Сколько ног у кота?"], "1. Сколько ног у кота?\n2. Нажмите на рисунке хвост", "2"),
    (["Вопрос №4: Кто написал роман?"], "Вопрос №5: Покажите на карте город", "5"),
    # разделы пронумерованы одними словами, вопросы другими: раздел не вопрос
    (["1. Сколько ног у кота?"], "Задание 2. Прочитайте текст и ответьте\n1. Сколько ног у кота?", ""),
    (["Задание 1. Решите задачу"], "Задание 1. Решите задачу\n2. Второй пункт условия задачи", ""),
    (["Какая планета больше?"], "Задание 2. Покажите на рисунке Марс", ""),
])
def test_missed_question_number(known: list[str], page_text: str, missed: str) -> None:
    questions = [question("text", text, fields=[{"id": "a"}]) for text in known]
    assert MissedQuestion._next_number(page_text, questions, []) == missed


def test_baskets() -> None:
    """Разложенные карточки остаются на странице: это не новый вопрос."""
    done = asyncio.run(solve("06a_korziny_html5", FakeGoogle(BASKETS)))
    assert done.error is None and done.is_right and len(done.prompts) == 2
    assert not any(isinstance(event, HumanNeeded | HelpNeeded) for event in done.events)


def test_word_in_text() -> None:
    google = FakeGoogle({})
    google._reply = lambda prompt: "ОТВЕТ: " + next(re.search(rf"^(\d+)\) {word}$", prompt, re.M)[1]
                                                    for word in ("прешёл", "поднимался", "месяце,") if f") {word}\n" in prompt)
    done = asyncio.run(solve("13e_slovo_v_tekste", google))
    assert done.error is None and done.is_right and len(done.prompts) == 3


@pytest.mark.parametrize("second, answered", [("ОТВЕТ: 2", True), ("ОТВЕТ: НЕ ВИДНО", False)])
def test_decoration_does_not_stop_the_answer(tmp_path: Path, second: str, answered: bool) -> None:
    """Картинка только украшает вопрос. Google её «не разглядел» — спрашиваем словами; не вышло и так — зовём человека."""
    svg = "data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%22300%22 height=%22120%22><rect width=%22200%22 height=%2250%22 fill=%22blue%22/></svg>"
    page = tmp_path / "decor.html"
    page.write_text(LATE_SITE.replace("QUESTION", f"""'<p>Сколько хвостов у зверя по имени Номер-' + n + '?</p><img width="300" height="120" src="{svg}">'"""),
                    encoding="utf-8")
    done = asyncio.run(solve(page, FakeGoogle({}, "ОТВЕТ: НЕ ВИДНО", second, "ОТВЕТ: 1", "ОТВЕТ: 1", "ОТВЕТ: 1"), stop_at_human=not answered))
    assert done.shots[0] and done.shots[1] is None
    assert "иллюстрацией" in done.prompts[0] and "приложена" not in done.prompts[1]
    assert done.answers == ([["Три"], ["Два"], ["Два"], ["Два"]] if answered else [])


@pytest.mark.parametrize("text, is_opinion", [("Как птицы предпочитали зимовать?", False), ("Что вы предпочитаете на завтрак?", True)])
def test_habits_of_others_are_not_opinion(text: str, is_opinion: bool) -> None:
    assert QuestionRules().is_opinion(Question.from_page({"type": "single", "text": text})) is is_opinion


def test_google_knows_the_name_of_the_test() -> None:
    question = choice("Кто начал наступление?", "Персы", "Греки")
    form = form_for(question)
    assert "Название теста: «Марафон»." in prompt_maker(title="Марафон").build(question, form)
    assert "Название теста" not in prompt_maker().build(question, form)
