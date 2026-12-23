"""Консольный запуск: выбор вкладок, подготовка материалов, работа агента и отчёт."""
import asyncio
import logging
import os
import time

from browser_use.dom.serializer.serializer import DOMTreeSerializer
from browser_use.dom.views import NodeType, SimplifiedNode

from .config import (
    MAX_STEPS, MODEL, PERSONA, PORT, PRESS_FINAL_BUTTON, REF_AUTO, REF_CRAWL_SECONDS, REG_NAME, REG_SCHOOL,
    REPORT_FILE, VISION_ON_DEMAND, _PERSONA_STD,
)
from .driver import DRIVER
from .model import close_browser, create_agent, unload_model
from .report import attach_full_log, build_report, history_add, history_runs, setup_full_log
from .sources import BookFinder, Chrome, ChromeTab, LiteraryWork, NotesReader, PdfReader, TestTitle


def _is_single_visible_char(dom_node) -> bool:
    text = (dom_node.node_value or "").strip()
    return len(text) == 1 and bool(dom_node.snapshot_node) and bool(dom_node.is_visible)


def _patch_single_char_text() -> None:
    """browser-use выбрасывает из списка элементов текст длиной в 1 символ (len > 1,
    в двух местах: при построении дерева и при выводе). Из-за этого варианты ответа
    «8», «9», «А», «Б» приходят модели без надписей, и она кликает наугад.
    Возвращаем такой текст, всё остальное — как в оригинале."""
    original = DOMTreeSerializer.serialize_tree
    if getattr(original, "_single_char_patch", False):
        return

    original_create = DOMTreeSerializer._create_simplified_tree

    def _create_simplified_tree(self, node, depth=0):
        if node.node_type == NodeType.TEXT_NODE and _is_single_visible_char(node):
            return SimplifiedNode(original_node=node, children=[])
        return original_create(self, node, depth)

    DOMTreeSerializer._create_simplified_tree = _create_simplified_tree

    def serialize_tree(node, include_attributes, depth=0):
        on = getattr(node, "original_node", None)
        if (
            on is not None
            and on.node_type == NodeType.TEXT_NODE
            and not getattr(node, "excluded_by_parent", False)
        ):
            if _is_single_visible_char(on) and not getattr(node, "ignored_by_paint_order", False):
                return depth * "\t" + on.node_value.strip()
        return original(node, include_attributes, depth)

    serialize_tree._single_char_patch = True
    DOMTreeSerializer.serialize_tree = staticmethod(serialize_tree)


_patch_single_char_text()

os.environ["ANONYMIZED_TELEMETRY"] = "false"
logging.basicConfig(level=logging.INFO)


def ask_tabs(pages: list[ChromeTab]) -> tuple[int, list[int]] | None:
    """Интерактивный выбор вкладки с тестом и вкладок с материалами."""
    n = len(pages)
    raw = input("\nВведите номер вкладки с тестом (1, 2, 3...) и нажмите Enter: ").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= n):
        print("Неверный номер вкладки. Завершение работы.")
        return None
    test_idx = int(raw)

    extra: list[int] = []
    print("\nДобавьте номера вкладок с конспектами/глоссариями (или нажмите Enter для старта):")
    while True:
        raw = input(f"Номер вкладки с материалом #{len(extra) + 1} (или Enter для старта): ").strip()
        if not raw:
            break
        if not (raw.isdigit() and 1 <= int(raw) <= n):
            print(f"Введите число от 1 до {n}.")
        elif int(raw) == test_idx:
            print("Это вкладка с тестом — её нельзя добавить как материал.")
        elif int(raw) in extra:
            print("Эта вкладка уже добавлена.")
        else:
            extra.append(int(raw))
    return test_idx, extra


def build_task(test_page: ChromeTab, materials: str) -> str:
    final_rule = (
        "нажми её через click (index и text), затем вызови finish_test." if PRESS_FINAL_BUTTON
        else "НЕ нажимай её, а вызови finish_test (у него нет параметров)."
    )
    rules = (
        f"Ты решаешь тест на текущей вкладке «{test_page.title}». Вкладки не переключай.\n"
        "Каждый шаг в конце ты получаешь блок «ВОПРОСЫ НА СТРАНИЦЕ»: скрипт сам находит вопросы, "
        "их тип и варианты (В1, В2, ...).\n"
        "Правила:\n"
        "1. Отвечай действием answer(question=N, values=[...]), где N — номер из блока:\n"
        "   • один ответ: values=['точный текст варианта'];\n"
        "   • несколько ответов: values=['вариант 1', 'вариант 2'] — сразу ВСЕ верные;\n"
        "   • ввод ответа: values=['42'] — только сам ответ (число, слово, фраза), без пояснений; "
        "несколько полей — значения по порядку полей;\n"
        "   • выбор из списка: values=['текст пункта'];\n"
        "   • сопоставление: values=['левое → правое', ...] — пары для ВСЕХ строк;\n"
        "   • порядок: values=[ВСЕ элементы в правильном порядке].\n"
        "   Копируй текст вариантов ТОЧНО, с теми же заглавными буквами (звОнит и звонИт — разные варианты).\n"
        "2. Кнопки «Далее» / «Ответить» нажимает скрипт сам после ответа. Сам нажимай их, только если скрипт "
        "написал, что не смог.\n"
        "3. Если в блоке несколько вопросов — за один шаг дай answer на каждый из них по порядку.\n"
        "4. В memory КОРОТКО для каждого вопроса: «ВN: ПРАВИЛО/ФАКТ: <на чём основан ответ>. ОТВЕТ: '<текст>'». "
        "Сначала вспомни правило или факт, потом выбирай. Пример: "
        "'В1: ФАКТ: вода кипит при 100 °C при нормальном давлении. ОТВЕТ: '100''.\n"
        "5. Тесты бывают любые — от высшей математики до «кто ты из Винкс»:\n"
        "   • задачи и вычисления — решай сам по шагам, расчёт коротко в memory; в поиске не ищи;\n"
        "   • вопросы на знание (факты, даты, термины, правила) — если не можешь уверенно назвать факт или "
        "правило, сначала web_search (суть вопроса + варианты), потом answer по результатам;\n"
        + ("   • вопросы о тебе (тесты-личности, опросы, анкеты: «какой твой любимый…», «что ты выберешь…») — "
           + ("отвечай за СЕБЯ — своей собственной личностью, как если бы у тебя были вкусы и характер. "
              "Правильного ответа нет и поиск не нужен, но выбирай НЕ наугад: подумай, что тебе на самом деле ближе, "
              "и держи характер одинаковым во всех вопросах "
              if _PERSONA_STD else
              f"ты отвечаешь В ОБРАЗЕ персонажа: {PERSONA}. Правильного ответа нет и поиск не нужен, но выбирай "
              "НЕ наугад: подумай, что ответил бы именно этот персонаж, и держи характер одинаковым во всех вопросах ")
           + 
           "(ответы не обязаны быть одинаковыми — «Да» подряд выглядит как бот). В memory: "
           "«ВN: В ОБРАЗЕ: <короткая мысль, можно с юмором>. ОТВЕТ: '<текст>'».\n"
           if PERSONA else
           "   • вопросы о тебе (тесты-личности, опросы: «какой твой любимый…», «что ты выберешь…») — "
           "правильного ответа нет: выбери любой подходящий вариант сразу, без поиска.\n") +
        "6. Кнопку «Начать» и всё, чего нет в блоке вопросов, — через click: передавай index И text элемента "
        "из списка элементов. Если индекс не совпадёт с текстом, клик не выполнится. Если на странице "
        "необычное задание, которого нет в блоке, — "
        + ("screenshot, затем " if VISION_ON_DEMAND else "")
        + "click / input / select_dropdown / drag_and_drop по индексам.\n"
        + (f"   Форму регистрации (имя, фамилия, школа, класс) заполни так: имя — «{REG_NAME}»"
           + (f", школа/класс — «{REG_SCHOOL}»" if REG_SCHOOL else "") + ".\n" if REG_NAME else "")
        +
        "7. Когда скрипт написал, что все вопросы отвечены, и видна финальная кнопка (Завершить / Отправить / "
        "Узнать результат) — " + final_rule + " Если вопросов в блоке нет, но тест не закончен — wait.\n"
        "8. memory пиши по-русски и коротко: одна строка на вопрос, без рассуждений о работе скрипта "
        "и без фраз вроде «Следующий шаг — отправить ответ»."
    )
    if materials and DRIVER.subject.has_whole_notes:
        return (f"{rules}\n\nНиже ВЕСЬ конспект. Если вопрос по его теме, отвечай ПО НЕМУ, даже если в жизни иначе: сначала "
                f"найди в нём нужное место (слова могут быть другими), даты и числа бери оттуда. web_search — только если "
                f"темы вопроса в конспекте действительно нет.\n{materials}")
    if materials:
        return f"{rules}\n\nИспользуй эти материалы для ответов:\n{materials}"
    return rules


async def add_book(ws_url: str, work: LiteraryWork) -> None:
    """Находит текст произведения и кладёт его к конспектам. Не нашёлся — работаем без него."""
    print(f"Ищу текст произведения для справки: {work.query} ...")
    try:
        for book in await asyncio.wait_for(BookFinder(ws_url, work).find(), REF_CRAWL_SECONDS + 60):
            if DRIVER.library.add(book.url, book.text):
                print(f"  📖 взял текст: {book.url} ({len(book.text)} символов)")
            else:
                print(f"  📖 {book.url}: тот же текст уже есть во вкладке-конспекте — не дублирую")
    except Exception as e:
        print(f"  не удалось найти текст ({e}) — продолжаю без него.")
    if not DRIVER.library.sources:
        print("  текст не найден — модель будет отвечать по памяти и поиску.")


async def main():
    log_path = setup_full_log()
    print(f"Полный лог этого запуска: {log_path}")
    print(f"Модель: {MODEL}")
    chrome = Chrome(PORT)
    try:
        chrome.connect()
        pages = chrome.tabs()
    except Exception as e:
        print(f"Ошибка подключения к Chrome (порт {PORT}): {e}")
        return
    if not pages:
        print("Открытых вкладок не найдено.")
        return

    print(f"\nНайдено вкладок: {len(pages)}")
    for idx, p in enumerate(pages, start=1):
        print(f"  {idx}. {p.name}")

    choice = await asyncio.to_thread(ask_tabs, pages)
    if choice is None:
        return
    test_idx, extra_indices = choice
    test_page = pages[test_idx - 1]
    test_url = test_page.url
    print(f"\nТест: {test_page.title}\nСсылка: {test_url}")
    past = history_runs(test_url)
    if past:
        print(f"⚠️  Этот тест уже проходили {len(past)} раз(а):")
        for r in past[-5:]:
            print(f"   {r.get('Дата')} {r.get('Время')} — результат: {r.get('Результат') or 'не записан'}")

    print("\nСчитываю конспекты и активирую вкладку с тестом...")
    try:
        notes = await NotesReader(chrome.ws_url, PdfReader(), DRIVER.library).read([pages[i - 1].id for i in extra_indices])
        materials, DRIVER.subject.has_whole_notes = notes.text, notes.is_whole
    except Exception as e:
        print(f"Не удалось прочитать материалы ({e}), продолжаю без них.")
        materials = ""
    title = TestTitle(test_page.title)
    work = title.work(await chrome.description(test_page))
    DRIVER.subject.topic = title.topic
    DRIVER.subject.is_opinion = title.is_opinion
    if DRIVER.subject.is_opinion:
        print("Это опрос / тест-личность: правильных ответов нет, поиск в интернете не нужен.")
    if PERSONA:
        print("🎭 Режим «в образе»: на вопросы о себе отвечаю " +
              ("своей личностью (без архетипа)" if _PERSONA_STD else f"как {PERSONA}"))
    if work:
        DRIVER.subject.literary = work.name
    if REF_AUTO and work:
        await add_book(chrome.ws_url, work)
    chrome.show(test_page)

    task = build_task(test_page, materials)

    print("Запускаю агента...")
    start_time = time.perf_counter()
    try:
        agent, browser = await create_agent(chrome.ws_url, task, test_page.id)
    except Exception as e:
        print(f"Не удалось подключить агента к вкладке с тестом: {e}")
        return
    attach_full_log()  # browser-use создаёт свои логгеры при запуске агента
    history = None
    try:
        history = await agent.run(max_steps=MAX_STEPS)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nОстановлено пользователем.")
    except Exception as e:
        print(f"\nАгент завершился с ошибкой: {e}")
    finally:
        elapsed = time.perf_counter() - start_time
        history = history or getattr(agent, "history", None)
        short, full = build_report(history, DRIVER.book.log)
        try:
            score = await asyncio.wait_for(DRIVER.result.final_score(), 25)
        except Exception:
            score = ""
        header = (f"Тест: {test_page.title}\nСсылка: {test_url}\n"
                  f"Дата: {time.strftime('%d.%m.%Y %H:%M')}\nРезультат на странице: {score or 'не найден'}\n\n")
        full = header + full
        history_add({"Дата": time.strftime("%d.%m.%Y"), "Время": time.strftime("%H:%M"),
                     "Тест": test_page.title, "Ссылка": test_url, "Результат": score,
                     "Ответов": len(DRIVER.book.log), "Длительность, с": f"{elapsed:.0f}", "Лог": os.path.basename(log_path)})

        print("\n" + "=" * 40)
        print(f"ГОТОВО ЗА {elapsed:.1f} СЕК. ОТВЕТЫ ПО ВОПРОСАМ:")
        print("=" * 40)
        print(short)
        print(f"\nТест: {test_url}\nРезультат на странице: {score or 'не найден'}")

        with open(REPORT_FILE, "w", encoding="utf-8") as f:
            f.write(full)
        print(f"\nОтчёт сохранён в файл {REPORT_FILE}, полный лог — {log_path}")

        await asyncio.to_thread(unload_model)
        try:
            await asyncio.to_thread(
                input, "\nПроверьте ответы во вкладке и нажмите Enter в консоли для завершения..."
            )
        finally:
            await close_browser(browser)
