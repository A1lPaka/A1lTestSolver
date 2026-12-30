"""Ответ модели: что она написала в memory и какие действия выбрала."""
import re
from typing import Any, get_args

# --- memory ---
# апостроф внутри слова (wasn't, O'Brien, д'Артаньян) — не закрывающая кавычка
_QUOTED = r"\s*['«\"“]((?:[^'»\"”\n]|(?<=\w)'(?=\w)){1,200})['»\"”]"
_ANSWER_TAG_RE = re.compile(r"(?<!\w)ответ\s*:" + _QUOTED, re.IGNORECASE)   # не «Подтвердить ответ' ...»
# как модель пишет сама, без «ОТВЕТ:» из правил: «The correct answer is '...'»
_ANSWER_PHRASE_RE = re.compile(
    r"(?:correct\s+(?:answer|option|choice|variant|spelling)\s+is"
    r"|правильн\w*\s+(?:ответ|вариант)\w*\s*(?:[-—:]|это))" + _QUOTED,
    re.IGNORECASE)
_NUMBER_RE = re.compile(r"(?<!\w)[ВB]\s*(\d{1,3})\s*(?:\([^()\n]{1,60}\)\s*)?[:.)]")   # «В2:», «В2 (история):»
# Признаки, что модель выбирает наугад (из настоящих логов: «as a guess», «for now», «placeholder»)
_HESITATION_RE = re.compile(
    r"\bguess|placeholder|for now|not sure|unsure|not certain|no idea|at random|randomly"
    r"|likely candidate|наугад|не уверен|не знаю|предположу|наобум|случайн", re.I)
_TOO_LONG = 1500   # такое длинное рассуждение в memory значит: модель зациклилась и не знает ответа
_QUESTION_RE = re.compile(r"(?<!\w)(?:question|вопрос|В)\s*\d+[^'«\"“]{0,40}['«\"“]([^'»\"”\n]{8,300})['»\"”]", re.I)
_OPTIONS_RE = re.compile(r"(?:options are|варианты:?)\s*(.{0,300}?)(?:\.\s|$)", re.I)
_OPTION_RE = re.compile(r"['«\"“]([^'»\"”\n]{1,60})['»\"”]")


class ReplyMemory:
    """Поле memory: здесь модель рассуждает и называет ответ. По нему видно, что она решила на самом деле."""

    def __init__(self, text: str) -> None:
        self._text = text

    @property
    def answer(self) -> str | None:
        """Последний названный ответ."""
        found = _ANSWER_TAG_RE.findall(self._text) or _ANSWER_PHRASE_RE.findall(self._text)
        return found[-1].strip() if found else None

    @property
    def answers_by_question(self) -> dict[int, str]:
        """{номер вопроса: ответ} из текста вида «В1: ... ОТВЕТ: 'x'. В2: ... ОТВЕТ: 'y'».
        Под одним номером два разных ответа — модель сбилась в номерах, такому номеру верить нельзя."""
        marks = list(_NUMBER_RE.finditer(self._text))
        ends = [mark.start() for mark in marks[1:]] + [len(self._text)]
        named: dict[int, set[str]] = {}
        for mark, end in zip(marks, ends):
            found = _ANSWER_TAG_RE.findall(self._text[mark.end():end])
            if found:
                named.setdefault(int(mark[1]), set()).add(found[-1].strip())
        return {number: answers.pop() for number, answers in named.items() if len(answers) == 1}

    @property
    def has_several_questions(self) -> bool:
        """Рассуждение сразу о нескольких вопросах: по последнему ответу не понять, к какому он."""
        return len(_NUMBER_RE.findall(self._text)) > 1 and len(set(_ANSWER_TAG_RE.findall(self._text))) > 1

    @property
    def is_hesitant(self) -> bool:
        return bool(_HESITATION_RE.search(self._text)) or len(self._text) > _TOO_LONG

    @property
    def search_query(self) -> str | None:
        """Вопрос и варианты, если модель их переписала: «Question 8 ...: 'Отыщите...'. The options are 'a', 'b'»."""
        question = _QUESTION_RE.search(self._text)
        if not question:
            return None
        options = _OPTIONS_RE.search(self._text)
        words = _OPTION_RE.findall(options[1])[:5] if options else []
        return " ".join([question[1].strip(), *words])[:250]


# --- действия ---
def params_of(action: Any, name: str) -> Any:
    """Параметры действия name или None, если это другое действие. В разных версиях browser-use они лежат
    в action.root.click или прямо в action.click."""
    return getattr(getattr(action, "root", action), name, None)


def answers_in(output: Any) -> list[Any]:
    """Параметры всех действий answer этого шага."""
    return [params for action in output.action if (params := params_of(action, "answer")) is not None]


def memory_of(output: Any) -> str:
    return getattr(output, "memory", "") or ""


def allows_only_done(output_format: type) -> bool:
    """Последний шаг: после многих ошибок подряд browser-use принимает от модели только done."""
    action = get_args(output_format.model_fields["action"].annotation)[0]
    return set(action.model_fields) == {"done"}


def with_actions(output: Any, actions: list[dict], output_format: type) -> Any:
    """Тот же ответ модели, но с другими действиями."""
    data = output.model_dump(exclude_none=True)
    data["action"] = actions
    return output_format.model_validate(data)
