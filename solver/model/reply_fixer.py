"""Подстраховки после ответа модели."""
import logging
import re
from typing import Any

from ..questions import OptionMatcher, Question, QuestionType
from ..run.settings import Settings
from ..session import TestSession
from ..session.numbering import find_by_number
from ..text import _is_nav_text, _norm, _same_answer, clean
from .guess_check import GuessCheck
from .reply import ReplyMemory, allows_only_done, answers_in, memory_of, params_of, with_actions

_NEXT_STEP_RE = re.compile(r"\s*(следующ\w* шаг|далее нужно|теперь нужно)\s*[-—:–]?[^.\n]*\.?", re.I)
_FINISH_MARKERS = ("finish_test", "done", "узнать результат", "завершить тест", "заверш", "final button", "финальн")
_ONE_VALUE = (QuestionType.SINGLE, QuestionType.TEXT, QuestionType.SELECT)


class ReplyFixer:
    """Исправляет ответ модели: пустое действие, ввод и клик мимо answer, догадку вместо поиска и расхождение
    с её же рассуждением в memory."""

    def __init__(self, settings: Settings, session: TestSession) -> None:
        self._session = session
        self._guesses = GuessCheck(settings, session)
        self._last_click_fix: tuple[int, str] | None = None

    def fix(self, output: Any, output_format: type) -> Any:
        """output — разобранный ответ модели. Возвращает его же, исправленный или с другими действиями."""
        actions = getattr(output, "action", None)
        if actions is None:
            return output
        self._shorten_memory(output)
        is_empty = not actions or all(action.model_dump(exclude_none=True) == {} for action in actions)
        if allows_only_done(output_format):
            return self._stop(output, output_format) if is_empty else output
        if is_empty:
            return self._fill_empty(output, output_format)
        output = self._typed_to_answer(output, output_format)
        output = self._clicked_to_answer(output, output_format)
        output = self._drop_stale_answers(output, output_format)
        with_search = self._guesses.search_instead(output, output_format)
        if with_search is not None:
            return with_search
        memory = ReplyMemory(memory_of(output))
        self._fix_answers(output, memory)
        self._fix_click(output, memory)
        return output

    @staticmethod
    def _shorten_memory(output: Any) -> None:
        """Убирает «Следующий шаг — отправить ответ»: это не про вопрос и только занимает место."""
        memory = getattr(output, "memory", None)
        if isinstance(memory, str) and _NEXT_STEP_RE.search(memory):
            try:
                output.memory = _NEXT_STEP_RE.sub("", memory).strip()
            except Exception:
                pass

    # --- пустое действие ---
    def _fill_empty(self, output: Any, output_format: type) -> Any:
        """Бывает, что модель пишет «тест пройден, вызываю done», а список действий пуст. browser-use на этом
        зацикливается до лимита ошибок, поэтому действие подставляет скрипт."""
        if self._session.ready:
            # finish_test сам проверит, не осталось ли вопросов, и откажет, если остались
            action = {"finish_test": {}} if self._session.all_done else {"wait": {"seconds": 2}}
        elif any(marker in memory_of(output).lower() for marker in _FINISH_MARKERS):
            action = {"finish_test": {}}
        else:
            return output
        logging.info("Модель не вернула действие — подставляю %s.", next(iter(action)))
        return with_actions(output, [action], output_format)

    def _stop(self, output: Any, output_format: type) -> Any:
        """Другое действие здесь подставлять нельзя: browser-use его не примет, и шаг закончится ошибкой."""
        logging.info("Последний шаг, а действия от модели нет — останавливаю работу.")
        done = {"text": "Агент остановился, не закончив тест", "success": False}
        return with_actions(output, [{"done": done}], output_format)

    # --- ввод мимо answer ---
    def _typed_to_answer(self, output: Any, output_format: type) -> Any:
        """Модель печатает ответ прямо в поле (input) вместо answer: сайт его засчитает, но мимо проверки
        поиском и мимо отчёта. Если на экране один вопрос с одним полем — превращаем input в answer."""
        if not self._session.ready or len(self._session.shown) != 1:
            return output
        question = self._session.shown[0]
        if question.type is not QuestionType.TEXT or len(question.fields) != 1 or question.key in self._session.book.stuck:
            return output   # answer уже не сработал — печатать напрямую разрешено
        typed = [params_of(action, "input") for action in output.action]
        texts = [params.text.strip() for params in typed if params is not None and (params.text or "").strip()]
        # «напечатать ответ + нажать Далее/Завершить» — тоже сюда: кнопку после ответа нажмёт сам скрипт
        has_other = any(params is None and params_of(action, "click") is None for action, params in zip(output.action, typed))
        if has_other or len(texts) != 1:
            return output
        logging.info("Модель печатает ответ прямо в поле — ставлю его через answer: %s", texts[0])
        return with_actions(output, [{"answer": {"question": 1, "values": texts}}], output_format)

    def _clicked_to_answer(self, output: Any, output_format: type) -> Any:
        """То же с вариантом: модель нажимает на него сама (click), и ответ не попадает ни в проверку, ни в отчёт.
        Только для одного ответа: по одному клику не понять, все ли верные варианты уже выбраны."""
        if not self._session.ready or len(self._session.shown) != 1:
            return output
        question = self._session.shown[0]
        if question.type is not QuestionType.SINGLE or question.key in self._session.book.stuck:
            return output   # answer уже не сработал — нажимать напрямую разрешено
        clicks = [params_of(action, "click") for action in output.action]
        if any(click is None for click in clicks):
            return output
        options = {_norm(text): text for text in question.option_texts if _norm(text)}
        chosen = [options[_norm(click.text)] for click in clicks if _norm(click.text or "") in options]
        # кроме варианта, нажимают только «Далее»: её после ответа нажмёт сам скрипт
        others = [click for click in clicks if _norm(click.text or "") not in options]
        if len(chosen) != 1 or not all(_is_nav_text(click.text or "") for click in others):
            return output
        # расходится с memory — верим memory: там модель рассуждала
        value = options.get(_norm(ReplyMemory(memory_of(output)).answer or ""), chosen[0])
        logging.info("Модель нажимает на вариант сама — ставлю его через answer: %s", value)
        return with_actions(output, [{"answer": {"question": 1, "values": [value]}}], output_format)

    # --- повтор ответа на прошлый вопрос ---
    def _drop_stale_answers(self, output: Any, output_format: type) -> Any:
        """Модель повторяет ответ на прошлый вопрос, а нужный пишет вторым. На первом browser-use остановится,
        и верный пропадёт: убираем тот, которого среди вариантов нет, если на этот же вопрос есть подходящий."""
        answers = [params_of(action, "answer") for action in output.action]
        fits = {self._target(answer) for answer in answers if answer is not None and self._is_option(answer)}
        stale = [answer is not None and self._target(answer) in fits and not self._is_option(answer) for answer in answers]
        if not any(stale):
            return output
        logging.info("Модель повторила ответ на прошлый вопрос — убираю его, остальные оставляю.")
        left = [action.model_dump(exclude_none=True) for action, is_stale in zip(output.action, stale) if not is_stale]
        return with_actions(output, left, output_format)

    def _target(self, answer: Any) -> int | None:
        """Номер в блоке: сама модель часто пишет номер с сайта."""
        return find_by_number(self._session.shown, answer.question, answer.values) if self._session.ready else None

    def _is_option(self, answer: Any) -> bool:
        question = self._session.question(self._target(answer) or 0)
        return (question is not None and question.is_choice and bool(answer.values)
                and OptionMatcher(question.option_texts).closest(answer.values, 0.75) is not None)

    # --- «решил одно — ответил другое» ---
    def _fix_click(self, output: Any, memory: ReplyMemory) -> None:
        """В memory модель пишет «правильно 'Аполлона'», а в click передаёт text='Аполона' (соседний вариант).
        Подменяем text на названный ответ: проверка клика не найдёт совпадения, клик НЕ выполнится,
        и модель получит индекс нужного варианта."""
        declared = memory.answer
        if not declared:
            return
        for action in output.action:
            click = params_of(action, "click")
            if click is None or not getattr(click, "text", None):
                continue
            if _is_nav_text(click.text) or _same_answer(click.text, declared) or not self._may_be_option(click.text):
                continue
            fix = (click.index, _norm(declared))
            if fix == self._last_click_fix:
                continue   # уже поправляли этот клик — модель настаивает, не зацикливаемся
            self._last_click_fix = fix
            logging.info("В memory ответ «%s», а в click — «%s». Клик пойдёт с текстом из memory.", declared, click.text)
            click.text = declared
            return   # правим только клик по варианту, дальше в шаге — кнопки

    def _may_be_option(self, text: str) -> bool:
        """«Сохранить и продолжить» или номер в меню вопросов — не соседний вариант: такой клик не подменяем."""
        questions = self._session.shown if self._session.ready else []
        options = {_norm(option) for question in questions for option in question.option_texts}
        return not options or _norm(text) in options

    def _fix_answers(self, output: Any, memory: ReplyMemory) -> None:
        """То же для answer: в memory «В2: ... ОТВЕТ: 'Аполлона'», а в values — 'Аполона'.
        Для вопросов с одним ответом берём ответ из memory: там модель рассуждала."""
        answers = answers_in(output)
        declared = memory.answers_by_question
        only = memory.answer if len(answers) == 1 and not memory.has_several_questions else None
        for answer in answers:
            right = declared.get(answer.question) or only
            question = self._session.question(answer.question)
            if not right or question is None or len(answer.values) != 1 or question.type not in _ONE_VALUE:
                continue
            if self._is_answer_better(question, answer.values[0], right):
                continue
            logging.info("В memory ответ на В%d «%s», а в answer — «%s». Беру ответ из memory.",
                         answer.question, right, answer.values[0])
            answer.values = [right]

    def _is_answer_better(self, question: Question, given: str, declared: str) -> bool:
        """Верить answer (given), а не memory (declared)."""
        if clean(given).startswith(clean(declared)):
            return True   # то же самое, или в memory ответ обрезан (кавычка, многоточие) — полный вариант вернее
        old = {clean(str(value)) for key, values in self._session.book.answers.items() if key != question.key
               for value in values}
        is_typo = OptionMatcher([declared]).closest([given], 0.75) is not None   # «поднималса» — тот же ответ, а не новый
        if clean(declared) in old and clean(given) not in old and not is_typo:
            logging.info("В memory осталась запись прошлого вопроса («%s») — беру ответ из answer: «%s».", declared, given)
            return True
        if question.type is not QuestionType.SINGLE or not question.options:
            return False
        if any(clean(given) == clean(text) for text in question.option_texts):
            return True   # в answer точный вариант — это окончательный выбор (в memory бывают черновые колебания)
        # в memory ответ не из этого вопроса (остался с прошлого) — верим answer
        return not OptionMatcher(question.option_texts).closest([declared], 0.75)
