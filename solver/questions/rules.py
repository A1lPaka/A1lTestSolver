"""О чём вопрос: опрос, расчёт, ударение, дата. От этого зависит, искать ответ, считать или думать."""
import re

from ..solvers import CipherSolver, MusicSolver
from .difficulty import QuestionDifficulty
from .question import Question, QuestionType, without_site_number

_PERSONAL_RE = re.compile(
    r"(?<!\w)(ты|тебе|тебя|тобой|твой|твоя|твоё|твое|твои|вы|вам|вас|ваш|ваша|ваше|ваши)(?!\w)"
    r"|любим|предпочита(?:ете|ешь|ю(?!т))|нравится", re.I)
# «Как ты думаешь…», «знаете ли вы…» — так спрашивают и в школьных тестах на знание: это не про вкусы
_KNOW_PHRASE_RE = re.compile(
    r"как\s+(?:ты|вы)\s+(?:думаешь|думаете|считаешь|считаете|полагаешь|полагаете)"
    r"|(?:ты|вы)\s+(?:знаешь|знаете|помнишь|помните)|знаешь\s+ли\s+ты|знаете\s+ли\s+вы"
    r"|(?:ли|бы)\s+(?:ты|вы)\s+(?:узна|определ|назва|ответ|смог|сможе)", re.I)
# форма регистрации / анкета участника: правильного ответа нет — искать в интернете нечего
_REGISTRATION_RE = re.compile(r"регистрац|фамили\w*|\bимя\b|\bваш\s+(?:пол|возраст)|укажите\s+(?:\w+\s+)?(?:возраст|пол|класс)", re.I)
# Фамилию и имя всегда печатают. Если к строке выбирают из списка, «без фамилий и адресов» — просто слова задания
_PERSONAL_LIST_RE = re.compile(r"\bваш\w*\s+(?:пол|возраст|класс)|укажите\s+(?:\w+\s+)?(?:возраст|пол|класс)", re.I)
# «Введите фамилию художника, который написал…», «фамилия автора «Обломова»» — вопрос на знание, а не анкета
_ABOUT_OTHERS_RE = re.compile(r"\b(?:кто|кого|кому|кем|чей|чья|чь[её]|как(?:ой|ая|ое|ие|ого|ую|им)|котор\w+|автор\w*)\b|«", re.I)
_ABOUT_PICTURE_RE = re.compile(r"рисун|картин|изображ|фото|снимк|схем|график|диаграмм|чертеж|чертёж|карте\b|показан|\b(?:кто|что|где) это\b", re.I)
_REBUS_RE = re.compile(r"\bребус|зашифрован\w*\s+(?:\w+\s+)?на\s+(?:картин|рисун|изображ)", re.I)
_SPELLING_RE = re.compile(r"ударени|как правильно|пишется|слитно|раздельно|написани|правописани", re.I)
# Год / дата / век — модель «уверенно» называет разные годы от прогона к прогону: проверяем поиском
_DATE_RE = re.compile(
    r"в как\w* год|как\w* год[ау]?\b|с как\w* год|в как\w* век|как\w* век|когда\s+(был|была|было|были|произош|"
    r"начал|закончил|основан|создан|принят|написан|родил|умер|вышл|вышел|открыт|построен)|\bдат[аеуы]\b", re.I)
# «Найди ошибку / лишнее / исключение»: правильный вариант — тот, которого в выдаче НЕТ (или он написан
# с ошибкой), поэтому подсчёт совпадений с выдачей тут вреден — он указывает на верно написанные слова.
_EXCEPTION_RE = re.compile(r"ошибк|ошибоч|неверн|неправильн|лишн|поправк|исправ|не явля|не относ|не подход|не может|"
                       r"кроме|исключени|не употреб|не пишется|нарушен|недопустим|не соответств|не характерн", re.I)

# Вопросы на понимание и анализ текста: тема, идея, смысл, мотивы героя, средства выразительности.
# Прямого ответа в тексте нет — нужны размышления (и поиск готовых разборов).
_MEANING_RE = re.compile(
    r"\bтем[аеуы]\b|иде[яиюей]\b|смысл|символ|означа|олицетвор|потому что|почему|зачем|по характеру|характер\w*|"
    r"в основе|главн\w* мысл|проблем|отношени\w* автор|автор\w* (использ|прибег|употреб)|жанр|композици|"
    r"средств\w* выразит|при[её]м|троп|эпитет|метафор|сравнени|антитез|гипербол|литот|ирони|сарказм|аллегори|"
    r"синоним|антоним|омоним|фразеолог|инверси|градаци|риторическ|\bявляются\b|использ\w*:?$", re.I)
_TROPE_RE = re.compile(r"эпитет|метафор|сравнени|антитез|гипербол|литот|ирони|аллегори|олицетвор|синоним|антоним|"
                       r"омоним|инверси|градаци|средств\w* выразит|при[её]м|троп", re.I)

# Считается или выводится по правилу, а не ищется: логарифм числа, степень, код, свойства чисел, графы
_COMPUTE_RE = re.compile(
    r"\blog[₀-₉]*\s*\(?\d|\b(?:ln|lg)\s*\(?\d"
    r"|\b[abinxyz]\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?![⁺⁻\w])|\d\s*[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+"
    r"|\b(?:len|print|range|sum|max|min|sorted)\s*\("
    r"|\b(?:числ(?:о|а|у|ом|е|ам|ами|ах)?|чисел)\s+(?:явля\w+\s+)?(?:прост|ч[её]тн|неч[её]тн|дел[ия]тся|кратн)|\bделятся\s+на\s+\d"
    r"|(?:делител|кратн)\w*\s+(?:чисел|числа)\b|\bНО[ДК]\b"
    r"|\bграф\w*\s+(?:с|на|из)\s+\d+\s+вершин", re.I)
# «Параллакс равен 0,05″. Найдите расстояние…» — просят найти величину, а не слово в тексте
# «Сколько минут в 2,5 часах»
_UNITS_RE = re.compile(r"сколько\s+[а-яё]+\s+в\s+(?:одн\w+\s+)?\d+(?:[.,]\d+)?\s*"
                       r"(?:секунд|минут|час|сут|дн|недел|м\b|метр|км|килом|см|сантим|дм|мм|кг|килогр|грамм|тонн|литр|мл)", re.I)
_FIND_VALUE_RE = re.compile(r"\b(?:найдите|рассчитайте|определите)\b", re.I)
_FIND_IN_TEXT_RE = re.compile(r"предложени|\bслов|текст|абзац|\bгод[ауе]?\b|\bвек", re.I)
# число в названии («Dota 2», «Windows 10», «Железный человек 3») — не данные задачи
_NUMBER_IN_NAME_RE = re.compile(
    r"\b([A-Z][a-zA-Z'’]+|[А-ЯЁ][а-яё]+(?:\s+[а-яё]+)?)\s+\d{1,2}\b(?!\s*[-+×x*/:=,.]?\s*\d)"
    r"(?!\s*(?:к|м|мк|М)?(?:Ом|В|А|Вт|Дж|м|г|т|с|мин|ч|л|Н|Па|руб|см|мм|км|кг|раз|шт|°|%)(?![а-яё]))")
_FORMULA_RE = re.compile(r"[\d=+×÷^√∫∑²³]|\b[xyzXYZ]\b|\w\s*\)\s*'|\b(?:ln|lg|log|sin|cos|tg|ctg)\s*\w")
_ARITHMETIC_RE = re.compile(r"\d\s*[-+×x*/:−÷·⋅^=]\s*\d|вычисл|посчита|найдите значени|реши\w*\b|сколько будет", re.I)
_ACTION_WORD_RE = re.compile(
    r"умнож|раздел|подел|сложи|вычт|сократ|переведи|выразите|сколько\s+(стоя|стои|будет|получ|всего|раз)"
    r"|во сколько раз|на сколько", re.I)
_QUANTITY_RE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:к|м|мк|М)?(?:Ом|В|А|Вт|Дж|м|г|т|с|мин|ч|л|Н|Па|см|мм|км|кг|°|%)(?![а-яё])"
    r"|\d+(?:[.,]\d+)?\s*(?:минут|час|секунд|метр|километр|грамм|литр|рубл)")
_ASK_QUANTITY_RE = re.compile(
    r"найди|определи|рассчита|вычисли|чему равн|сколько|какова?\b|каков\b|какое количество|какая сила", re.I)
_NUMBER_OPTION_RE = re.compile(r"[-−]?\d+(?:[.,/]\d+)?\s*(?:[^\W\d_]{1,6}\.?(?:/[^\W\d_]{1,3})?[²³]?|%|°)?")

# «Вставьте артикль: … football match is very interesting» — само предложение в интернете не найти, а правило
# зависит от смысла: поиск тратит 5–15 сек и ничего не меняет, размышления — до минуты (проверено на qwen3.5:9b)
_LANGUAGE_TASK_RE = re.compile(r"артикл|местоимени|предлог|глагол|прилагательн|наречи|союз|пропу(?:ск|щен)|вставьте|"
                               r"раскройте скобки|заполните|дополните|fill in|complete the|choose the", re.I)
_GAP_RE = re.compile(r"…|\.{3}|_{2,}")
_CODE_RE = re.compile(r"[={}<>\\;]|\w\(")


def is_opinion_text(text: str) -> bool:
    """Спрашивают о самом отвечающем (вкусы, характер), а не проверяют знание."""
    return bool(_PERSONAL_RE.search(_KNOW_PHRASE_RE.sub(" ", text)))


def has_numeric_options(question: Question) -> bool:
    """Все варианты — числа (с единицами): «26», «235 см», «5/8», «60 км/ч», «81 см²»."""
    texts = question.option_texts
    return len(texts) >= 2 and all(_NUMBER_OPTION_RE.fullmatch(text.strip()) for text in texts)


def asks_exception(question: Question) -> bool:
    """Просят найти ошибку, лишнее или исключение."""
    return bool(_EXCEPTION_RE.search(question.text))


class QuestionRules:
    """Определяет, о чём вопрос. Сам вопрос не меняет."""

    def __init__(self) -> None:
        self.difficulty = QuestionDifficulty()
        self._music = MusicSolver()
        self._cipher = CipherSolver()

    def is_opinion(self, question: Question) -> bool:
        return is_opinion_text(question.text)

    def asks_about_picture(self, question: Question) -> bool:
        """Без картинки не ответить. Иначе она, скорее всего, просто украшает вопрос."""
        return question.needs_picture or bool(_ABOUT_PICTURE_RE.search(question.text)) or self.is_calculation(question)

    def is_rebus(self, question: Question) -> bool:
        """Ребус на картинке. Слова в вопросе обязательны: по одной картинке его от схемы не отличить."""
        return bool(question.picture.block_id and _REBUS_RE.search(question.text))

    def asks_exception(self, question: Question) -> bool:
        return asks_exception(question)

    def asks_spelling(self, question: Question) -> bool:
        """Ударение или правописание."""
        return bool(_SPELLING_RE.search(question.text))

    def asks_date(self, question: Question) -> bool:
        return bool(_DATE_RE.search(question.text))

    def asks_meaning(self, question: Question) -> bool:
        """Смысл или анализ текста: «Почему Герасим ушёл?», «Тема произведения»."""
        return bool(_MEANING_RE.search(question.text))

    def is_about_tropes(self, question: Question) -> bool:
        """Художественные приёмы: метафора, эпитет."""
        return bool(_TROPE_RE.search(question.text + " " + " ".join(question.option_texts)))

    def is_language_gap(self, question: Question) -> bool:
        """Пропуск в предложении на иностранном языке (не в коде)."""
        text = question.text
        return bool(_LANGUAGE_TASK_RE.search(text) and _GAP_RE.search(text) and not _CODE_RE.search(text)
                    and len(re.findall(r"\b[A-Za-z]{2,}\b", text)) >= 4)

    def is_registration_form(self, question: Question) -> bool:
        if self._is_about_others(question.text):
            return False
        if any(_PERSONAL_LIST_RE.search(label) for label in question.row_labels):
            return True
        labels = [question.text, *(item.label for item in question.fields)]
        # в подписи поля бывает и соседний вопрос: «Напишите фамилию автора романа»
        return any(_REGISTRATION_RE.search(label) and not self._is_about_others(label) for label in labels)

    @staticmethod
    def _is_about_others(text: str) -> bool:
        return bool(_ABOUT_OTHERS_RE.search(text) and not _PERSONAL_RE.search(text))

    def is_calculation(self, question: Question) -> bool:
        """Задача на расчёт или логику — решается, а не ищется."""
        text = without_site_number(question.text.lstrip("…"))
        if self._follows_exact_rule(question, text) or question.has_slider:
            return True
        text = _NUMBER_IN_NAME_RE.sub(r"\1", text)
        return self._is_math_task(question, text) or self._is_word_problem(text)

    def _follows_exact_rule(self, question: Question, text: str) -> bool:
        """Шифр, позиция на доске, логическая формула, ноты, свойства чисел."""
        difficulty = self.difficulty
        if _UNITS_RE.search(text):
            return True
        if (self._cipher.recognizes(text) or self._music.recognizes(text)
                or difficulty.is_board_task(question) or difficulty.is_logic_formula(text)):
            return True
        if (question.type is QuestionType.TEXT and re.search(r"\d", text) and _FIND_VALUE_RE.search(text)
                and not _FIND_IN_TEXT_RE.search(text)):
            return True
        return bool(_COMPUTE_RE.search(text) and (re.search(r"[\d⁰¹²³⁴⁵⁶⁷⁸⁹]", text) or has_numeric_options(question)))

    def _is_math_task(self, question: Question, text: str) -> bool:
        """«Сочетание бутонов», «вектор развития», «функция органа» — математические слова бывают и в обычном
        тексте: задачей считаем, только если есть числа, формулы или ответы — числа."""
        numeric = has_numeric_options(question)
        if (_FORMULA_RE.search(text) or numeric) and self.difficulty.reason(question):
            return True
        # «Сколько см в 2 м 35 см?» → «235 см»: в условии числа, ответы — числа → считать, а не искать
        return bool(_ARITHMETIC_RE.search(text) or (numeric and re.search(r"\d", text)))

    @staticmethod
    def _is_word_problem(text: str) -> bool:
        """Просят что-то сделать с числами, или в условии величины с единицами и просят найти ещё одну."""
        if _ACTION_WORD_RE.search(text) and re.search(r"\d", text):
            return True
        return len(_QUANTITY_RE.findall(text)) >= 2 and bool(_ASK_QUANTITY_RE.search(text))
