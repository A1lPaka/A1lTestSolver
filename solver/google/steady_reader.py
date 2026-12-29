"""Чтение страницы, при котором вопрос остаётся собой."""
import hashlib
import logging
from dataclasses import dataclass

from ..page import PageSnapshot, QuestionReader, TestPage
from ..questions import Question
from ..text import _norm

# О каждом вопросе: адреса картинок в нём и в вариантах и чьи это варианты (метка data-qa-own, см. watch)
_LOOK_JS = """(questions) => questions.map(({block, options}) => {
  const get = id => id && document.querySelector('[data-qa="' + id + '"]');
  const own = options.map(get);
  const addresses = list => list.filter(e => { const r = e.getBoundingClientRect(); return r.width >= 24 && r.height >= 16; })
    .map(e => e.currentSrc || e.src).filter(a => a && !a.startsWith('blob:'));
  const inside = e => e ? [...e.querySelectorAll('img')] : [];
  return {question: addresses(inside(get(block)).filter(p => !own.some(o => o && o.contains(p)))),
          options: addresses(own.flatMap(inside)), owners: own.map(e => e && e.getAttribute('data-qa-own') || '')};
})"""
_SIGN_JS = """([ids, owner]) => ids.forEach(id => {
  const e = document.querySelector('[data-qa="' + id + '"]');
  if (e) e.setAttribute('data-qa-own', owner);
})"""
_SAYS_ANSWERED_JS = "() => /отвеченный ранее вопрос/i.test(document.body.innerText || '')"
_MARK = "|картинки:"
_TAIL = 40   # знаков: по концу текста видно, что вопрос ещё на странице


def picture_mark(question: Question) -> str:
    """Отпечаток картинок вопроса из его ключа. '' — картинок нет."""
    return question.key.partition(_MARK)[2]


@dataclass(frozen=True)
class _Look:
    """Что видно у вопроса кроме текста."""
    pictures: tuple[str, ...] = ()
    option_pictures: tuple[str, ...] = ()
    owners: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Watched:
    """Вопрос, которым уже занимались, каким он был до ответа."""
    question: Question
    look: _Look
    owner: str


class SteadyReader(QuestionReader):
    """Чинит ключи вопросов в двух случаях. Отмеченный вариант на некоторых сайтах выглядит иначе, и остальные
    читаются как новый вопрос: программа спросила бы Google ещё раз и сменила ответ. И наоборот: у двух вопросов
    «Что на рисунке?» текст один, а картинки разные — второй сошёл бы за уже отвеченный."""

    def __init__(self, tab: TestPage) -> None:
        super().__init__(tab)
        self._watched: dict[str, _Watched] = {}   # ключ → вопрос этой страницы
        self._looks: dict[int, _Look] = {}        # id вопроса с последнего взгляда → что у него видно
        self._watched_count = 0

    async def watch(self, question: Question) -> None:
        """Этим вопросом сейчас занимаемся: после ответа его нужно узнать. Варианты помечаем прямо на странице."""
        self._watched_count += 1
        owner = f"w{self._watched_count}"
        self._watched[question.key] = _Watched(question, self._looks.get(id(question), _Look()), owner)
        if question.is_choice:
            await question.frame.evaluate(_SIGN_JS, [[option.id for option in question.options], owner])

    async def read(self) -> PageSnapshot:
        snapshot = await super().read()
        await self._look_closer(snapshot.questions)
        await self._trust_site(snapshot.questions)
        if self._watched and snapshot.questions:
            await self._join_parts(snapshot)
            for watched in self._watched.values():
                self._restore(snapshot, watched)
            # на новой странице прежние вопросы ни при чём
            self._watched = {key: watched for key, watched in self._watched.items() if snapshot.find(key)}
        return snapshot

    async def _look_closer(self, questions: list[Question]) -> None:
        """Запоминает картинки и дописывает к ключам их отпечаток."""
        self._looks = {}
        for question in questions:
            ids = {"block": question.picture.block_id, "options": [option.id for option in question.options]}
            if not ids["block"] and not ids["options"]:
                continue
            try:
                found = (await question.frame.evaluate(_LOOK_JS, [ids]))[0]
            except Exception:
                continue   # страница как раз сменилась
            look = _Look(tuple(found["question"]), tuple(found["options"]), tuple(found["owners"]))
            self._looks[id(question)] = look
            if look.pictures or look.option_pictures:
                question.key += _MARK + hashlib.sha1(repr((look.pictures, look.option_pictures)).encode()).hexdigest()

    @staticmethod
    async def _trust_site(questions: list[Question]) -> None:
        """«Отвеченный ранее вопрос»: сайт сам говорит, что ответ принят, хотя вопрос нарисован заново.
        Когда вопросов на странице несколько, неизвестно, о каком из них речь."""
        if len(questions) != 1:
            return
        try:
            if await questions[0].frame.evaluate(_SAYS_ANSWERED_JS):
                questions[0].is_answered = True
        except Exception:
            pass   # страница как раз сменилась

    # --- варианты помечены: точно известно, чьи они ---
    async def _join_parts(self, snapshot: PageSnapshot) -> None:
        """Из отмеченных вариантов разных вопросов чтение страницы может сложить ещё один, которого нет."""
        by_owner = {watched.owner: watched for watched in self._watched.values()}
        present = {question.key for question in snapshot.questions}
        kept = []
        for question in snapshot.questions:
            owners = set(self._looks.get(id(question), _Look()).owners)
            is_ours = question.is_choice and owners and owners <= by_owner.keys()
            if not is_ours or not all([await self._is_still_here(by_owner[owner], question) for owner in owners]):
                kept.append(question)
                continue
            whole = by_owner[min(owners)].question
            if question.key == whole.key:
                kept.append(question)
            elif len(owners) == 1 and whole.key not in present:
                question.key, question.text = whole.key, whole.text
                present.add(whole.key)
                kept.append(question)
        if len(kept) < len(snapshot.questions):
            logging.info("👁️ Из них настоящих вопросов: %d, остальные — части уже отвеченного.", len(kept))
        snapshot.questions = kept

    async def _is_still_here(self, watched: _Watched, part: Question) -> bool:
        """Сайт мог показать в тех же строках следующий вопрос: тогда метка на них уже ничего не значит."""
        whole = watched.question
        if whole.picture.holds_question or whole.site_number != part.site_number:
            return False
        if watched.look.pictures and self._looks[id(part)].pictures != watched.look.pictures:
            return False
        page_text = await part.frame.evaluate("() => document.body.innerText")
        return _norm(whole.text)[-_TAIL:] in _norm(page_text)

    # --- меток нет: сайт нарисовал варианты заново ---
    def _restore(self, snapshot: PageSnapshot, watched: _Watched) -> None:
        if snapshot.find(watched.question.key) is None:
            rest = next((question for question in snapshot.questions if self._is_rest(question, watched)), None)
            if rest:
                rest.key, rest.text = watched.question.key, watched.question.text

    def _is_rest(self, question: Question, watched: _Watched) -> bool:
        """Тот же вопрос, но без отмеченных вариантов. Они могли прилипнуть к тексту вопроса или заменить его."""
        whole, look = watched.question, self._looks.get(id(question), _Look())
        if not (question.is_choice and whole.is_choice) or question.site_number != whole.site_number:
            return False
        if look.pictures != watched.look.pictures or not set(look.option_pictures) <= set(watched.look.option_pictures):
            return False
        lost = set(whole.option_texts) - set(question.option_texts)
        if not lost or not set(question.option_texts) < set(whole.option_texts):
            return False
        text = _norm(question.text)
        for part in [_norm(whole.text), *sorted(map(_norm, lost), key=len, reverse=True)]:
            text = text.replace(part, " ", 1)
        return not text.strip()
