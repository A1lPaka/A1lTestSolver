"""Модель без Ollama: размышления, повторы неудачного шага, исправление ответа и действия."""
import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import ollama
import pytest
from browser_use import ActionResult, ChatOllama
from browser_use.agent.views import AgentOutput
from browser_use.llm.messages import UserMessage

from solver.events import ThinkingDone, ThinkingStarted
from solver.model import AgentActions, QuizModel
from solver.model.elements import ElementDragger
from solver.model.model_check import check_model
from solver.model.reply import ReplyMemory, allows_only_done
from solver.model.reply_fixer import ReplyFixer
from solver.model.thinking import ThinkingPolicy
from solver.model.thinking_log import is_looping
from solver.questions import Question
from solver.run.settings import Settings
from solver.session import TestSession, TestSubject
from solver.sources import Agreement, ReferenceLibrary, Verdict


def choice(text: str, *options: str, type_: str = "single") -> Question:
    question = Question.from_page({"type": type_, "text": text,
                                   "options": [{"id": f"o{i}", "text": option} for i, option in enumerate(options)]})
    question.key = question.make_key()
    return question


TEMPLE = choice("Чей храм стоит на холме?", "Аполлона", "Аполона", "Зевса")
SUM = choice("Сколько будет 12 + 30?", "42", "43")


def make_session(*shown: Question, settings: Settings = Settings(), **subject: Any) -> TestSession:
    """Сессия, подключённая к вкладке, на которой уже показаны вопросы."""
    session = TestSession(settings, TestSubject(**subject), ReferenceLibrary(settings), lambda event: None)
    session.tab.page = SimpleNamespace(is_closed=lambda: False)
    session.shown = list(shown)

    async def observe() -> str:
        return "блок с вопросами"

    session.observe = observe
    return session


class TestThinking:
    @staticmethod
    def mode(session: TestSession, message: str = "шаг", settings: Settings = Settings()) -> bool | str:
        return ThinkingPolicy(settings, session).decide([UserMessage(content=message)]).mode

    def test_thinks_after_failed_action(self) -> None:
        session = make_session(SUM)
        assert not self.mode(session)
        session.book.last_action_failed = True
        assert self.mode(session)

    def test_searches_first_and_thinks_after(self) -> None:
        question = choice("Какие металлы проводят ток?", "медь", "сера", type_="multi")
        assert not self.mode(make_session(question))
        assert self.mode(make_session(question), "Результаты поиска (Яндекс): медь")

    def test_thinks_if_sources_dispute(self) -> None:
        session, found = make_session(TEMPLE), "Результаты поиска по «храм»"
        session.hints.remember_verdict(TEMPLE, Verdict(Agreement.AGREE))
        assert not self.mode(session, found)
        session.hints.remember_verdict(TEMPLE, Verdict(Agreement.DISPUTE))
        assert self.mode(session, found)

    def test_answers_language_gap_at_once(self) -> None:
        question = choice("Вставьте артикль. … football match was great yesterday.", "a", "the")
        session = make_session(question)
        assert not self.mode(session) and session.planner.required_query(question) is None

    def test_picture_turns_thinking_off(self) -> None:
        session = make_session(SUM)
        session.book.last_action_failed = True
        session.images = ["снимок"]
        assert not self.mode(session)

    def test_gpt_oss_has_only_levels(self) -> None:
        settings = Settings(model="gpt-oss:20b")
        assert self.mode(make_session(SUM, settings=settings), settings=settings) == "medium"


class TestMemory:
    def test_answers(self) -> None:
        memory = ReplyMemory("В1: ФАКТ: так. ОТВЕТ: 'д'Артаньян'. В2: ОТВЕТ: «Рим».")
        assert memory.answers_by_question == {1: "д'Артаньян", 2: "Рим"} and memory.answer == "Рим"

    def test_answers_of_several_questions(self) -> None:
        memory = ReplyMemory("В1: ОТВЕТ: '10'. В2 (история): ОТВЕТ: '1914'. В2 (биология): ОТВЕТ: 'Хлорелла'.")
        assert memory.answers_by_question == {1: "10"} and memory.has_several_questions
        assert not ReplyMemory("В1: ОТВЕТ: '10'. Проверил: ОТВЕТ: '12'").has_several_questions

    def test_hesitation(self) -> None:
        memory = ReplyMemory("Question 8: 'Отыщите лишнее слово'. The options are 'дом', 'кот'. I'll guess")
        assert memory.is_hesitant and memory.search_query == "Отыщите лишнее слово дом кот"

    def test_looping(self) -> None:
        assert is_looping("Проверю ещё раз вариант А, потому что он похож на верный, или вариант Б. " * 20)
        assert not is_looping(" ".join(str(i) for i in range(1000)))


class FakeClient:
    """Вместо Ollama: отвечает по списку, исключение из списка — ошибка. Запоминает, о чём просили."""

    def __init__(self, *replies: Any) -> None:
        self._replies = list(replies)
        self.calls: list[dict] = []

    async def chat(self, **request: Any) -> Any:
        self.calls.append(request)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return self._in_parts(reply) if request.get("stream") else self._part(reply)

    async def _in_parts(self, reply: str) -> Any:
        for start in range(0, len(reply), 20):
            yield self._part(reply[start:start + 20])

    @staticmethod
    def _part(text: str) -> Any:
        return SimpleNamespace(message=SimpleNamespace(content=text, thinking=None))


def reply(memory: str, *actions: dict) -> str:
    return json.dumps({"memory": memory, "action": list(actions)}, ensure_ascii=False)


def answer(value: str) -> dict:
    return {"answer": {"question": 1, "values": [value]}}


class TestQuizModel:
    @staticmethod
    def step(monkeypatch: pytest.MonkeyPatch, session: TestSession, *replies: Any) -> tuple[list[dict], FakeClient]:
        """Один шаг. Возвращает действия и клиента, которому задавали вопросы."""
        client = FakeClient(*replies)
        monkeypatch.setattr(ChatOllama, "get_client", lambda self: SimpleNamespace(chat=client.chat))
        settings = Settings()
        actions = AgentActions(settings, session).tools.registry.create_action_model()
        model = QuizModel(settings, session)
        result = asyncio.run(model.ainvoke([UserMessage(content="шаг")], AgentOutput.type_with_custom_actions_flash_mode(actions)))
        return [action.model_dump(exclude_none=True) for action in result.completion.action], client

    def test_adds_questions_to_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        actions, client = self.step(monkeypatch, make_session(SUM), reply("", answer("42")))
        assert actions == [answer("42")] and client.calls[0]["messages"][-1]["content"] == "блок с вопросами"

    def test_knowledge_question_is_searched_first(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = make_session(TEMPLE)
        actions, _ = self.step(monkeypatch, session, reply("", answer("Зевса")))
        assert list(actions[0]) == ["web_search"] and TEMPLE.key in session.hints.checked
        assert self.step(monkeypatch, session, reply("", answer("Зевса")))[0] == [answer("Зевса")]

    def test_memory_wins_over_typo(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = make_session(TEMPLE)
        session.search.was_used = True
        assert self.step(monkeypatch, session, reply("ОТВЕТ: 'Аполлона'", answer("Аполло")))[0] == [answer("Аполлона")]

    def test_click_on_option_becomes_answer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Иначе ответ на сайте есть, а в отчёте его нет."""
        def click(text: str) -> dict:
            return {"click": {"index": 7, "text": text}}

        def step(session: TestSession, memory: str, *texts: str) -> list[dict]:
            return self.step(monkeypatch, session, reply(memory, *map(click, texts)))[0]

        assert step(make_session(SUM), "", "42") == [answer("42")]
        assert step(make_session(SUM), "", "42", "Далее") == [answer("42")]
        assert step(make_session(SUM), "ОТВЕТ: '43'", "42") == [answer("43")]   # нажать хотел не то, что решил
        assert step(make_session(SUM), "", "Начать") == [click("Начать")]
        several = choice("Какие числа чётные?", "2", "3", "4", type_="multi")
        assert step(make_session(several), "", "2") == [click("2")]             # вдруг верных несколько
        stuck = make_session(SUM)
        stuck.book.stuck.add(SUM.key)
        assert step(stuck, "", "42") == [click("42")]                           # answer уже не сработал

    def test_repeated_old_answer_does_not_hide_new_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Первым модель повторяет ответ на прошлый вопрос: без него browser-use дойдёт до верного."""
        def step(shown: list[Question], *answers: dict) -> list[dict]:
            session = make_session(*shown)
            session.hints.checked.update(question.key for question in shown)   # поиск уже был
            return self.step(monkeypatch, session, reply("", *answers))[0]

        second = choice("2 вопрос Чей храм стоит на холме?", "Афины", "Зевса")
        old, new = answer("Полярная звезда"), {"answer": {"question": 2, "values": ["Зевса"]}}
        assert step([second], old, new) == [new]
        assert step([second], old) == [old]                       # заменить нечем: пусть модель увидит ошибку
        both = [answer("42"), {"answer": {"question": 2, "values": ["Зевса"]}}]
        assert step([SUM, second], *both) == both                 # два вопроса — два ответа

    def test_empty_action_is_filled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = make_session()
        assert self.step(monkeypatch, session, reply("готово"))[0] == [{"wait": {"seconds": 2}}]
        session.all_done = True
        assert self.step(monkeypatch, session, reply("готово"))[0] == [{"finish_test": {}}]

    def test_last_step_is_stopped(self) -> None:
        tools = AgentActions(Settings(), make_session()).tools
        last = AgentOutput.type_with_custom_actions_flash_mode(tools.registry.create_action_model(include_actions=["done"]))
        usual = AgentOutput.type_with_custom_actions_flash_mode(tools.registry.create_action_model())
        assert allows_only_done(last) and not allows_only_done(usual)
        for memory in ("не вышло", "I'll guess"):
            fixed = ReplyFixer(Settings(), make_session(TEMPLE)).fix(last(memory=memory, action=[]), last)
            assert fixed.action[0].done.success is False

    def test_cut_json_is_asked_again(self, monkeypatch: pytest.MonkeyPatch) -> None:
        good = reply("", answer("42"))
        actions, client = self.step(monkeypatch, make_session(SUM), good[:-10], good)
        assert actions == [answer("42")] and "оборвался" in client.calls[1]["messages"][-1]["content"]
        assert client.calls[1]["options"]["num_predict"] > client.calls[0]["options"]["num_predict"]

    def test_repeats_without_thinking(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = make_session(SUM)
        session.book.last_action_failed = True
        _, client = self.step(monkeypatch, session, RuntimeError("model does not support thinking"), reply("", answer("42")))
        assert [call["think"] for call in client.calls] == [True, False]

    def test_thinking_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Аватар узнаёт, что модель думает. Повтор шага — то же раздумье, а после сбоя конец всё равно придёт."""
        session, events = make_session(SUM), []
        session._tell = events.append
        session.book.last_action_failed = True
        self.step(monkeypatch, session, RuntimeError("сбой"), reply("", answer("42")))
        assert events == [ThinkingStarted(), ThinkingDone()]
        with pytest.raises(Exception, match="сбой"):
            self.step(monkeypatch, session, RuntimeError("сбой"), RuntimeError("сбой"))
        assert events == [ThinkingStarted(), ThinkingDone()] * 2

    def test_repeats_without_picture(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = make_session(SUM)
        session.images = ["QUJD"]
        _, client = self.step(monkeypatch, session, RuntimeError("no image input"), reply("", answer("42")))
        assert not session.images and "images" not in client.calls[1]["messages"][-1]

    @pytest.mark.parametrize("has_picture", [False, True])
    def test_silent_ollama_is_asked_again(self, monkeypatch: pytest.MonkeyPatch, has_picture: bool) -> None:
        """Ollama не уложилась во время: у такой ошибки пустой текст, но шаг всё равно повторяется."""
        session = make_session(SUM)
        session.images, session.book.last_action_failed = ["QUJD"] * has_picture, not has_picture
        actions, client = self.step(monkeypatch, session, httpx.ReadTimeout(""), reply("", answer("42")))
        assert actions == [answer("42")] and len(client.calls) == 2

    def test_old_picture_is_forgotten_if_page_is_not_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = make_session(SUM)
        session.images, session.book.last_action_failed = ["QUJD"], True

        async def observe() -> str:
            raise RuntimeError("страница перезагружается")

        session.observe = observe
        actions, client = self.step(monkeypatch, session, RuntimeError("сбой"), reply("", answer("42")))
        assert actions == [answer("42")] and not session.images
        assert [call["think"] for call in client.calls] == [True, False]   # старый снимок размышлениям не мешает


class FakeBrowser:
    """Список элементов страницы: индекс → текст."""
    cdp_url = "ws://chrome"

    def __init__(self, **texts: str) -> None:
        self._nodes = {int(index[1:]): SimpleNamespace(get_all_children_text=lambda text=text: text,
                                                       get_meaningful_text_for_llm=lambda text=text: text)
                       for index, text in texts.items()}

    async def get_element_by_index(self, index: int) -> Any:
        return self._nodes.get(index)

    async def get_selector_map(self) -> dict:
        return self._nodes


class TestActions:
    @staticmethod
    def run(session: TestSession, name: str, browser: FakeBrowser | None = None, **params: Any) -> tuple[ActionResult, list]:
        """Вызывает действие так, как это делает browser-use. Второе значение — настоящие клики."""
        actions, clicked = AgentActions(Settings(), session), []

        async def click(params: Any, browser_session: Any) -> ActionResult:
            clicked.append(params.text)
            return ActionResult()

        actions._click_by_index = click
        action = actions.tools.registry.registry.actions[name]
        return asyncio.run(action.function(params=action.param_model(**params), browser_session=browser or FakeBrowser())), clicked

    def test_click_needs_same_text(self) -> None:
        session, browser = make_session(), FakeBrowser(_1="6,05", _2="6,15")
        result, clicked = self.run(session, "click", browser, index=1, text="6,15")
        assert "[2]" in result.error and not clicked and session.book.last_action_failed
        assert self.run(session, "click", browser, index=2, text="6,15")[1] == ["6,15"]
        assert not session.book.last_action_failed

    def test_click_forgives_a_letter_only_when_it_is_clear(self) -> None:
        browser = FakeBrowser(_1="На вторую страницу", _2="На первую страницу")
        assert self.run(make_session(), "click", browser, index=1, text="На вторую страница")[1]
        assert not self.run(make_session(), "click", browser, index=2, text="На вторую страница")[1]
        browser = FakeBrowser(_1="Храм Аполлона", _2="Храм Аполона")
        assert not self.run(make_session(), "click", browser, index=1, text="Храм Апполона")[1]

    @pytest.mark.parametrize("count, is_clicked", [(1, True), (2, False)])
    def test_click_knows_label_of_checkbox(self, count: int, is_clicked: bool) -> None:
        """Галочка сама называется «on», а подпись стоит рядом. Если галочек в строке две, подпись может быть чужой."""
        def node(text: str, **parts: Any) -> SimpleNamespace:
            return SimpleNamespace(get_all_children_text=lambda: text, get_meaningful_text_for_llm=lambda: text or "on", **parts)
        box = node("", tag_name="input", attributes={"type": "checkbox"}, children=[])
        box.parent_node = node("Пиррол", tag_name="label", children=[box] * count, parent_node=None)
        browser = FakeBrowser()
        browser._nodes = {1: box}
        assert bool(self.run(make_session(), "click", browser, index=1, text="Пиррол")[1]) is is_clicked

    @pytest.mark.parametrize("type_", ["match_drag", "order"])
    def test_script_drags_known_question(self, monkeypatch: pytest.MonkeyPatch, type_: str) -> None:
        dragged = []

        async def drag(self: ElementDragger, source: Any, target: Any) -> bool:
            dragged.append(source)
            return True

        monkeypatch.setattr(ElementDragger, "drag", drag)
        question, browser = choice("Расставьте карточки", "Лев", "Щука", type_=type_), FakeBrowser(_1="Лев", _2="Звери")
        session = make_session(question)
        right = {"from_index": 1, "from_text": "Лев", "to_index": 2, "to_text": "Звери"}
        result, _ = self.run(session, "drag_and_drop", browser, **right)
        assert "answer(question=1" in result.error and not dragged and session.book.last_action_failed
        session.book.stuck.add(question.key)   # answer не помог — можно самой
        assert not self.run(session, "drag_and_drop", browser, **right)[0].error
        assert dragged and not session.book.last_action_failed
        assert self.run(session, "drag_and_drop", browser, **(right | {"to_text": "Далее"}))[0].error
        assert session.book.last_action_failed

    def test_unknown_drag_task_is_left_to_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def drag(self: ElementDragger, source: Any, target: Any) -> bool:
            return True

        monkeypatch.setattr(ElementDragger, "drag", drag)
        result, _ = self.run(make_session(), "drag_and_drop", FakeBrowser(_1="Лев", _2="Звери"),
                             from_index=1, from_text="Лев", to_index=2, to_text="Звери")
        assert not result.error

    @pytest.mark.parametrize("text", ["Сдать тест", "Завершить", "Отправить", "Узнать результат", "Submit"])
    def test_final_button_is_never_pressed(self, text: str) -> None:
        session = make_session()
        session.book.add_answer(SUM, ["42"], was_searched=False)
        result, clicked = self.run(session, "click", FakeBrowser(_1=text), index=1, text=text)
        assert "нажимает человек" in result.error and not clicked

    def test_done_button_after_last_answer(self) -> None:
        session, browser = make_session(SUM), FakeBrowser(_1="Готово")
        assert "без ответа" in self.run(session, "click", browser, index=1, text="Готово")[0].error
        session.book.add_answer(SUM, ["42"], was_searched=False)
        assert "нажимает человек" in self.run(session, "click", browser, index=1, text="Готово")[0].error
        session.shown = []   # вопрос есть, но скрипт его не распознал: «Готово» может подтверждать ответ
        assert self.run(session, "click", browser, index=1, text="Готово")[1] == ["Готово"]

    def test_does_not_leave_unanswered_question(self) -> None:
        result, clicked = self.run(make_session(SUM), "click", FakeBrowser(_1="Далее"), index=1, text="Далее")
        assert "без ответа" in result.error and not clicked

    def test_one_search_per_question(self) -> None:
        session = make_session(TEMPLE)

        async def research(*_: Any) -> str:
            return "Храм Аполлона стоит на холме"

        session.research = research
        assert "Храм Аполлона" in self.run(session, "web_search", query="чей храм")[0].extracted_content
        assert "уже искал" in self.run(session, "web_search", query="чей храм")[0].error

    def test_finish_can_be_refused(self) -> None:
        session = make_session()

        async def refusal() -> str:
            return "остались вопросы"

        session.finish_refusal = refusal
        result, _ = self.run(session, "finish_test")
        assert "остались вопросы" in result.error and not result.is_done


@pytest.mark.parametrize("problem, text", [
    (ConnectionError("refused"), "Ollama не отвечает"),
    (httpx.ReadTimeout("slow"), "Ollama не отвечает"),
    (ollama.ResponseError("not found", 404), "ollama pull qwen3.5:9b"),
])
def test_model_problem_is_explained(monkeypatch: pytest.MonkeyPatch, problem: Exception, text: str) -> None:
    def show(self: ollama.Client, model: str) -> None:
        raise problem

    monkeypatch.setattr(ollama.Client, "show", show)
    with pytest.raises(RuntimeError, match=text):
        check_model("qwen3.5:9b")
