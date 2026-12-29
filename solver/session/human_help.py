"""Пауза: программа ждёт, пока человек сделает своё."""
import asyncio
import logging
from collections.abc import Awaitable, Callable

from ..events import HumanDone, HumanNeeded, HumanPlace, Listener
from ..page import PageSnapshot, QuestionReader, TestPage
from ..questions import Question
from ..questions.question import picture_mark
from ..run.settings import Settings
from ..sources.ai_mode_page import AiModePage
from ..text import _norm

_CHECK_EVERY = 1.0   # сек
_CAPTCHA = "Google просит подтвердить, что вы не робот. Пройдите проверку, дальше программа продолжит сама."

# Всё, что человек мог поменять в ответе. Текст страницы не берём: там тикают часы
_ANSWER_STATE_JS = """() => {
  const state = [];
  const walk = root => {
    for (const e of root.querySelectorAll('*')) {
      if (e.matches('input,select,textarea')) state.push(e.value + '|' + !!e.checked);
      else if (e.isContentEditable) state.push(e.innerText);
      for (const name of ['aria-checked', 'aria-selected', 'aria-valuenow'])
        if (e.hasAttribute(name)) state.push(name + e.getAttribute(name));
      if (e.shadowRoot) walk(e.shadowRoot);
    }
  };
  walk(document);
  return state.join('\\n');
}"""


class HumanHelp:
    """Зовёт человека и понимает, когда можно продолжать. Ждёт сколько угодно, прервать может только «Стоп»."""

    def __init__(self, tab: TestPage, reader: QuestionReader, settings: Settings, tell: Listener) -> None:
        self._tab = tab
        self._reader = reader
        self._pause = settings.human_answer_pause
        self._tell = tell

    async def pass_captcha(self, page: AiModePage) -> None:
        async def is_passed() -> bool:
            return not (await page.state()).is_captcha
        await self._wait(_CAPTCHA, HumanPlace.GOOGLE, is_passed, page)

    async def answer(self, question: Question, reason: str, late: Callable[[], Awaitable[list[str]]] | None = None) -> list[str]:
        """Ждёт ответа человека. Вопрос на странице один и есть «Далее» — ждёт, пока он перейдёт дальше сам:
        иначе программа ушла бы после первой же галочки. Вопросов много или кнопки нет — ждёт, пока ответ
        простоит без изменений.
        late — опоздавший ответ Google. Пришёл, пока человек ничего не тронул, — вернём его; пусто — ответил человек."""
        found: list[str] = []
        before = await self._state(await self._reader.read(), question)
        last, still_for, missing = before, 0.0, 0

        async def is_answered() -> bool:
            nonlocal last, still_for, missing, found
            snapshot = await self._reader.read()
            if self._same(snapshot, question) is None:
                missing += 1
                return missing > 1   # один раз мог не дорисоваться сам сайт
            missing = 0
            if late and await self._state(snapshot, question) == before:
                found = await late()
                if found:
                    return True
            if len(snapshot.questions) == 1 and snapshot.next_buttons:
                return False
            now = await self._state(snapshot, question)
            still_for = still_for + _CHECK_EVERY if now == last else 0.0
            last = now
            return now != before and still_for >= self._pause
        await self._wait(f"{reason} Ответьте на вопрос сами, дальше программа продолжит.", HumanPlace.TEST, is_answered)
        return found

    async def show_question(self, reason: str, is_ready: Callable[[PageSnapshot], Awaitable[bool]]) -> None:
        """Вопроса, который программа понимает, на странице нет. Ждёт, пока появится."""
        async def is_shown() -> bool:
            return await is_ready(await self._reader.read())
        await self._wait(reason, HumanPlace.TEST, is_shown)

    async def _wait(self, text: str, place: HumanPlace, is_done: Callable[[], Awaitable[bool]],
                    page: AiModePage | None = None) -> None:
        """page — вкладка Google, если дело в ней, а не в тесте."""
        logging.info("✋ Жду человека: %s", text)
        self._tell(HumanNeeded(text, place, await self._tab_id(page or self._tab)))
        while True:
            await asyncio.sleep(_CHECK_EVERY)
            if self._tab.is_closed:
                raise RuntimeError("закрыта вкладка с тестом или сам Chrome")
            if await is_done():
                break
        logging.info("✋ Продолжаю.")
        self._tell(HumanDone())

    @staticmethod
    async def _tab_id(page: AiModePage | TestPage) -> str:
        """Нужен только для щелчка по уведомлению: не узнали — ждём и без него."""
        try:
            return await page.tab_id()
        except Exception:
            return ""

    @staticmethod
    def _same(snapshot: PageSnapshot, question: Question) -> Question | None:
        """Тот же вопрос на странице: после ответа ключ может измениться, а текст и вид остаются."""
        text = _norm(question.text)
        return snapshot.find(question.key) or next(
            (other for other in snapshot.questions if other.type is question.type and _norm(other.text) == text
             and picture_mark(other) == picture_mark(question)), None)

    async def _state(self, snapshot: PageSnapshot, question: Question) -> tuple:
        """Как сейчас отвечено: отметки, порядок карточек и всё введённое."""
        found = self._same(snapshot, question)
        if found is None:
            return ()
        try:
            entered = await found.frame.evaluate(_ANSWER_STATE_JS)
        except Exception:
            entered = ""
        return (found.is_answered, tuple(option.selected for option in found.options),
                tuple((card.text, card.place) for card in found.cards), tuple(row.chosen for row in found.rows), entered)
