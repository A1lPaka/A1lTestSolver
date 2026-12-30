"""Кнопки перехода: «Далее», «Ответить», «Продолжить»."""
import asyncio
import logging
import time

from ..action_log import why
from ..answers import Mouse
from ..page import PageButton, PageSnapshot, ProgressCounter, QuestionReader, QuestionWaiter, TestPage
from ..page_js import _CONTINUE_JS
from ..page_phrases import DONE_RE, NOT_CONTINUE_RE
from ..questions import Question, QuestionType
from ..run.settings import Settings
from ..text import _norm, short
from .answer_book import AnswerBook
from .last_button import ANSWER_BUTTON_RE, LastButton

_RECENT_ANSWER = 90       # секунд: пока ответ недавний, «отвечено» — точно работа скрипта
_MAX_BUTTONS_IN_ROW = 3
_CHANGED_ITSELF = "Вопрос сменился сам (автопереход)."


class Navigator:
    """Ведёт по тесту от вопроса к вопросу. Финальную кнопку («Сдать тест») не нажимает никогда."""

    never_continue = NOT_CONTINUE_RE   # кнопки с такими словами тест не продолжают
    maybe_final = DONE_RE              # такие на одних сайтах подтверждают вопрос, на других сдают весь тест

    def __init__(self, tab: TestPage, reader: QuestionReader, waiter: QuestionWaiter, mouse: Mouse, book: AnswerBook,
                 settings: Settings) -> None:
        self._tab = tab
        self._reader = reader
        self._waiter = waiter
        self._mouse = mouse
        self._book = book
        self._settings = settings
        self._progress = ProgressCounter(tab)
        self._presses: dict[frozenset[str], int] = {}   # вид страницы → сколько раз на нём нажимали
        self._pressed_here: set[tuple[frozenset[str], str]] = set()   # вопросы на экране и нажатая при них «Далее»
        self._last_button = LastButton(book)
        self._pressed_continue: set[str] = set()        # тексты уже нажатых необычных кнопок

    # --- перед показом вопросов модели ---
    async def skip_intro(self, snapshot: PageSnapshot) -> PageSnapshot:
        """Тест ещё не начат, вопросов нет, а «Далее» есть (страница-вступление после «Пройти тест»):
        жмём сами — слабые модели здесь путаются и кликают по чему попало."""
        buttons = snapshot.active_next_buttons
        if snapshot.questions or not buttons or self._book.answers:
            return snapshot
        look = frozenset({"intro:" + buttons[0].text})
        if self._presses.get(look, 0) >= 2 or ANSWER_BUTTON_RE.search(buttons[0].text):
            return snapshot
        logging.info("Вопросов ещё нет, есть «%s» — нажимаю её сам (вступление теста).", buttons[0].text)
        return await self._press_and_wait(snapshot, look)

    async def leave_answered_page(self, snapshot: PageSnapshot) -> PageSnapshot:
        """Всё на странице отвечено, а «Далее» не нажата (например, после «Ответить» появилась «Далее»).
        Только если недавно отвечал сам скрипт: иначе «отвечено» может оказаться ошибкой распознавания."""
        self._last_button.hold(snapshot)
        buttons = snapshot.active_next_buttons
        if self._book.unanswered(snapshot) or not buttons or self._waiter.seconds_since_answer >= _RECENT_ANSWER:
            return snapshot
        if snapshot.menu and (snapshot.keys, buttons[0].text) in self._pressed_here:
            return snapshot   # уже нажимали, страница та же: к остальным вопросам ведёт меню
        # число ответов — чтобы одинаково «пустые» страницы разных вопросов не считались одной и той же
        look = snapshot.keys | {"nav:" + buttons[0].text, f"answered:{len(self._book.answers)}"}
        if self._presses.get(look) or not self._may_press(snapshot, buttons[0]):
            return snapshot
        logging.info("Все вопросы на странице отвечены — нажимаю «%s».", buttons[0].text)
        return await self._press_and_wait(snapshot, look)

    async def continue_test(self, snapshot: PageSnapshot) -> PageSnapshot:
        """Вопросы кончились, но тест может идти дальше через кнопку с необычным текстом."""
        if self._book.unanswered(snapshot) or not self._book.answers or self._book.unseen_number(snapshot):
            return snapshot
        if not await self.press_continue(snapshot):
            return snapshot
        self._tab.has_moved_on = False
        return await self._waiter.wait(force=True)

    async def _press_and_wait(self, snapshot: PageSnapshot, look: frozenset[str]) -> PageSnapshot:
        await self._press_next(snapshot, look)
        self._tab.has_moved_on = False   # модель ещё не видела вопросов этого шага: устаревать нечему
        return await self._waiter.wait()

    # --- после ответа ---
    async def go_on(self, question: Question, before: PageSnapshot) -> str:
        """Вопрос отвечен: ждём автоперехода или жмём «Далее». Возвращает пояснение для модели."""
        after = await self._leave(question, before)
        logging.info("➡️ После ответа: %s", after or "на странице есть ещё вопросы, никуда не перехожу.")
        return after

    async def _leave(self, question: Question, before: PageSnapshot) -> str:
        snapshot = await self._reader.read()
        if self._is_changed(question, before, snapshot):
            self._tab.has_moved_on = True
            return _CHANGED_ITSELF
        if self._book.unanswered(snapshot):
            return ""   # на странице есть ещё вопросы — сначала они
        await asyncio.sleep(self._settings.auto_advance_wait)
        snapshot = await self._reader.read()
        if self._is_changed(question, before, snapshot):
            self._tab.has_moved_on = True
            return _CHANGED_ITSELF
        self._last_button.hold(snapshot, is_just_answered=True)
        if snapshot.active_next_buttons:
            return await self._press_next(snapshot, snapshot.keys | {question.key})
        if snapshot.final_buttons:
            return self._finish_advice(snapshot)
        return ("Кнопки «Далее» нет. Если вопрос не сменится — возможно, вопросы ниже: прокрути страницу (scroll), "
                "или нажми нужную кнопку через click.")

    @staticmethod
    def _is_changed(question: Question, before: PageSnapshot, after: PageSnapshot) -> bool:
        """Сайт сам перешёл дальше: ни отвеченного вопроса, ни его соседей на странице больше нет."""
        if question.type in (QuestionType.ORDER, QuestionType.MATCH_DRAG):
            return False   # после перетаскивания вопрос «меняет вид» — это не признак
        # ключ вопроса после ответа может измениться (выбранный пункт списка, текст в поле) —
        # если на странице тот же текст вопроса того же типа, вопрос никуда не делся
        text = _norm(question.text)
        if any(_norm(other.text) == text and other.type is question.type for other in after.questions):
            return False
        return not (before.keys | {question.key}) & after.keys

    # --- сами нажатия ---
    def _may_press(self, snapshot: PageSnapshot, button: PageButton) -> bool:
        """Нельзя, если вопрос на странице не распознан: сортировка и сопоставление часто оживают
        на полсекунды позже кнопок, и вопрос ушёл бы без ответа."""
        if snapshot.questions:
            return True
        return not ANSWER_BUTTON_RE.search(button.text) and not self._book.unseen_number(snapshot)

    async def _press_next(self, snapshot: PageSnapshot, look: frozenset[str]) -> str:
        """Жмёт «Далее»/«Ответить». Если после «Ответить» вопрос закрылся, а новых вопросов нет
        и появилась «Далее» — жмёт и её. look — вид страницы: по нему видно, сменилась ли она."""
        self._waiter.button_pressed()
        pressed: list[str] = []
        while snapshot.active_next_buttons and len(pressed) < _MAX_BUTTONS_IN_ROW:
            button = snapshot.active_next_buttons[0]
            if pressed and not self._may_press(snapshot, button):
                return f"{self._report(pressed)} — открывается следующий вопрос."
            self._presses[look] = self._presses.get(look, 0) + 1
            self._pressed_here.add((snapshot.keys, button.text))
            error = await self._mouse.click(button.frame, button.id, f"кнопка «{button.text}»")
            if error:
                return f"Скрипт не смог нажать «{button.text}» ({error}) — нажми её сам через click."
            pressed.append(button.text)
            self._tab.has_moved_on = True
            await self._wait_change(look)
            snapshot = await self._reader.read()
            self._last_button.hold(snapshot)
            if self._book.unanswered(snapshot):
                return f"{self._report(pressed)} — открыт следующий вопрос."
            if look & snapshot.keys:
                break   # вопрос остался на месте — повторно не жмём
            look = snapshot.keys | {"nav:" + button.text}
        if snapshot.final_buttons and not self._book.unanswered(snapshot):
            return f"{self._report(pressed)}. {self._finish_advice(snapshot)}"
        return f"{self._report(pressed)}, но новый вопрос не появился — посмотри на страницу."

    def _finish_advice(self, snapshot: PageSnapshot) -> str:
        """Видна финальная кнопка. Говорим «всё отвечено», только если это правда: иначе модель закончит раньше времени."""
        if len(snapshot.menu) > len(self._book.log):
            return "Вопросы на экране кончились, остальные скрипт откроет сам. Подожди (wait)."
        skipped = self._book.skipped_on(snapshot)
        start = (f"Без ответа остался вопрос «{short(skipped[0].text)}», его закончит человек. На остальные ответы есть"
                 if skipped else "Все вопросы отвечены")
        return f"{start}, видна финальная кнопка «{snapshot.final_buttons[0].text}» — {self._settings.final_instruction}"

    @staticmethod
    def _report(pressed: list[str]) -> str:
        return f"Скрипт нажал «{' → '.join(pressed)}»"

    async def _wait_change(self, look: frozenset[str], timeout: float = 4.0) -> None:
        """Ждёт, пока прежние вопросы исчезнут со страницы."""
        started = time.perf_counter()
        while time.perf_counter() < started + timeout:
            await asyncio.sleep(0.3)
            try:
                if not look & (await self._reader.read()).keys:
                    logging.info("➡️ Прежний вопрос ушёл со страницы через %.1f с.", time.perf_counter() - started)
                    return
            except Exception as error:
                logging.info("➡️ Страница не прочиталась, смотрю ещё раз: %s", why(error))
        logging.info("➡️ За %.0f с прежний вопрос со страницы не ушёл.", timeout)

    async def _has_more_questions(self, snapshot: PageSnapshot) -> bool:
        """На экране «Вопрос 3 из 10»: этот вопрос точно не последний. Счётчика нет — считаем, что последний."""
        progress = await self._progress.update() if snapshot.counter else None
        return progress is not None and int(snapshot.counter) < progress[1]

    async def press_continue(self, snapshot: PageSnapshot) -> bool:
        """Все вопросы отвечены, «Далее» нет, но тест идёт дальше через кнопку с необычным текстом
        («Проверить пересечение»). Жмёт последнюю ещё не нажатую такую кнопку во фрейме теста.
        «Готово» в конце теста не жмёт, а добавляет в snapshot к финальным кнопкам."""
        frame = self._tab.live_test_frame
        if frame is None:
            return False
        try:
            found = await asyncio.wait_for(frame.evaluate(_CONTINUE_JS), 4)
        except Exception:
            return False
        self._last_button.hold(snapshot)
        final = {button.text for button in snapshot.final_buttons}
        found = [button for button in found if button["text"] not in final]
        done = [button for button in found if self.maybe_final.search(button["text"])]
        has_more = bool(done) and await self._has_more_questions(snapshot)
        if done and not has_more:
            found = [button for button in found if button not in done]
            snapshot.final_buttons += [PageButton(button["text"], button["id"], frame=frame) for button in done]
        # «Готово» под каждым вопросом нажимаем каждый раз, остальные кнопки — по одному разу
        mark = {button["id"]: button["text"].lower() + (f" {snapshot.counter}" if button in done else "") for button in found}
        new = [button for button in found if mark[button["id"]] not in self._pressed_continue
               and not self.never_continue.search(button["text"])]
        if not new:
            return False
        text = new[-1]["text"]
        self._pressed_continue.add(mark[new[-1]["id"]])
        button = frame.locator(f'[data-qa-c="{new[-1]["id"]}"]').first
        try:
            await button.click(timeout=3000)
        except Exception as error:
            logging.info("🖱️ Клик: кнопка «%s» — обычный не вышел: %s", text, why(error))
            try:
                await button.evaluate("e => e.click()")
            except Exception as error:
                logging.info("🖱️ Клик: кнопка «%s» — запасной тоже не вышел: %s", text, why(error))
                return False
        logging.info("➡️  Вопросов нет — нажал кнопку перехода «%s».", text)
        self._tab.has_moved_on = True
        self._waiter.button_pressed()
        await asyncio.sleep(1.0)
        return True
