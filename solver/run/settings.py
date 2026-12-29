"""Все настройки программы одним объектом."""
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]   # A1lTestSolver: логи, отчёт и журнал лежат здесь, а не в solver/

_OWN_PERSONA = ("standard", "стандарт", "1")


class SolverKind(Enum):
    """Кто отвечает на вопросы."""
    MODEL = "model"     # локальная модель из Ollama
    GOOGLE = "google"   # режим ИИ в поиске Google; Ollama не нужна


@dataclass(frozen=True)
class Settings:
    """Значения по умолчанию — рабочие. Изменить одно: Settings(max_steps=50)."""

    port: int = 9223   # порт управления Chrome
    chrome_profile: Path = Path(r"C:\ChromeBotProfile")   # отдельный профиль Chrome, тот же, что в start_chrome.bat

    solver: SolverKind = SolverKind.MODEL

    # ---------- Модель ----------
    model: str = "qwen3.5:9b"
    # Окно контекста. Страница теста растёт с каждым вопросом: при 16k к концу теста список элементов перестаёт
    # помещаться, и модель «не видит» текст вариантов. Если Ollama начнёт выгружать модель в ОЗУ (сильно
    # медленнее) — уменьшить до 24576.
    context_tokens: int = 32768
    # Размышления: перед ответом модель решает задачу по шагам. Точнее, но шаг дольше (15–60 сек вместо 5–10).
    #   "auto" — скрипт решает сам на каждом шаге: думать на задачах, расчётах, логике и после ошибки;
    #            не думать на навигации («Начать», ожидание), тестах-личностях и простых вопросах
    #   True — думать всегда (медленно), False — никогда (быстро), "low" / "medium" / "high" — уровни gpt-oss
    think: bool | str = "auto"
    # Размышления расходуют тот же лимит, что и ответ: при маленьком лимите модель упирается в него
    # и отдаёт обрезанный JSON. Поэтому на шагах с размышлениями лимит больше.
    reply_tokens_thinking: int = 8192
    reply_tokens: int = 1024
    timeout_thinking: int = 480          # сек на ответ модели на шаге с размышлениями
    timeout: int = 90                    # сек на шаге без размышлений
    logged_thinking_chars: int = 20_000  # сколько последних символов размышлений показывать в логе (0 — не показывать)
    max_steps: int = 500                 # вопрос на знание = 2–3 шага: тест на 100 вопросов ≈ 250–300 шагов

    # Режим «в образе»: на тесты-личности отвечает не наугад, а обдуманно. Пусто — выключен; «standard» — своя
    # личность модели; любой другой текст — образ, который ввёл пользователь («пират на пенсии», «кот», …).
    persona: str = ""
    persona_wait: float = 30.0           # сек: сколько ждать от Google справку о персонаже
    persona_notes_chars: int = 1500      # справка длиннее обрезается: слабая модель теряет в ней главное

    # ---------- Конспекты и тексты произведений ----------
    notes_in_task_chars: int = 2500      # сколько длинного конспекта вклеивать в задание (остальное — отрывками к вопросам)
    whole_notes_chars: int = 16000       # конспекты короче этого модель получает ЦЕЛИКОМ (~8 страниц): ничего не теряется
    find_book: bool = True               # искать текст произведения по названию теста
    library_max_chars: int = 4_000_000   # сколько текста хранить (≈ «Война и мир» целиком; модели идут только отрывки)
    book_seconds: int = 75               # сколько времени собирать роман по главам
    passages_per_question: int = 3
    passage_chars: int = 500

    # Данные для форм регистрации («Фамилия, Имя», «Школа, класс»). Пусто — модель впишет условные.
    registration_name: str = ""
    registration_school: str = ""

    # ---------- Механика тестов ----------
    max_shown_questions: int = 5         # сколько неотвеченных вопросов показывать модели за шаг («всё на одной странице»)
    auto_advance_wait: float = 1.5       # сек: после ответа ждём, не сменится ли вопрос сам; если нет — жмём «Далее»
    next_question_wait: float = 8.0      # сек: сколько ждать, пока сайт дорисует следующий вопрос
    # Финальную кнопку («Завершить» / «Отправить» / «Узнать результат») нажимает человек, когда проверит ответы.
    press_final_button: bool = False
    # Скриншот страницы — только когда модель сама его попросит (необычная механика). Нужна модель с картинками.
    screenshot_on_demand: bool = True

    # ---------- Картинки ----------
    # Варианты-картинки без подписи (портреты, схемы): к шагу прикладывается снимок вопроса с номерами вариантов.
    picture_snapshots: bool = True
    # Такие картинки ещё и подписываются тем, что нашёл Яндекс («Никита Хрущёв»). Только для вопросов на знание.
    image_search: bool = True
    image_search_url: str = "https://yandex.ru/images/search?rpt=imageview&url={url}"
    max_image_searches: int = 30         # картинок за тест
    image_searches_at_once: int = 3
    image_search_timeout: int = 15       # сек на одну картинку

    # ---------- Поиск в интернете ----------
    search_enabled: bool = True
    max_searches: int = 200              # на весь тест (по поиску на каждый вопрос на знание)
    # Проверять поиском КАЖДЫЙ вопрос на знание (кроме расчётов и опросов), даже если модель «уверена»: маленькие
    # модели часто уверенно ошибаются в фактах. Цена — 4–8 сек на вопрос. False — только «опасные» вопросы.
    verify_all_knowledge: bool = True
    # Сначала проверять поиском вопросы, где модель часто уверенно ошибается (ударения, правописание).
    verify_by_search: bool = True
    search_result_chars: int = 3000      # сколько текста из найденного отдаём модели (≈ 1000 токенов)
    search_wait: float = 5.0             # сек: сколько ждать выдачу одного поисковика
    search_late_wait: float = 1.5        # сек: сколько ждать последнего, когда остальные уже ответили
    # Поиск идёт в Chrome пользователя, в фоновых вкладках. Все поисковики спрашиваются одновременно; кто дал капчу или
    # пустую выдачу, тот остальных не задерживает. Текст книги (BookFinder) ищется в них по очереди.
    search_engines: tuple[tuple[str, str, str], ...] = (
        ("Google", "https://www.google.com/search?hl=ru&q={q}", "#search"),
        ("Яндекс", "https://ya.ru/search/?text={q}", "#search-result"),
        ("Bing", "https://www.bing.com/search?setlang=ru&q={q}", "#b_results"),
    )

    # Режим ИИ в поиске Google, запасной источник: только если ни выдачи, ни сами сайты ответа не дали или они спорят.
    ai_mode: bool = True
    ai_mode_wait: float = 12.0           # сек: сколько ждать дописанный ответ (обычно хватает 1–3)
    ai_question_chars: int = 1500        # более длинный вопрос обрезается с начала

    # ---------- Решатель «Google ИИ-поиск» ----------
    google_wait: float = 45.0            # сек: сколько ждать ответ. Дольше, чем ai_mode_wait: другого источника здесь нет
    google_long_wait: float = 90.0       # сек: а если он уже начал отвечать и ещё думает — столько. Дальше зовём человека, но за чатом следим
    google_question_chars: int = 4000    # более длинный вопрос обрезается с начала
    google_message_chars: int = 5000     # такими частями посылаем конспект: сообщение на 7000 знаков Google не принял
    google_chat_notes_chars: int = 100_000  # проверено: на таком объёме Google ничего не забыл; конспект до этой длины посылаем в чат целиком, более длинный — отрывками
    google_notes_chars: int = 3500       # сколько знаков отрывков из длинного конспекта добавлять к вопросу
    google_passages: int = 7             # и сколько самих отрывков
    human_answer_pause: float = 5.0      # сек: столько ответ человека должен простоять без изменений

    # ---------- Файлы ----------
    report_file: Path = PROJECT_DIR / "report.txt"            # отчёт о последнем прогоне
    log_dir: Path = PROJECT_DIR / "logs"                      # полный лог каждого запуска
    history_file: Path = PROJECT_DIR / "tests_history.csv"    # журнал всех прогонов, открывается в Excel
    is_debug_log: bool = False                                # писать в лог и самые мелкие подробности

    @classmethod
    def from_environment(cls) -> "Settings":
        """Настройки для запуска: модель и образ можно задать снаружи (так делает start_agent.bat)."""
        return cls(model=os.environ.get("AGENT_MODEL", "").strip() or cls.model,
                   persona=os.environ.get("AGENT_PERSONA", "").strip(),
                   is_debug_log=bool(os.environ.get("TESTOBOT_DEBUG")))

    @property
    def needs_book_text(self) -> bool:
        """Скачивать ли текст произведения. Google знает книги сам, ему хватает названия."""
        return self.find_book and self.solver is SolverKind.MODEL

    @property
    def think_mode(self) -> bool | str:
        """Режим размышлений с учётом модели: gpt-oss не умеет «без размышлений», у неё есть только уровень."""
        if self.model.startswith("gpt-oss") and self.think in ("auto", True, False):
            return "medium"
        return self.think

    @property
    def has_own_persona(self) -> bool:
        """Модель отвечает на вопросы о себе своей личностью, а не в чужом образе."""
        return self.persona.lower() in _OWN_PERSONA

    @property
    def needs_persona_notes(self) -> bool:
        """Спрашивать ли Google о персонаже. Решателю Google справка не нужна: он знает персонажа сам."""
        return bool(self.persona) and not self.has_own_persona and self.ai_mode and self.solver is SolverKind.MODEL

    @property
    def final_instruction(self) -> str:
        """Что модели делать, когда видна финальная кнопка."""
        if self.press_final_button:
            return "нажми её через click, затем вызови finish_test."
        return "НЕ нажимай её, вызови finish_test."
