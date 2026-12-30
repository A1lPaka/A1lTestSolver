"""Самодельный ползунок: «ручку» двигаем мышью, а число читаем с самой страницы."""
import logging
import re
from typing import Any

from .base import AnswerError

_NUMBER_RE = re.compile(r"[-−–]?\d+(?:[.,]\d+)?")
_MAX_MOVES = 12
# Что показывает ползунок: подписи на полоске и рядом с ней. Какая из них меняется, та и есть значение.
_READ_JS = """e => {
  const bar = e.parentElement, box = bar.parentElement;
  return [e.getAttribute('aria-valuenow'), e.getAttribute('aria-valuetext'), ...[...box.querySelectorAll('*')]
    .filter(n => !n.childElementCount && !n.matches('style,script')).map(n => n.value || n.textContent)].map(t => (t || '').trim());
}"""
_BAR_JS = "e => { const b = e.parentElement; b.scrollIntoView({block: 'center', behavior: 'instant'}); return b.getBoundingClientRect().width; }"


class Knob:
    """Края узнаёт, сдвинув ручку до упора влево и вправо, потом ставит её на нужное число."""

    def __init__(self, handle: Any) -> None:
        self._handle = handle
        self._place = -1   # какая по счёту подпись показывает значение

    async def move_to(self, value: str) -> None:
        number = _NUMBER_RE.search(value)
        if not number:
            raise AnswerError(f"для ползунка нужно одно число, а не «{value}».")
        wanted = self._number(number[0])
        low, high = await self._find_ends()
        logging.info("⌨️ Ползунок ходит от %g до %g.", low, high)
        if not min(low, high) <= wanted <= max(low, high):
            raise AnswerError(f"ползунок ходит от {low:g} до {high:g}, а не до «{value}».")
        share = (wanted - low) / (high - low)
        for _ in range(_MAX_MOVES):
            stands = await self._put(share)
            if abs(stands - wanted) < 1e-6:
                logging.info("⌨️ Ползунок стоит на %g.", stands)
                return
            share = min(1.0, max(0.0, share + (wanted - stands) / (high - low) * 0.7))
        raise AnswerError(f"ползунок встал на {stands:g} вместо {wanted:g}: возможно, шаг у него крупнее.")

    async def _find_ends(self) -> tuple[float, float]:
        await self._drag(0)
        left = await self._handle.evaluate(_READ_JS)
        await self._drag(1)
        right = await self._handle.evaluate(_READ_JS)
        for place, (first, last) in enumerate(zip(left, right)):
            if first != last and _NUMBER_RE.search(first) and _NUMBER_RE.search(last):
                self._place = place
                return self._read(first), self._read(last)
        raise AnswerError("ползунок не показывает число, проверить его нельзя.")

    async def _put(self, share: float) -> float:
        await self._drag(share)
        return self._read((await self._handle.evaluate(_READ_JS))[self._place])

    async def _drag(self, share: float) -> None:
        """Тащит ручку на долю share длины полоски. За край уходим с запасом: сайт сам остановит её на краю."""
        width = await self._handle.evaluate(_BAR_JS)
        bar = self._handle.locator("xpath=..")
        box, knob = await bar.bounding_box(), await self._handle.bounding_box()
        if not box or not knob:
            raise AnswerError("ползунок пропал со страницы.")
        extra = 20 if share in (0, 1) else 0
        x = box["x"] + width * share + (extra if share == 1 else -extra)
        mouse = self._handle.page.mouse
        await mouse.move(knob["x"] + knob["width"] / 2, knob["y"] + knob["height"] / 2)
        await mouse.down()
        await mouse.move(x, box["y"] + box["height"] / 2, steps=8)
        await mouse.up()

    @classmethod
    def _read(cls, text: str) -> float:
        found = _NUMBER_RE.search(text)
        if not found:
            raise AnswerError("ползунок перестал показывать число.")
        return cls._number(found[0])

    @staticmethod
    def _number(text: str) -> float:
        return float(re.sub("[−–]", "-", text).replace(",", "."))
