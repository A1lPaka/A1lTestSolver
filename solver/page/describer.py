"""Блок «ВОПРОСЫ НА СТРАНИЦЕ»: что модель читает о вопросах и кнопках."""
from dataclasses import dataclass

from ..questions import Question, QuestionRules, QuestionType
from ..run.settings import Settings
from ..solvers import all_solvers
from ..text import short
from .bodies import ALL_BODIES
from .snapshot import PageSnapshot

_MAX_TEXT = 400         # знаков: длиннее — в начале, скорее всего, шапка сайта
_MAX_FULL_TEXT = 2000   # для вопроса, который страница отдала целиком

_BLOCK_TITLE = "=== ВОПРОСЫ НА СТРАНИЦЕ (их нашёл скрипт; отвечай действием answer) ==="

# как вид вопроса объясняем модели
_TYPE_TITLES = {
    QuestionType.SINGLE: "один ответ",
    QuestionType.MULTI: "несколько ответов — перечисли ВСЕ верные",
    QuestionType.TEXT: "ввод ответа",
    QuestionType.SELECT: "выбор из списка",
    QuestionType.GRID: "таблица — в КАЖДОЙ строке выбери один столбец: values=['строка → столбец', ...] для ВСЕХ строк",
    QuestionType.MATCH: "сопоставление — values=['строка → вариант', ...] для ВСЕХ строк",
    QuestionType.ORDER: "порядок — перечисли ВСЕ элементы в правильном порядке",
    QuestionType.PAIRS: "соедини пары — values=['левое → правое', ...] для ВСЕХ элементов слева",
    QuestionType.MATCH_DRAG: "сопоставление перетаскиванием — values=['элемент → место', ...]",
}


class QuestionDescriber:
    """Объясняет модели один вопрос: условие, подсказки скрипта, варианты и форму ответа."""

    def __init__(self, rules: QuestionRules) -> None:
        self._rules = rules
        self._solvers = all_solvers()

    def describe(self, number: int, question: Question, is_literary: bool, is_answer_stuck: bool) -> str:
        """is_literary — тест по произведению; is_answer_stuck — прошлый ответ через answer не встал."""
        body = next(body for body in ALL_BODIES if body.suits(question))
        parts = [self._title(number, question), self._exception_note(question), self._picture_note(question),
                 f"🔗 {question.linked}" if question.linked else "",
                 *(solver.hint(question.text) for solver in self._solvers),
                 self._passages(question, is_literary), self._picture_search(question), body.describe(question)]
        text = "\n   ".join(part for part in parts if part)
        return text + ("\n   ⚠️ " + self._retry_advice(question) if is_answer_stuck else "")

    @staticmethod
    def _title(number: int, question: Question) -> str:
        # у обычного вопроса лишнее стоит в начале (шапка сайта); прочитанный с картинки уже очищен — нужен целиком
        text, limit = question.text, _MAX_TEXT
        if question.full_text and not question.picture.was_read:
            text, limit = question.full_text, _MAX_FULL_TEXT
        elif question.has_numbered_statements:   # само задание стоит перед утверждениями, отрезать его нельзя
            limit = _MAX_FULL_TEXT
        if len(text) > limit and not question.picture.was_read:
            text = "…" + text[-limit:]
        kind = _TYPE_TITLES[question.type]
        if question.required_count:
            kind = f"нужно выбрать РОВНО {question.required_count} варианта(ов)"
        return f"В{number} [{kind}] «{text or '(текст вопроса не найден — смотри страницу)'}»"

    def _exception_note(self, question: Question) -> str:
        if not (question.is_choice and self._rules.asks_exception(question)):
            return ""
        return ("Ищешь ОШИБКУ / ЛИШНЕЕ / ИСКЛЮЧЕНИЕ: проверь каждый вариант по отдельности и выбери тот, что "
                "не подходит. В memory — одна короткая строка: «верно: …; ошибка/лишнее: …». "
                "Не отвечай «все верны» — такой вариант есть.")

    @staticmethod
    def _picture_note(question: Question) -> str:
        """Что делать с картинкой в самом вопросе."""
        picture = question.picture
        if picture.holds_question and picture.is_attached:
            return ("Сам вопрос — НА КАРТИНКЕ (снимок приложен). Сначала перепиши с неё задание и все числа по строкам "
                    "(не потеряй минусы), потом реши по шагам и сверь с вариантами. В интернете не ищи.")
        if picture.holds_question:
            return "Сам вопрос — на картинке, а снимок не получился: вызови screenshot и прочитай его."
        if picture.rebus_answer:
            return (f"На картинке ребус. Google разгадал его по снимку: {picture.rebus_answer}. "
                    "Сам ты ребусы читаешь с ошибками: отвечай так, как разгадал Google.")
        if picture.is_attached and picture.is_subject:
            return ("В вопросе картинка (ребус / схема / рисунок) — она на приложенном снимке. "
                    "Сначала опиши в memory, что на ней, потом отвечай.")
        if picture.is_attached:
            return ("В вопросе есть картинка (на приложенном снимке). Если вопрос про неё (прибор, схема, "
                    "график) — опиши её в memory и отвечай по ней; если это просто иллюстрация — отвечай по сути вопроса.")
        return ""

    @staticmethod
    def _passages(question: Question, is_literary: bool) -> str:
        if not question.passages:
            return ""
        if is_literary:
            intro = ("📖 Отрывки из текста (скрипт подобрал их по словам вопроса — могут быть и НЕ про то). "
                     "Если ответ прямо виден в отрывке — отвечай по нему. Если отрывки не про это или вопрос на смысл "
                     "(тема, идея, почему, приём) — отвечай по своему знанию произведения и школьному разбору, "
                     "НЕ выбирай вариант только потому, что его слов нет в отрывках:")
        else:
            intro = ("📒 Отрывки из конспекта (скрипт подобрал их по словам вопроса — могут быть и НЕ про то). "
                     "Если ответ прямо виден в отрывке — отвечай ПО КОНСПЕКТУ, даже если в интернете или в твоей памяти "
                     "сказано иначе: тест составлен по нему (те же определения, формулировки, даты). "
                     "Если отрывки не про этот вопрос — отвечай как обычно:")
        return intro + "".join(f"\n      «{passage}»" for passage in question.passages)

    @staticmethod
    def _picture_search(question: Question) -> str:
        if not question.picture.search_hint:
            return ""
        return (f"Поиск по этой картинке в Яндексе: {question.picture.search_hint}\n   "
                "(для ребуса это часто прямо подсказывает слово; сверь с вариантами. "
                "Если зашифровано понятие, а варианты — определения, выбери определение этого понятия.)")

    @staticmethod
    def _retry_advice(question: Question) -> str:
        if question.type is QuestionType.ORDER:
            return ("Порядок через answer не встал. Ещё раз передай ВСЕ элементы, скопировав их текст точно; "
                    "если снова не выйдет — двигай элементы по одному (кнопки вверх/вниз через click или drag_and_drop).")
        if question.type is QuestionType.TEXT:
            return ("Прошлый ответ поле не приняло. Дай его через answer в другом виде: просят число — только цифры, без единиц; "
                    "просят номера вариантов — подряд, например 124; просят слово — одно слово в нужной форме.")
        return ("Через answer этот ответ не встал. Поставь его через click: найди вариант в списке "
                "элементов и передай его index и text (точный текст варианта).")


@dataclass
class PageView:
    """Что бригадир знает о странице к моменту описания."""
    snapshot: PageSnapshot
    unanswered: list[Question]
    shown: list[Question]        # какие из них показываем модели на этом шаге
    stuck_keys: set[str]         # вопросы, где answer не сработал
    has_answers: bool            # на какие-то вопросы теста уже ответили
    is_literary: bool


class PageDescriber:
    """Собирает блок для модели: вопросы, сколько их осталось и что делать с кнопками."""

    def __init__(self, questions: QuestionDescriber, settings: Settings) -> None:
        self._questions = questions
        self._settings = settings

    def describe(self, view: PageView) -> str:
        lines = [_BLOCK_TITLE, self._no_questions(view)]
        lines += [self._questions.describe(number, question, view.is_literary, question.key in view.stuck_keys)
                  for number, question in enumerate(view.shown, 1)]
        lines += [self._counts(view), self._next_button(view), self._final_button(view)]
        return "\n".join(line for line in lines if line)

    @staticmethod
    def describe_result() -> str:
        return (_BLOCK_TITLE + "\nНа экране РЕЗУЛЬТАТ теста — тест завершён. Ничего не нажимай (особенно «Пройти ещё раз» / "
                "«Показать ответы»), сразу вызови finish_test.")

    @staticmethod
    def describe_unknown_question(site_number: str) -> str:
        """Счётчик сайта показывает новый вопрос, а скрипт его не распознал."""
        return (_BLOCK_TITLE + f"\nНа экране вопрос {site_number} необычного вида: скрипт его не распознал, ответа ещё НЕТ. "
                "Сделай screenshot и ответь через click / input / drag_and_drop по индексам, потом нажми «Ответить». "
                "НЕ нажимай «Пропустить» и не вызывай finish_test.")

    def _no_questions(self, view: PageView) -> str:
        if not view.unanswered and view.has_answers:
            return ("Новых вопросов пока нет (скрипт подождал и прокрутил страницу). Тест уже идёт — "
                    "НЕ нажимай «Начать» / «Пройти тест». Если на странице разбор ответов и есть кнопка "
                    "перехода дальше (Далее / Продолжить / Следующий вопрос) — нажми её через click, иначе — wait.")
        if not view.snapshot.questions and not view.snapshot.final_buttons:
            return ("Вопросов не найдено. Если это стартовая страница — нажми «Начать» через click. "
                    "Если вопрос есть, но его нет здесь (необычная механика) — click / input / "
                    "select_dropdown / drag_and_drop по индексам"
                    + ("; если не понимаешь страницу — screenshot." if self._settings.screenshot_on_demand else "."))
        return ""

    @staticmethod
    def _counts(view: PageView) -> str:
        lines = []
        hidden = len(view.unanswered) - len(view.shown)
        if hidden > 0:
            lines.append(f"…и ещё неотвеченных вопросов ниже: {hidden} (покажу после ответа на этот блок).")
        done = len(view.snapshot.questions) - len(view.unanswered)
        if done:
            lines.append(f"Уже отвечено на странице: {done} (их не трогай).")
        return "\n".join(lines)

    @staticmethod
    def _next_button(view: PageView) -> str:
        if view.unanswered and view.snapshot.next_buttons:
            return f"Кнопка «{view.snapshot.next_buttons[0].text}» есть — её нажмёт скрипт сам после ответа."
        if not view.unanswered and view.snapshot.active_next_buttons:
            return (f"Вопросов без ответа на экране нет — кнопку «{view.snapshot.active_next_buttons[0].text}» нажми сам "
                    "через click (index и text из списка элементов).")
        return ""

    def _final_button(self, view: PageView) -> str:
        """Финальную кнопку скрипт не нажимает, а только подсказывает, когда её время."""
        if not view.snapshot.final_buttons:
            return ""
        names = ", ".join(f"«{button.text}»" for button in view.snapshot.final_buttons[:2])
        if view.unanswered:
            return f"Финальная кнопка {names}: сначала ответь на все вопросы."
        if view.snapshot.active_next_buttons:
            return (f"Финальная кнопка {names} пока не нужна: тест идёт дальше, "
                    f"сначала «{view.snapshot.active_next_buttons[0].text}».")
        return f"Все вопросы отвечены, видна финальная кнопка {names} — " + self._settings.final_instruction
