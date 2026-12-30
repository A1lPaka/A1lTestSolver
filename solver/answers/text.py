"""Ответ вводом: текстовые поля и ползунки."""
import logging
import re
from typing import Any

from ..action_log import why
from ..questions import Question, QuestionType
from ..questions.date_value import date_value
from ..questions.question import InputField
from ..text import clean
from .base import AnswerError, AnswerWriter
from .knob import Knob
from .mouse import element

_SET_RANGE_JS = """(e, x) => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    set.call(e, String(x));
    e.dispatchEvent(new Event('input', {bubbles: true}));
    e.dispatchEvent(new Event('change', {bubbles: true}));
}"""


class TextWriter(AnswerWriter):
    """Вписывает значения в поля по порядку."""

    types = (QuestionType.TEXT,)

    async def write(self, question: Question, values: list[str]) -> None:
        fields = question.fields
        if len(fields) == 1:
            values = [", ".join(values)]
        if len(values) != len(fields):
            raise AnswerError(f"полей {len(fields)}, а значений {len(values)} — дай значение для каждого поля по порядку.")
        for number, (field, value) in enumerate(zip(fields, values), 1):
            logging.info("⌨️ %s %d из %d%s: ставлю «%s»", "Ползунок" if field.is_slider else "Поле", number, len(fields),
                         f" («{field.label[:60]}»)" if field.label else "", value)
            box = element(question.frame, field.id)
            if field.is_handmade:
                await Knob(box).move_to(value)
            elif field.is_slider:
                await self._move_slider(box, field, value)
            else:
                await self._fill(box, self._date(field, value) if field.kind else value)

    @staticmethod
    def _date(field: InputField, value: str) -> str:
        try:
            return date_value(field.kind, value)
        except ValueError as error:
            raise AnswerError(str(error)) from None

    async def _fill(self, box: Any, value: str) -> None:
        try:
            await box.fill(value, timeout=3000)
        except Exception as error:
            value = value.replace(",", ".")   # input type=number не принимает запятую
            logging.info("⌨️ Не вписалось: %s. Пробую «%s».", why(error), value)
            await box.fill(value, timeout=3000)
        try:
            await self._leave(box)
        except Exception as error:
            logging.info("⌨️ Не вышел из поля, сайт мог не заметить ввод: %s", why(error))
        written = await self._written(box)
        logging.info("⌨️ В поле теперь «%s».", written)
        if not clean(written) and clean(value):
            if self._is_number_list(value):
                # поле только для цифр молча стирает «1, 2, 4» — номера вариантов пишут туда подряд: «124»
                value = "".join(re.findall(r"\d", value))
                logging.info("⌨️ Поле только для цифр — вписываю номера подряд: «%s».", value)
                await box.fill(value, timeout=3000)
                await self._leave(box)
                written = await box.input_value()
            if not clean(written):
                raise AnswerError(
                    f"поле не приняло «{value}» и осталось пустым: оно только для цифр. Дай одно число; если вопрос "
                    "с вариантами — номера верных вариантов по порядку подряд, без пробелов и запятых, например 124.")
        if clean(written) != clean(value):
            raise AnswerError(f"в поле записалось «{written}» вместо «{value}».")

    @staticmethod
    async def _leave(box: Any) -> None:
        """Сайт узнаёт о вводе, только когда из поля вышли."""
        await box.dispatch_event("change")
        await box.evaluate("e => e.blur()")

    @staticmethod
    async def _written(box: Any) -> str:
        try:
            return await box.input_value()
        except Exception:
            return await box.inner_text()   # самодельное поле: не input, а обычный блок с текстом

    @staticmethod
    def _is_number_list(value: str) -> bool:
        """«1, 2, 4» — список номеров, а «1,5» — дробь."""
        is_digits = re.fullmatch(r"\s*\d(?:\s*[,;. ]\s*\d)+\s*", value)
        return bool(is_digits) and (len(re.findall(r"\d", value)) > 2 or bool(re.search(r"[\s;]", value.strip())))

    @staticmethod
    async def _move_slider(box: Any, field: InputField, value: str) -> None:
        number = re.search(r"-?\d+(?:[.,]\d+)?", value)
        if not number:
            raise AnswerError(f"для ползунка нужно число от {field.min:g} до {field.max:g}, а не «{value}».")
        wanted = min(max(float(number[0].replace(",", ".")), field.min), field.max)
        if await box.evaluate("e => e.matches('input[type=range]')"):
            await box.evaluate(_SET_RANGE_JS, wanted)
            stands = float(await box.input_value())
        else:   # самодельный ползунок: Home, затем стрелка вправо нужное число раз
            await box.click(timeout=3000)
            await box.press("Home")
            for _ in range(min(round((wanted - field.min) / field.step), 300)):
                await box.press("ArrowRight")
            stands = float(await box.get_attribute("aria-valuenow") or "nan")
        logging.info("⌨️ Ползунок стоит на %g.", stands)
        if abs(stands - wanted) > field.step / 2:
            raise AnswerError(f"ползунок встал на {stands:g} вместо {wanted:g}.")
