"""Действия, которые может вызвать модель: ответ, клик, перетаскивание, поиск, завершение."""
import asyncio
import logging
import re

from browser_use import ActionResult, Browser, Tools
from pydantic import BaseModel, ConfigDict, Field

from .config import MAX_SEARCHES_PER_TEST, PRESS_FINAL_BUTTON, SEARCH_ENABLED, VISION_ON_DEMAND
from .driver import DRIVER
from .notes import REF
from .questions import LAST_ACTION, _short
from .search import SEARCH_STATE, search_in_background_tab
from .text import _EDGE, _is_nav_text, _norm


# Действия, которые агенту не нужны. Меньше действий — короче схема в промпте и меньше ошибок.
# ВАЖНО: Agent(exclude_actions=...) молча игнорируется, исключать нужно через Tools.
EXCLUDED_ACTIONS = [
    "search", "navigate", "go_back", "switch", "close",
    "extract", "evaluate", "save_as_pdf", "search_page", "find_elements",
    "read_file", "write_file", "replace_file", "upload_file",
] + ([] if VISION_ON_DEMAND else ["screenshot"])


class AnswerAction(BaseModel):
    question: int = Field(ge=1, description="Question number N from the block 'ВОПРОСЫ НА СТРАНИЦЕ' (В1 → 1)")
    values: list[str] = Field(
        min_length=1,
        description="One choice: ['exact option text']. Several: all correct options. Text input: ['answer']. "
                    "Matching: ['left → right', ...]. Order: all items in the correct order.",
    )


class DragAction(BaseModel):
    from_index: int = Field(ge=1, description="Index of the element to drag")
    from_text: str = Field(description="Exact visible text of the dragged element")
    to_index: int = Field(ge=1, description="Index of the place to drop it on")
    to_text: str = Field(description="Exact visible text of the drop place ('' if it is empty)")


class VerifiedClickAction(BaseModel):
    model_config = ConfigDict(title="ClickElementAction")
    index: int = Field(ge=1, description="Element index from browser_state")
    text: str = Field(description="Exact visible text of this element from browser_state, e.g. '6,15' or 'Далее'")


def _node_texts(node) -> list[str]:
    texts = {_norm(node.get_all_children_text())}
    try:
        texts.add(_norm(node.get_meaningful_text_for_llm()))
    except Exception:
        pass
    return [t for t in texts if t]


def _text_matches(expected: str, node) -> bool:
    e = _norm(expected)
    if not e:
        return False
    for t in _node_texts(node):
        if t == e:
            return True
        # «Начать» ↔ «Начать Enter», «26» ↔ «26 см» — совпадение целым словом в любую сторону
        for a, b in ((e, t), (t, e)):
            if re.search(rf"(?<!{_EDGE}){re.escape(a)}(?!{_EDGE})", b):
                return True
    return False


class WebSearchAction(BaseModel):
    query: str = Field(description="Short search query: essence of the question + answer options")


# «Сдать тест», «Завершить», «Отправить» — но не «Отправить ответ» одного вопроса
_HUMAN_BTN_RE = re.compile(r"^\s*(?:заверш|законч|сдать|отправить(?!\s+ответ\s*$)|узнать результат|finish|submit(?!\s+answer))", re.I)
_LEAVE_RE = re.compile(r"^\s*(?:заверш|законч|сдать|отправ|узнать результат|проверить|следующ|finish|submit)", re.I)


def build_tools() -> Tools:
    tools = Tools(exclude_actions=EXCLUDED_ACTIONS)

    # Клик с проверкой: модель называет индекс И текст элемента. Если они не совпадают
    # (как в В9: хотела «6,15», а индекс был у «6,05»), клика НЕ будет — модель получит
    # правильный индекс. Это важно для тестов, где ответ нельзя изменить после клика.
    click_by_index = tools._click_by_index
    del tools.registry.registry.actions["click"]

    @tools.registry.action(
        "Click element by index. Also pass its exact visible text from browser_state: "
        "the click happens only if index and text match.",
        param_model=VerifiedClickAction,
    )
    async def click(params: VerifiedClickAction, browser_session: Browser):
        node = await browser_session.get_element_by_index(params.index)
        if node is None:
            return ActionResult(error=f"Элемента [{params.index}] нет — страница изменилась, посмотри список элементов заново.")

        if not _text_matches(params.text, node):
            actual = _node_texts(node)
            actual_str = f"«{actual[0][:60]}»" if actual else "без текста"
            selector_map = await browser_session.get_selector_map()
            want = _norm(params.text)
            candidates = [
                idx for idx, n in selector_map.items()
                if idx != params.index and want in _node_texts(n)
            ]
            hint = (
                f" Элемент с текстом «{params.text}»: " + ", ".join(f"[{i}]" for i in candidates[-5:]) +
                (" (если их несколько — бери тот, что относится к текущему вопросу, обычно последний)."
                 if len(candidates) > 1 else ".")
                if candidates else
                f" Элемента с текстом «{params.text}» в списке нет — прокрути страницу или проверь текст."
            )
            logging.info("Клик отменён: [%s] это %s, а не «%s».", params.index, actual_str, params.text)
            LAST_ACTION["failed"] = True
            return ActionResult(
                error=f"Клик НЕ выполнен: [{params.index}] — это {actual_str}, а не «{params.text}».{hint}"
            )

        if DRIVER.answered and re.match(r"\s*(пройти тест|начать|приступить|start)", params.text, re.I):
            LAST_ACTION["failed"] = False
            return ActionResult(error="Тест уже идёт — «Начать»/«Пройти тест» не нажимаю. Новых вопросов нет — сделай wait.")
        if not PRESS_FINAL_BUTTON and DRIVER.ready and (DRIVER.answered or DRIVER.shown) and _HUMAN_BTN_RE.search(params.text):
            logging.info("✋ «%s» не нажимаю: финальную кнопку нажимает человек.", params.text)
            LAST_ACTION["failed"] = False
            return ActionResult(error=f"«{params.text}» НЕ нажата и не будет: её нажимает человек. Если в блоке есть вопросы "
                                      "без ответа — ответь на них через answer, если нет — вызови finish_test.")
        left = [q for q in DRIVER.shown if not DRIVER.is_answered(q) and q["key"] not in DRIVER.click_hint] if DRIVER.ready else []
        if left and (_is_nav_text(params.text) or _LEAVE_RE.search(params.text)):
            k = "leave:" + left[0]["key"]
            DRIVER.leave_tries[k] = DRIVER.leave_tries.get(k, 0) + 1
            if DRIVER.leave_tries[k] <= 2:   # если вопрос распознан ошибочно, с третьего раза пропускаем
                logging.info("✋ «%s» не нажимаю: на странице ещё есть вопросы без ответа.", params.text)
                LAST_ACTION["failed"] = False
                return ActionResult(error=f"«{params.text}» НЕ нажата: на странице ещё есть вопросы без ответа. Сначала answer "
                                          f"на В1 «{_short(left[0]['text'])}», остальные появятся после него. Кнопку нажмёт скрипт.")
        result = await click_by_index(params, browser_session)
        LAST_ACTION["failed"] = bool(result.error)
        if not result.error and not _is_nav_text(params.text):
            SEARCH_STATE["since_answer"] = 0  # ответ дан — по следующему вопросу снова можно искать
        return result

    @tools.registry.action(
        "Answer test question N from the block 'ВОПРОСЫ НА СТРАНИЦЕ'. The script clicks / types / selects / "
        "drags itself and presses 'Далее' when needed.",
        param_model=AnswerAction,
    )
    async def answer(params: AnswerAction, browser_session: Browser):
        if not DRIVER.ready:
            return ActionResult(error="Скрипт не подключён к странице — отвечай через click по индексам.")
        return await DRIVER.answer(params.question, params.values)

    @tools.registry.action(
        "Drag element from_index onto to_index (for unusual drag tasks not listed in 'ВОПРОСЫ НА СТРАНИЦЕ'). "
        "Pass the exact texts of both elements.",
        param_model=DragAction,
    )
    async def drag_and_drop(params: DragAction, browser_session: Browser):
        src = await browser_session.get_element_by_index(params.from_index)
        dst = await browser_session.get_element_by_index(params.to_index)
        if src is None or dst is None:
            return ActionResult(error="Элемента с таким индексом нет — страница изменилась.")
        if not _text_matches(params.from_text, src):
            return ActionResult(error=f"Не перетаскиваю: [{params.from_index}] — это не «{params.from_text}».")
        if params.to_text.strip() and not _text_matches(params.to_text, dst):
            return ActionResult(error=f"Не перетаскиваю: [{params.to_index}] — это не «{params.to_text}».")
        cdp = await browser_session.cdp_client_for_node(src)
        sid = cdp.session_id
        send = cdp.cdp_client.send
        try:
            await send.DOM.scrollIntoViewIfNeeded(params={"backendNodeId": src.backend_node_id}, session_id=sid)
        except Exception:
            pass
        a = await browser_session.get_element_coordinates(src.backend_node_id, cdp)
        b = await browser_session.get_element_coordinates(dst.backend_node_id, cdp)
        if not a or not b:
            return ActionResult(error="Не удалось определить положение элементов на экране.")
        sx, sy = a.x + a.width / 2, a.y + a.height / 2
        dx, dy = b.x + b.width / 2, b.y + b.height / 2

        async def mouse(kind, x, y, **kw):
            await send.Input.dispatchMouseEvent(params={"type": kind, "x": x, "y": y, **kw}, session_id=sid)

        await mouse("mouseMoved", sx, sy)
        await mouse("mousePressed", sx, sy, button="left", buttons=1, clickCount=1)
        for i in range(1, 16):  # плавно, 15 шагов — так перетаскивание понимают SortableJS и подобные
            await mouse("mouseMoved", sx + (dx - sx) * i / 15, sy + (dy - sy) * i / 15, button="left", buttons=1)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        await mouse("mouseReleased", dx, dy, button="left", buttons=0, clickCount=1)
        await asyncio.sleep(0.4)
        return ActionResult(extracted_content=f"Перетащил «{params.from_text}» на [{params.to_index}]. Проверь результат.")

    if SEARCH_ENABLED:
        @tools.registry.action(
            "Search the internet. Use ONLY when you do not know the answer for sure "
            "(a fact or rule you don't remember). Never for arithmetic. Query: question essence + options.",
            param_model=WebSearchAction,
            terminates_sequence=True,  # сначала прочитать выдачу, потом кликать
        )
        async def web_search(params: WebSearchAction, browser_session: Browser):
            if SEARCH_STATE["total"] >= MAX_SEARCHES_PER_TEST:
                return ActionResult(error="Лимит поиска на этот тест исчерпан — отвечай сам.")
            if SEARCH_STATE["since_answer"] >= 1:
                return ActionResult(error="По этому вопросу ты уже искал — теперь выбери ответ.")
            SEARCH_STATE["total"] += 1
            SEARCH_STATE["since_answer"] += 1
            logging.info("🔎 Поиск (%d/%d): %s", SEARCH_STATE["total"], MAX_SEARCHES_PER_TEST, params.query)
            try:
                engine, text = await search_in_background_tab(
                    browser_session.cdp_url, params.query,
                    DRIVER.answer_check(params.query) if DRIVER.ready else None,
                    DRIVER.deep_extract(params.query) if DRIVER.ready else None)
            except Exception as e:
                return ActionResult(error=f"Поиск не удался ({e}). Отвечай сам.")
            if not text:
                return ActionResult(error="Поиск ничего не дал. Отвечай сам.")
            hint = DRIVER.note_search(text) if DRIVER.ready else ""
            if hint:
                logging.info("%s", hint)
            return ActionResult(
                extracted_content=f"Результаты поиска ({engine}) по «{params.query}»:\n{text}" + (f"\n{hint}" if hint else "")
                + "\nСверь ответ с найденным: если найденное противоречит тому, что ты думал, — выбирай ПО НАЙДЕННОМУ. "
                  "В memory напиши, что именно нашёл."
                + (" Но если у вопроса есть отрывок из конспекта с прямым ответом — конспект главнее интернета."
                   if REF.chunks and not (DRIVER.ready and DRIVER.literary) else ""),
                long_term_memory=f"Искал в интернете: {params.query}",
                include_extracted_content_only_once=True,  # не таскать выдачу в следующие шаги
            )

    # Agent для некоторых моделей пересоздаёт click (клик по координатам) — не даём затереть наш
    tools._register_click_action = lambda: None

    # Встроенный done требует text + success с длинным описанием — маленькие модели
    # на нём «спотыкаются» и возвращают пустое действие. Действие без параметров надёжнее.
    @tools.action("Завершить работу: вызывай, когда отвечено на все вопросы и видна финальная кнопка.")
    async def finish_test() -> ActionResult:
        why = await DRIVER.finish_check()
        if why:
            logging.info("finish_test отклонён: %s.", why)
            return ActionResult(error=f"Тест НЕ закончен: {why}.")
        return ActionResult(is_done=True, success=True, extracted_content="Тест завершён")

    return tools
