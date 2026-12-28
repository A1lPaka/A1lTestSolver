"""Действия, которые может вызвать модель: ответ, клик, перетаскивание, поиск, завершение."""
import logging
from typing import Any

from browser_use import ActionResult, Browser, Tools

from ..questions import QuestionType
from ..run.settings import Settings
from ..session import TestSession
from ..sources import SearchResult
from ..text import _is_nav_text, _norm, short
from .action_params import AnswerAction, DragAction, VerifiedClickAction, WebSearchAction
from .click_guard import ClickGuard
from .elements import ElementDragger, is_same_element, texts_of

# Действия browser-use, которые агенту не нужны. Меньше действий — короче схема в промпте и меньше ошибок.
# ВАЖНО: Agent(exclude_actions=...) молча игнорируется, исключать нужно через Tools.
_EXCLUDED = [
    "search", "navigate", "go_back", "switch", "close",
    "extract", "evaluate", "save_as_pdf", "search_page", "find_elements",
    "read_file", "write_file", "replace_file", "upload_file",
]
_DRAGGED_BY_SCRIPT = (QuestionType.MATCH_DRAG, QuestionType.ORDER)


class AgentActions:
    """Набор действий для модели. Имена методов без «_» — это имена действий, их модель и пишет в ответе."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        self._settings = settings
        self._session = session
        self._guard = ClickGuard(settings, session)
        self._tools = Tools(exclude_actions=_EXCLUDED + ([] if settings.screenshot_on_demand else ["screenshot"]))
        self._click_by_index = self._tools._click_by_index   # обычный клик browser-use, без проверок
        self._register()

    @property
    def tools(self) -> Tools:
        """То, что понимает browser-use."""
        return self._tools

    def _register(self) -> None:
        """Заменяет обычный click своим и добавляет остальные действия. Порядок виден модели в схеме."""
        registry = self._tools.registry
        del registry.registry.actions["click"]
        registry.action("Click element by index. Also pass its exact visible text from browser_state: "
                        "the click happens only if index and text match.", param_model=VerifiedClickAction)(self.click)
        registry.action("Answer test question N from the block 'ВОПРОСЫ НА СТРАНИЦЕ'. The script clicks / types / selects / "
                        "drags itself and presses 'Далее' when needed.", param_model=AnswerAction)(self.answer)
        registry.action("Drag element from_index onto to_index (for unusual drag tasks not listed in 'ВОПРОСЫ НА СТРАНИЦЕ'). "
                        "Pass the exact texts of both elements.", param_model=DragAction)(self.drag_and_drop)
        if self._settings.search_enabled:
            registry.action("Search the internet. Use ONLY when you do not know the answer for sure "
                            "(a fact or rule you don't remember). Never for arithmetic. Query: question essence + options.",
                            param_model=WebSearchAction,
                            terminates_sequence=True)(self.web_search)   # сначала прочитать выдачу, потом кликать
        # Agent для некоторых моделей пересоздаёт click (клик по координатам) — не даём затереть наш
        self._tools._register_click_action = lambda: None
        # Встроенный done требует text + success с длинным описанием — маленькие модели
        # на нём «спотыкаются» и возвращают пустое действие. Действие без параметров надёжнее.
        self._tools.action("Завершить работу: вызывай, когда отвечено на все вопросы и видна финальная кнопка.")(self.finish_test)

    # --- клик ---
    async def click(self, params: VerifiedClickAction, browser_session: Browser) -> ActionResult:
        """Клик с проверкой: модель называет индекс И текст элемента. Не совпали (хотела «6,15», а индекс
        у «6,05») — клика НЕ будет, модель получит правильный индекс. Ответ после клика часто уже не изменить."""
        node = await browser_session.get_element_by_index(params.index)
        if node is None:
            return ActionResult(error=f"Элемента [{params.index}] нет — страница изменилась, посмотри список элементов заново.")
        if not is_same_element(params.text, node):
            self._session.book.last_action_failed = True
            return ActionResult(error=await self._wrong_index(params, node, browser_session))
        refusal = self._guard.refusal(params.text)
        if refusal:
            self._session.book.last_action_failed = False
            return ActionResult(error=refusal)
        result = await self._click_by_index(params, browser_session)
        self._session.book.last_action_failed = bool(result.error)
        if not result.error and not _is_nav_text(params.text):
            self._session.search.answer_given()   # ответ дан — по следующему вопросу снова можно искать
        return result

    @staticmethod
    async def _wrong_index(params: VerifiedClickAction, node: Any, browser: Browser) -> str:
        """Что на самом деле под этим индексом и где искать нужный элемент."""
        texts = texts_of(node)
        actual = f"«{texts[0][:60]}»" if texts else "без текста"
        wanted = _norm(params.text)
        found = [index for index, other in (await browser.get_selector_map()).items()
                 if index != params.index and wanted in texts_of(other)]
        if found:
            hint = f" Элемент с текстом «{params.text}»: " + ", ".join(f"[{index}]" for index in found[-5:]) + (
                " (если их несколько — бери тот, что относится к текущему вопросу, обычно последний)." if len(found) > 1 else ".")
        else:
            hint = f" Элемента с текстом «{params.text}» в списке нет — прокрути страницу или проверь текст."
        logging.info("Клик отменён: [%s] это %s, а не «%s».", params.index, actual, params.text)
        return f"Клик НЕ выполнен: [{params.index}] — это {actual}, а не «{params.text}».{hint}"

    # --- ответ ---
    async def answer(self, params: AnswerAction, browser_session: Browser) -> ActionResult:
        if not self._session.ready:
            return ActionResult(error="Скрипт не подключён к странице — отвечай через click по индексам.")
        return await self._session.answer(params.question, params.values)

    # --- перетаскивание ---
    async def drag_and_drop(self, params: DragAction, browser_session: Browser) -> ActionResult:
        result = await self._drag(params, browser_session)
        self._session.book.last_action_failed = bool(result.error)
        if result.error:
            logging.info("Перетаскивание не выполнено: %s", result.error)
        return result

    def _drag_refusal(self) -> str | None:
        """Распознанный вопрос расставляет скрипт через answer: сама модель путает индексы и повторяет одно и то же.
        Если answer на нём не сработал, перетаскивать можно."""
        book = self._session.book
        for number, question in enumerate(self._session.shown if self._session.ready else [], 1):
            if question.type in _DRAGGED_BY_SCRIPT and not book.is_answered(question) and question.key not in book.stuck:
                return (f"сам не перетаскивай, это сделает скрипт. Ответь на В{number} «{short(question.text)}» одним "
                        f"действием answer(question={number}, values=[...]), формат values указан в блоке вопросов.")
        return None

    async def _drag(self, params: DragAction, browser_session: Browser) -> ActionResult:
        refusal = self._drag_refusal()
        if refusal:
            return ActionResult(error=refusal)
        source = await browser_session.get_element_by_index(params.from_index)
        target = await browser_session.get_element_by_index(params.to_index)
        if source is None or target is None:
            return ActionResult(error="Элемента с таким индексом нет — страница изменилась.")
        if not is_same_element(params.from_text, source):
            return ActionResult(error=f"Не перетаскиваю: [{params.from_index}] — это не «{params.from_text}».")
        if params.to_text.strip() and not is_same_element(params.to_text, target):
            return ActionResult(error=f"Не перетаскиваю: [{params.to_index}] — это не «{params.to_text}».")
        if not await ElementDragger(browser_session).drag(source, target):
            return ActionResult(error="Не удалось определить положение элементов на экране.")
        return ActionResult(extracted_content=f"Перетащил «{params.from_text}» на [{params.to_index}]. Проверь результат.")

    # --- поиск ---
    async def web_search(self, params: WebSearchAction, browser_session: Browser) -> ActionResult:
        session = self._session
        if session.search.is_limit_reached:
            return ActionResult(error="Лимит поиска на этот тест исчерпан — отвечай сам.")
        if session.search.was_used:
            return ActionResult(error="По этому вопросу ты уже искал — теперь выбери ответ.")
        session.search.count(params.query)
        evidence = session.hints.evidence(session.shown, params.query) if session.ready else None
        try:
            with session.searching():
                found = await session.search.find(browser_session.cdp_url, params.query, evidence)
        except Exception as error:
            return ActionResult(error=f"Поиск не удался ({error}). Отвечай сам.")
        if not found.text:
            return ActionResult(error="Поиск ничего не дал. Отвечай сам.")
        return ActionResult(
            extracted_content=self._search_report(params.query, found),
            long_term_memory=f"Искал в интернете: {params.query}",
            include_extracted_content_only_once=True)   # не таскать выдачу в следующие шаги

    def _search_report(self, query: str, found: SearchResult) -> str:
        """Выдача, подсказка скрипта и что с ними делать."""
        session = self._session
        hint = session.hints.read(session.shown, found.text) if session.ready else ""
        if hint:
            logging.info("%s", hint)
        is_literary = bool(session.ready and session.subject.literary)
        return (f"Результаты поиска ({found.engine}) по «{query}»:\n{found.text}" + (f"\n{hint}" if hint else "")
                + "\nСверь ответ с найденным: если найденное противоречит тому, что ты думал, — выбирай ПО НАЙДЕННОМУ. "
                  "В memory напиши, что именно нашёл."
                + (" Но если у вопроса есть отрывок из конспекта с прямым ответом — конспект главнее интернета."
                   if not session.library.is_empty and not is_literary else ""))

    # --- конец ---
    async def finish_test(self) -> ActionResult:
        reason = await self._session.finish_refusal()
        if reason:
            logging.info("finish_test отклонён: %s.", reason)
            return ActionResult(error=f"Тест НЕ закончен: {reason}.")
        return ActionResult(is_done=True, success=True, extracted_content="Тест завершён")
