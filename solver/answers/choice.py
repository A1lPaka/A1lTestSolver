"""Ответ выбором: кружки, галочки и таблица."""
import logging
import re

from ..action_log import listed, why
from ..page_js import _OPTION_STATE_JS
from ..questions import OptionMatcher, Question, QuestionType, split_pair
from ..questions.question import Option
from .base import AnswerError, AnswerWriter
from .mouse import element


class OptionWriter(AnswerWriter):
    """Общее для вариантов: отмечен ли вариант и как отметить его напрямую."""

    @staticmethod
    async def _states(question: Question, ids: list[str]) -> list[bool | None]:
        """Отмечены ли элементы. None — по элементу не понять."""
        return await question.frame.evaluate(_OPTION_STATE_JS, ids)

    async def _is_unmarked(self, question: Question, option: Option) -> bool:
        """Кружок точно остался пустым. У самодельного варианта кружка нет, о нём судить нельзя."""
        return bool(option.input_id) and (await self._states(question, [option.input_id]))[0] is False

    @staticmethod
    async def _mark(question: Question, option: Option) -> None:
        """Клик по подписи не сработал — нажимаем прямо на кружок."""
        logging.info("☑️ «%s»: после клика не отмечен — отмечаю кружок напрямую.", option.text)
        await element(question.frame, option.input_id).check(force=True, timeout=3000)


class SingleChoiceWriter(OptionWriter):
    """Один вариант."""

    types = (QuestionType.SINGLE,)

    async def write(self, question: Question, values: list[str]) -> None:
        if len(values) != 1:
            raise AnswerError("в этом вопросе один ответ — передай один вариант.")
        option = question.options[self._found(OptionMatcher(question.option_texts).find_picture(values[0]))]
        if option.selected:
            logging.info("☑️ «%s» уже выбран, не нажимаю.", option.text)
            return   # уже выбран — повторный клик мог бы снять выбор
        await self._click(question, option.id, what=f"вариант «{option.text}»")
        if await self._is_unmarked(question, option):
            await self._mark(question, option)
            if await self._is_unmarked(question, option):
                raise AnswerError(f"вариант «{option.text}» не отметился.")
        logging.info("☑️ «%s»: %s", option.text, "отмечен." if option.input_id else "нажат; кружка нет, проверить отметку нельзя.")


class MultiChoiceWriter(OptionWriter):
    """Несколько вариантов: лишние отметки снимает, недостающие ставит."""

    types = (QuestionType.MULTI,)

    async def write(self, question: Question, values: list[str]) -> None:
        matcher = OptionMatcher(question.option_texts)
        wanted = {self._found(matcher.find_picture(value)) for value in values}
        logging.info("☑️ Должны быть отмечены: %s", listed([question.options[i].text for i in sorted(wanted)]))
        # что нажимать, решаем до первого клика: самодельная отметка узнаётся по отличию от соседей,
        # и когда отмечена половина, отличаться начинают уже пустые варианты
        to_click = [option for i, option in enumerate(question.options) if await self._needs_click(question, option, i in wanted)]
        for option in to_click:
            await self._click(question, option.id, option.text)
        if not any(option.input_id for option in question.options):
            logging.info("☑️ Галочек на странице нет, проверить отметки нельзя.")
            return
        wrong = await self._wrong(question, wanted)
        if not wrong:
            logging.info("☑️ Проверил: отметки стоят верно.")
            return
        logging.info("☑️ Отметки не те у: %s — исправляю напрямую.", listed([question.options[i].text for i in wrong]))
        for i in wrong:
            await self._mark_directly(question, question.options[i], i in wanted)
        still_wrong = await self._wrong(question, wanted)
        if still_wrong:
            names = ", ".join(f"«{question.options[i].text}»" for i in still_wrong)
            raise AnswerError("не удалось выставить отметки у: " + names)

    async def _needs_click(self, question: Question, option: Option, is_wanted: bool) -> bool:
        state = (await self._states(question, [option.input_id or option.id]))[0]
        return bool(state) != is_wanted

    async def _wrong(self, question: Question, wanted: set[int]) -> list[int]:
        """Номера вариантов, у которых отметка стоит не так, как нужно."""
        states = await self._states(question, [option.input_id for option in question.options])
        return [i for i, state in enumerate(states) if state is not None and bool(state) != (i in wanted)]

    @staticmethod
    async def _mark_directly(question: Question, option: Option, is_wanted: bool) -> None:
        """Клик не попал (перекрыто, вне экрана) — ставим отметку напрямую."""
        box = element(question.frame, option.input_id)
        try:
            await box.scroll_into_view_if_needed(timeout=2000)
            await (box.check if is_wanted else box.uncheck)(force=True, timeout=3000)
        except Exception as error:
            logging.info("☑️ «%s»: напрямую не вышло: %s", option.text, why(error))


class GridWriter(OptionWriter):
    """Таблица: в каждой строке один столбец."""

    types = (QuestionType.GRID,)

    async def write(self, question: Question, values: list[str]) -> None:
        cells = [self._cell(question, value.strip("«»'\" ")) for value in values]
        rows = len(question.table.rows)
        answered = len({row for row, _ in cells})
        if answered < rows:
            raise AnswerError(f"нужен ответ для КАЖДОЙ строки ({rows}), а дано для {answered}.")
        for row, option_number in cells:
            option = question.options[option_number]
            if option.selected:
                logging.info("☑️ Строка «%s»: «%s» уже выбран.", row, option.text)
                continue
            await self._click(question, option.id, option.text, f"строка «{row}», «{option.text}»")
            if await self._is_unmarked(question, option):
                await self._mark(question, option)

    def _cell(self, question: Question, value: str) -> tuple[str, int]:
        """«строка → столбец» → (строка, номер варианта в этой клетке)."""
        parts = split_pair(value)
        if len(parts) != 2:
            with_colon = re.match(r"^(.+?)\s*:\s*(.+)$", value)
            if not with_colon:
                raise AnswerError(f"«{value}»: пиши пары 'строка → столбец'.")
            parts = [with_colon[1], with_colon[2]]
        rows = list(question.table.rows)
        row = rows[self._index(rows, parts[0].strip("«»'\" "), "строка")]
        columns = list(question.table.rows[row])
        column = columns[self._index(columns, parts[1].strip("«»'\" "), "столбец")]
        return row, question.table.rows[row][column]
