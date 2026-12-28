"""Вопрос: разбор со страницы, чистка, правила и поиск варианта."""
import pytest

from solver.page.picture_text import question_only
from solver.questions import (
    OptionMatcher, Question, QuestionCleaner, QuestionRules, QuestionType, SearchEvidence, StressQuestion, split_pair,
)


def choice(text: str, *options: str, type_: str = "single") -> Question:
    """Вопрос с вариантами в том виде, в каком его присылает страница."""
    return Question.from_page({"type": type_, "text": text, "options": [{"id": f"o{i}", "text": option}
                                                                      for i, option in enumerate(options)]})


def text_question(text: str) -> Question:
    return Question.from_page({"type": "text", "text": text, "fields": [{"id": "f1", "label": ""}]})


class TestQuestion:
    def test_reads_page_data(self) -> None:
        question = Question.from_page({
            "type": "match", "text": "Столицы", "answered": True, "counter": "3",
            "rows": [{"id": "r1", "sid": "s1", "label": "Франция", "chosen": True,
                      "options": [{"i": 0, "text": "Выберите", "ph": True}, {"i": 1, "text": "Париж", "ph": False}]}]})
        assert question.type is QuestionType.MATCH and question.is_answered and question.site_number == "3"
        assert question.rows[0].select_id == "s1"
        assert [(item.index, item.text) for item in question.rows[0].choices] == [(1, "Париж")]

    def test_key_ignores_timer_and_card_order(self) -> None:
        assert choice("Столица? 12:30", "Рим").make_key() == choice("Столица? 11:05", "Рим").make_key()
        one = Question.from_page({"type": "order", "text": "Порядок", "items": [{"text": "а"}, {"text": "б"}]})
        two = Question.from_page({"type": "order", "text": "Порядок", "items": [{"text": "б"}, {"text": "а"}]})
        assert one.make_key() == two.make_key()

    def test_key_differs_for_other_options(self) -> None:
        assert choice("Столица?", "Рим").make_key() != choice("Столица?", "Париж").make_key()

    def test_text_from_picture_makes_usual_question(self) -> None:
        question = Question.from_page({"type": "text", "text": "Вопрос:", "textimg": True, "qimg": "b1", "fields": []})
        question.use_text_from_picture("Сколько будет 2 + 2?")
        assert question.text == "Сколько будет 2 + 2?"
        assert not question.picture.holds_question and not question.picture.block_id and question.picture.was_read

    def test_only_question_is_taken_from_page_picture(self) -> None:
        page = ("Академия Иван Иванов | Меню Вопрос 1 из 10 | 00:24:41 Вопрос: Чему равен |A|? Тип ответа: Текстовый "
                "Введите ответ: < Предыдущий | Пропустить > ОБУЧЕНИЕ")
        assert question_only(page) == "Чему равен |A|?"
        assert question_only("Сколько будет 2 + 2?") == "Сколько будет 2 + 2?"

    @pytest.mark.parametrize("text, expected", [
        ("Вставьте артикль. … football match was great yesterday.", True),
        ("Вставьте пропущенное слово: Солнце — это …", False),
        ("Заполните пропуск в коде: for item in range(___): print(item)", False),
    ])
    def test_language_gap(self, text: str, expected: bool) -> None:
        assert QuestionRules().is_language_gap(choice(text, "a", "the")) is expected


class TestCleaner:
    @pytest.mark.parametrize("dirty, expected", [
        ("Меню Тесты 12:30 3 из 10 Какая планета самая большая?", "Какая планета самая большая?"),
        ("Прочитайте текст. Задание 4. Найдите лишнее слово в ряду", "Задание 4. Найдите лишнее слово в ряду"),
        ("Кто открыл закон? Автор: Петров", "Кто открыл закон?"),
    ])
    def test_drops_site_text(self, dirty: str, expected: str) -> None:
        assert QuestionCleaner().clean([choice(dirty, "а", "б")])[0].text == expected

    def test_drops_result_screen(self) -> None:
        assert QuestionCleaner().clean([choice("Верных ответов: 7 из 10", "Показать ответы", "Пройти ещё раз")]) == []

    def test_joins_service_field_with_options(self) -> None:
        questions = [text_question("Какие реки есть в Африке?"), choice("Выберите 2 варианта", "Нил", "Конго", "Волга")]
        cleaned = QuestionCleaner().clean(questions)
        assert [(q.text, q.type) for q in cleaned] == [("Какие реки есть в Африке?", QuestionType.SINGLE)]

    def test_required_count_makes_question_multi(self) -> None:
        question = QuestionCleaner().clean([choice("Выберите 2 варианта рек", "Нил", "Конго", "Волга")])[0]
        assert question.type is QuestionType.MULTI and question.required_count == 2

    def test_drops_move_buttons_but_keeps_real_question(self) -> None:
        order = Question.from_page({"type": "order", "text": "Расставьте даты", "items": [{"text": "1"}, {"text": "2"}]})
        buttons, real = choice("Расставьте даты", "Вверх", "Вниз"), choice("Куда направлена сила?", "Вверх", "Вниз")
        assert [q.text for q in QuestionCleaner().clean([order, buttons, real])] == ["Расставьте даты", "Куда направлена сила?"]

    def test_recognizes_table(self) -> None:
        question = QuestionCleaner().clean([choice("Верно ли?", "A: да", "A: нет", "B: да", "B: нет")])[0]
        assert question.type is QuestionType.GRID
        assert question.table.columns == ["да", "нет"] and question.table.rows["B"] == {"да": 2, "нет": 3}


class TestMatcher:
    @pytest.mark.parametrize("wanted, options, index", [
        ("звонИт", ["звОнит", "звонИт"], 1),
        ("«ёлка»", ["Сосна", "Елка"], 1),
        ("M_13", ["M₁₂", "M₁₃"], 1),
        ("Рим", ["Париж", "Рим (Италия)"], 1),
    ])
    def test_finds_option(self, wanted: str, options: list[str], index: int) -> None:
        assert OptionMatcher(options).find(wanted) == (index, None)

    def test_does_not_guess(self) -> None:
        index, error = OptionMatcher(["звОнит", "звонИт"]).find("звонит")
        assert index is None and "нескольким" in error
        index, error = OptionMatcher(["5", "6"]).find("7")
        assert index is None and error == "Вариант «7» не найден. Есть: «5» | «6»"

    def test_typo_is_forgiven_for_cards_only(self) -> None:
        texts = ["Найти производную", "Решить уравнение"]
        assert OptionMatcher(texts, "элемент").find("Найти производная") == (0, None)
        assert OptionMatcher(texts).find("Найти производная")[0] is None

    def test_picture_by_number(self) -> None:
        assert OptionMatcher(["Картинка 1", "Картинка 2"]).find_picture("№2") == (1, None)

    def test_closest(self) -> None:
        matcher = OptionMatcher(["Аполлон", "Гермес"])
        assert matcher.closest(["Аполон"], 0.75) == ["Аполлон"]
        assert matcher.closest(["Аполон", "Зевс"], 0.75) is None

    def test_arrow_is_stronger_than_equals(self) -> None:
        assert split_pair("x = 0 → корень") == ["x = 0", "корень"]


class TestRules:
    rules = QuestionRules()

    @pytest.mark.parametrize("text, expected", [
        ("Сколько будет 12 × 7?", True),
        ("Поезд проехал 120 км за 2 ч. Какова его скорость?", True),
        ("Расшифруйте слово шифром Цезаря со сдвигом 3: ТУЛЕЗХ", True),
        ("13. Кто написал роман «Обломов»?", False),
        ("Кто разработал игру Dota 2?", False),
        ("Что такое вектор развития общества?", False),
    ])
    def test_calculation(self, text: str, expected: bool) -> None:
        assert self.rules.is_calculation(text_question(text)) is expected

    @pytest.mark.parametrize("text, expected", [
        ("Какой твой любимый цвет?", True), ("Как ты думаешь, кто открыл Америку?", False)])
    def test_opinion(self, text: str, expected: bool) -> None:
        assert self.rules.is_opinion(text_question(text)) is expected

    def test_difficulty(self) -> None:
        reason = self.rules.difficulty.reason
        assert reason(text_question("Найдите производную функции")) is not None
        assert reason(text_question("Сколько будет 7 + 5?")) is None

    def test_exception_and_date(self) -> None:
        assert self.rules.asks_exception(text_question("Какое слово лишнее?"))
        assert self.rules.asks_date(text_question("В каком году основан город?"))


class TestSearch:
    question = choice("Как называется столица Австралии?", "Сидней", "Канберра")
    page = "Столица Австралии — Канберра. Канберра стала столицей Австралии. В Австралии столица — город Канберра."

    def test_supported_option(self) -> None:
        evidence = SearchEvidence(self.question)
        assert evidence.is_countable and evidence.supported_option(self.page) == "Канберра"
        assert evidence.supported_option("Столица Австралии — не Сидней, а Канберра.") == ""
        assert evidence.supported_option("Канберра: погода и билеты.") == ""

    def test_votes_are_not_counted_for_errors_and_numbers(self) -> None:
        assert not SearchEvidence(choice("Какое слово лишнее?", "дом", "кот")).is_countable
        assert not SearchEvidence(choice("Сколько лун у планеты?", "2", "5")).is_countable

    def test_has_answer(self) -> None:
        assert SearchEvidence(self.question).has_answer(self.page)
        assert not SearchEvidence(self.question).has_answer("Погода в Австралии жаркая.")

    def test_one_option_does_not_break(self) -> None:
        assert SearchEvidence(choice("Как называется столица Австралии?", "Канберра")).supported_option(self.page) == "Канберра"

    def test_stress(self) -> None:
        stress = StressQuestion(choice("Где верно?", "квАртал", "квартАл"))
        assert stress.is_about_stress and stress.search_query == "ударение в слове квартал"
        assert stress.confirmed_option("Правильно: кварта́л.") == "квартАл"
        assert stress.confirmed_option("Про ударение ничего нет.") is None
