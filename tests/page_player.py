"""Прохождение тестовой страницы в скрытом браузере: нужно, чтобы сравнить старого агента с новым.

Старый агент проходит страницу и сам составляет сценарий ответов, новый повторяет этот сценарий.
Если записи прохождений совпали, поведение не изменилось. Правильность ответов здесь не важна.
"""
import hashlib
import re
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Protocol

from playwright.async_api import Browser, Page

from solver.run.settings import Settings
from solver.sources import ReferenceLibrary

# Выполняется до скриптов страницы: одинаковые «случайные» числа и запись каждого клика и изменения поля.
# Записываем сразу: страница может тут же перейти к следующему вопросу, и выбранного ответа уже не увидеть.
_PREPARE_PAGE_JS = """
(() => {
  let seed = 1;
  Math.random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  document.addEventListener('click', event => {
    const target = event.composedPath()[0];
    const owner = target.closest && target.closest('button,a,label,li,[role]') || target;
    window.recordAction('клик: ' + (owner.innerText || owner.value || owner.tagName || '').trim().slice(0, 120));
  }, true);
  document.addEventListener('change', event => {
    const field = event.composedPath()[0];
    window.recordAction(['поле', field.type, field.value, !!field.checked].join(' | '));
  }, true);
})()
"""

# Нажимает кнопку начала теста. Она бывает не «Начать», поэтому, если такой нет, жмём первую подходящую.
# «НАЧАТЬ ТЕСТ» в рекламе и кнопки баннера cookie — ложные: с ними тест не начнётся, и проверка пройдёт впустую.
_START_TEST_JS = """
() => {
  const buttons = [];
  const walk = root => {
    for (const e of root.querySelectorAll('*')) {
      const clickable = e.matches('button,[role=button]')
        || (e.matches('div,span,a') && !e.children.length && getComputedStyle(e).cursor === 'pointer');
      const isFalse = e.closest('[data-junk],.ad,.cook,.cookie');
      if (clickable && !isFalse && e.getBoundingClientRect().height > 1 && !e.disabled) buttons.push(e);
      if (e.shadowRoot) walk(e.shadowRoot);
    }
  };
  walk(document);
  const other = /cookie|закрыть|принять|отмена|×|предыдущ|далее|ответить|сдать|проверить|завершить|пропустить/i;
  const start = buttons.find(b => /начать|начн|старт|поехали|приступ|пройти/i.test(b.innerText))
    || buttons.find(b => !other.test(b.innerText));
  if (start) start.click();
}
"""

# Всё, что видно в одном фрейме (вместе с shadow DOM): текст, поля и отмеченные варианты.
_FRAME_STATE_JS = """
() => {
  let text = document.body ? document.body.innerText : '';
  // Реклама и чат меняются по таймеру: под нагрузкой два прохода застают их разными. Клики по ним сравниваются отдельно
  for (const junk of document.querySelectorAll('[data-junk]')) text = text.replace(junk.innerText, '');
  const state = [text.replace(/\\n+/g, '\\n')];
  const walk = root => {
    for (const e of root.querySelectorAll('*')) {
      if (e.matches('input,select,textarea')) state.push([e.type, e.value, !!e.checked].join('|'));
      if (e.matches('[aria-checked=true],[aria-selected=true],[class*=sel],[class*=active],[class*=chosen]'))
        state.push(e.className + '|' + (e.innerText || ''));
      if (e.shadowRoot) { state.push(e.shadowRoot.textContent); walk(e.shadowRoot); }
    }
  };
  walk(document);
  return state.join('\\n');
}
"""


class FakeOllama:
    """Вместо модели, читающей картинки: у одинаковых картинок одинаковый «прочитанный» текст."""

    async def chat(self, messages: list[dict], **_: Any) -> Any:
        picture = messages[0]["images"][0]
        text = f"Вопрос с картинки {hashlib.md5(picture.encode()).hexdigest()[:8]}"
        return type("Reply", (), {"message": type("Message", (), {"content": text})})


class PageAgent(Protocol):
    """Что проверке нужно от агента. Поменялось устройство нового агента — меняется только его переходник."""

    async def observe(self) -> str: ...

    async def answer(self, number: int, values: list[str]) -> str: ...


class DriverAgent:
    """Общее у старого QuizDriver и нового TestSession: показать вопросы и поставить ответ."""

    def __init__(self, driver: Any) -> None:
        self._driver = driver

    async def observe(self) -> str:
        return await self._driver.observe() or ""

    async def answer(self, number: int, values: list[str]) -> str:
        result = await self._driver.answer(number, values)
        return result.error or result.extracted_content or ""


class OriginalAgent(DriverAgent):
    """Переходник к original/agent.py: там браузер и страница лежат прямо в QuizDriver."""

    def __init__(self, module: ModuleType, browser: Browser, page: Page) -> None:
        super().__init__(module.QuizDriver())
        self._driver.browser, self._driver.page = browser, page

    @property
    def questions(self) -> list[dict]:
        """Вопросы, показанные модели. Нужны только для составления сценария по старому агенту."""
        return self._driver.shown


class SolverAgent(DriverAgent):
    """Переходник к новому агенту: страницей владеет TestPage."""

    def __init__(self, module: ModuleType, browser: Browser, page: Page) -> None:
        super().__init__(module.TestSession(Settings(ai_mode=False), module.TestSubject(), ReferenceLibrary(Settings()),
                                            lambda event: None))
        self._driver.tab.browser, self._driver.tab.page = browser, page
        self._driver._missed.number_to_wait = self._never_wait

    @staticmethod
    async def _never_wait(snapshot: Any) -> str:
        """Нарочное отличие: у незамеченного вопроса новый агент ждёт человека, а старый молча идёт дальше.
        Здесь человека нет, поэтому сравниваем без ожидания. Само ожидание проверяет test_session.py."""
        return ""


@dataclass(frozen=True)
class ScriptedAnswer:
    """Готовый ответ: какой по счёту взгляд на страницу, номер вопроса и значения."""
    step: int
    number: int
    values: list[str]


@dataclass
class Playthrough:
    """Запись прохождения: что агент увидел, что ему ответили на ответы, что стало со страницей, что нажато и введено."""
    seen: list[str] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> int:
        """Сколько ответов поставлено. Ноль значит, что проверка ничего не проверила."""
        return sum("ответ поставлен" in reply for reply in self.replies)


class AnswerGuesser:
    """Придумывает ответ, который подходит вопросу по форме."""

    def guess(self, question: dict) -> list[str]:
        maker = getattr(self, f"_guess_{question['type']}")
        return [value for value in maker(question) if value.strip()] or ["42"]

    def fix(self, question: dict, reply: str) -> list[str] | None:
        """Агент отказал и перечислил настоящие пункты («Есть: «А» | «Б»») — берём первый из них."""
        found = re.search(r"Есть: «([^»]+)»", reply)
        if not found or question["type"] not in ("select", "match"):
            return None
        return self._pairs([row["label"] for row in question["rows"]], [found[1]])

    @staticmethod
    def _pairs(left: list[str], right: list[str]) -> list[str]:
        """Каждому слева — следующий справа по кругу. Без подписи слева ответ — просто значение."""
        return [f"{name} → {right[i % len(right)]}" if name else right[i % len(right)] for i, name in enumerate(left)]

    def _guess_single(self, question: dict) -> list[str]:
        return [question["options"][0]["text"]]

    def _guess_multi(self, question: dict) -> list[str]:
        return [option["text"] for option in question["options"][:2]]

    def _guess_text(self, question: dict) -> list[str]:
        return [str(42 + i) for i in range(len(question["fields"]))]

    def _guess_match(self, question: dict) -> list[str]:
        """У каждой строки свой список пунктов: берём пункт с номером строки, чтобы ответы различались."""
        pairs = []
        for i, row in enumerate(question["rows"]):
            choices = [option["text"] for option in row.get("options") or [] if not option.get("ph")] or ["42"]
            pairs += self._pairs([row["label"]], [choices[i % len(choices)]])
        return pairs

    _guess_select = _guess_match

    def _guess_grid(self, question: dict) -> list[str]:
        return self._pairs(list(question["grid"]), question["cols"])

    def _guess_order(self, question: dict) -> list[str]:
        return [item["text"] for item in reversed(question["items"])]

    def _guess_pairs(self, question: dict) -> list[str]:
        return self._pairs(question["left"], question["right"])

    def _guess_match_drag(self, question: dict) -> list[str]:
        return self._pairs([item["text"] for item in question["items"]], [zone["text"] for zone in question["zones"]])


class PagePlayer:
    """Открывает страницу и проводит по ней агента, записывая всё, что произошло."""

    def __init__(self, browser: Browser, address: str, max_steps: int, skip: int = 0, pause: int = 0) -> None:
        """skip — сколько первых вопросов пропустить кнопкой «Пропустить», pause — сколько мс ждать перед каждым взглядом."""
        self._browser = browser
        self._address = address
        self._max_steps = max_steps
        self._skip = skip
        self._pause = pause

    async def record(self, original: ModuleType) -> tuple[Playthrough, list[ScriptedAnswer]]:
        """Старый агент: проходит страницу и составляет сценарий."""
        play, page = await self._open()
        agent, guesser, script = OriginalAgent(original, self._browser, page), AnswerGuesser(), []
        for step in range(self._max_steps):
            await page.wait_for_timeout(self._pause)
            play.seen.append(await agent.observe())
            questions = list(agent.questions)
            if not questions:
                break
            for number, question in enumerate(questions, start=1):
                values = guesser.guess(question)
                reply = await self._answer(agent, page, play, ScriptedAnswer(step, number, values), script)
                fixed = guesser.fix(question, reply)
                if fixed:
                    await self._answer(agent, page, play, ScriptedAnswer(step, number, fixed), script)
        await page.context.close()
        return play, script

    async def repeat(self, new: ModuleType, script: list[ScriptedAnswer], steps: int) -> Playthrough:
        """Новый агент: повторяет сценарий старого."""
        play, page = await self._open()
        agent: PageAgent = SolverAgent(new, self._browser, page)
        for step in range(steps):
            await page.wait_for_timeout(self._pause)
            play.seen.append(await agent.observe())
            for answer in [item for item in script if item.step == step]:
                await self._answer(agent, page, play, answer, [])
        await page.context.close()
        return play

    async def _open(self) -> tuple[Playthrough, Page]:
        play = Playthrough()
        context = await self._browser.new_context(viewport={"width": 1280, "height": 900})
        await context.expose_binding("recordAction", lambda _, text: play.actions.append(self._steady(text)))
        await context.add_init_script(_PREPARE_PAGE_JS)
        page = await context.new_page()
        await page.goto(self._address)
        await page.wait_for_timeout(300)   # фрейм с тестом появляется не сразу
        for frame in page.frames:
            await frame.evaluate(_START_TEST_JS)
        await page.wait_for_timeout(300)
        for _ in range(self._skip):
            await page.get_by_role("button", name="Пропустить").click()
        return play, page

    async def _answer(self, agent: PageAgent, page: Page, play: Playthrough, answer: ScriptedAnswer,
                      script: list[ScriptedAnswer]) -> str:
        script.append(answer)
        reply = await agent.answer(answer.number, answer.values)
        play.replies.append(reply)
        play.pages.append(await self._page_state(page))
        return reply

    async def _page_state(self, page: Page) -> str:
        states = [await frame.evaluate(_FRAME_STATE_JS) for frame in page.frames if not frame.is_detached()]
        return self._steady("\n".join(states))

    @staticmethod
    def _steady(text: str) -> str:
        """Убирает часы и таймеры: они отличаются в каждом запуске."""
        return re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "<время>", text)
