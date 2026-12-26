"""Чтение страницы, при котором вопрос остаётся собой."""
import hashlib
from dataclasses import dataclass

from ..page import PageSnapshot, QuestionReader, TestPage
from ..questions import Question
from ..text import _norm

# Адреса картинок каждого вопроса: в самом вопросе и в вариантах
_ADDRESSES_JS = """(questions) => questions.map(({block, options}) => {
  const get = id => id && document.querySelector('[data-qa="' + id + '"]');
  const own = options.map(get).filter(Boolean);
  const addresses = list => list.filter(e => { const r = e.getBoundingClientRect(); return r.width >= 24 && r.height >= 16; })
    .map(e => e.currentSrc || e.src).filter(a => a && !a.startsWith('blob:'));
  const inside = e => e ? [...e.querySelectorAll('img')] : [];
  return {question: addresses(inside(get(block)).filter(p => !own.some(o => o.contains(p)))), options: addresses(own.flatMap(inside))};
})"""
_MARK = "|картинки:"


def picture_mark(question: Question) -> str:
    """Отпечаток картинок вопроса из его ключа. '' — картинок нет."""
    return question.key.partition(_MARK)[2]


@dataclass(frozen=True)
class _Pictures:
    question: tuple[str, ...] = ()
    options: tuple[str, ...] = ()


class SteadyReader(QuestionReader):
    """Чинит ключи вопросов в двух случаях. Отмеченный вариант на некоторых сайтах выглядит иначе, и остальные
    читаются как новый вопрос: программа спросила бы Google ещё раз и сменила ответ. И наоборот: у двух вопросов
    «Что на рисунке?» текст один, а картинки разные — второй сошёл бы за уже отвеченный."""

    def __init__(self, tab: TestPage) -> None:
        super().__init__(tab)
        self._current: Question | None = None
        self._current_pictures = _Pictures()
        self._pictures: dict[str, _Pictures] = {}   # ключ вопроса с последнего взгляда → его картинки

    def watch(self, question: Question) -> None:
        """Этим вопросом сейчас занимаемся: после ответа его нужно узнать."""
        self._current = question
        self._current_pictures = self._pictures.get(question.key, _Pictures())

    async def read(self) -> PageSnapshot:
        snapshot = await super().read()
        await self._mark_pictures(snapshot.questions)
        for question in snapshot.questions:
            if self._current and snapshot.find(self._current.key) is None and self._is_rest(question):
                question.key, question.text = self._current.key, self._current.text
        return snapshot

    async def _mark_pictures(self, questions: list[Question]) -> None:
        """Дописывает к ключам отпечаток картинок."""
        self._pictures = {}
        for question in questions:
            ids = {"block": question.picture.block_id, "options": [option.id for option in question.options]}
            if not ids["block"] and not ids["options"]:
                continue
            try:
                found = (await question.frame.evaluate(_ADDRESSES_JS, [ids]))[0]
            except Exception:
                continue   # страница как раз сменилась
            pictures = _Pictures(tuple(found["question"]), tuple(found["options"]))
            if pictures != _Pictures():
                question.key += _MARK + hashlib.sha1(repr(pictures).encode()).hexdigest()
            self._pictures[question.key] = pictures

    def _is_rest(self, question: Question) -> bool:
        """Текущий вопрос, но без отмеченных вариантов. Они могли прилипнуть к тексту вопроса или заменить его."""
        whole, pictures = self._current, self._pictures.get(question.key, _Pictures())
        if not (question.is_choice and whole.is_choice) or question.site_number != whole.site_number:
            return False
        if pictures.question != self._current_pictures.question or not set(pictures.options) <= set(self._current_pictures.options):
            return False
        lost = set(whole.option_texts) - set(question.option_texts)
        if not lost or not set(question.option_texts) < set(whole.option_texts):
            return False
        text = _norm(question.text)
        for part in [_norm(whole.text), *sorted(map(_norm, lost), key=len, reverse=True)]:
            text = text.replace(part, " ", 1)
        return not text.strip()
