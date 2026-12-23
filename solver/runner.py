"""Консольный запуск: выбор вкладок, подготовка материалов, работа агента и отчёт."""
import asyncio
import logging
import os
import re
import time

from browser_use.dom.serializer.serializer import DOMTreeSerializer
from browser_use.dom.views import NodeType, SimplifiedNode
from playwright.async_api import async_playwright

from .browser import activate_tab, get_tabs_info
from .config import (
    MAX_MATERIALS_CHARS, MAX_STEPS, MODEL, PERSONA, PORT, PRESS_FINAL_BUTTON, REF_AUTO, REF_CRAWL_SECONDS,
    REG_NAME, REG_SCHOOL, REPORT_FILE, VISION_ON_DEMAND, WHOLE_NOTES_CHARS, _PERSONA_STD,
)
from .driver import DRIVER
from .model import close_browser, create_agent, unload_model
from .notes import (
    REF, _read_embedded_pdf, _read_pdf_tab, _tab_name, fetch_reference, page_description, ref_query_from_title,
    test_topic,
)
from .questions import is_opinion_test
from .report import attach_full_log, build_report, history_add, history_runs, setup_full_log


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


_TEXT_JS = "() => (document.body ? document.body.innerText : '')"


async def extract_materials(ws_url: str, target_ids: list[str]) -> str:
    """Читает текст вкладок (включая iframe), сопоставляя их по targetId, а не по порядку."""
    if not target_ids:
        return ""

    texts: dict[str, tuple[str, str]] = {}
    pdfs: set[str] = set()   # о пустых PDF предупреждение уже напечатано при чтении
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(ws_url)
        try:
            wanted = set(target_ids)
            for ctx in browser.contexts:
                for page in ctx.pages:
                    session = await ctx.new_cdp_session(page)
                    try:
                        info = await session.send("Target.getTargetInfo")
                    finally:
                        await session.detach()
                    tid = info["targetInfo"]["targetId"]
                    if tid not in wanted:
                        continue

                    pdf = await _read_pdf_tab(ctx, page)
                    if pdf is None:
                        pdf = await _read_embedded_pdf(page)   # без меню и подвала сайта
                    if pdf is not None:
                        texts[tid] = (_tab_name(await page.title(), page.url), pdf)
                        pdfs.add(tid)
                        continue
                    parts = []
                    for frame in page.frames:  # главный фрейм идёт первым
                        try:
                            t = (await frame.evaluate(_TEXT_JS)).strip()
                        except Exception:
                            continue
                        if t:
                            parts.append(t)
                    texts[tid] = (await page.title(), "\n".join(parts))
        finally:
            await browser.close()  # для connect_over_cdp это только отключение, Chrome не закрывается

    # Делим общий лимит поровну между найденными вкладками
    found = [tid for tid in target_ids if tid in texts]
    if not found:
        return ""
    for tid in found:
        if tid not in pdfs and len(texts[tid][1].strip()) < 300:
            print(f"  ⚠️ «{texts[tid][0]}»: текста во вкладке почти нет, как конспект она не поможет.")
    found = [tid for tid in found if texts[tid][1].strip()]
    if not found:
        return ""
    for tid in found:   # целиком — в справочный текст: к вопросам пойдут подходящие отрывки
        REF.add(texts[tid][0], texts[tid][1])
    total = sum(len(" ".join(texts[tid][1].split())) for tid in found)
    DRIVER.subject.has_whole_notes = total <= WHOLE_NOTES_CHARS
    if DRIVER.subject.has_whole_notes:
        print(f"  📒 Конспект короткий ({total} симв.) — модель получит его целиком.")
    per_tab = WHOLE_NOTES_CHARS if DRIVER.subject.has_whole_notes else MAX_MATERIALS_CHARS // len(found)
    blocks = []
    for tid in found:
        title, text = texts[tid]
        text = " ".join(text.split())  # схлопываем пробелы/переносы — экономия токенов
        if len(text) > per_tab:
            cut = text.rfind(" ", 0, per_tab)
            text = text[: cut if cut > 0 else per_tab] + " …"
        blocks.append(f"--- МАТЕРИАЛ ({title}) ---\n{text}")
    return "\n\n".join(blocks)


def ask_tabs(pages: list[dict]) -> tuple[int, list[int]] | None:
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


def build_task(test_page: dict, materials: str) -> str:
    final_rule = (
        "нажми её через click (index и text), затем вызови finish_test." if PRESS_FINAL_BUTTON
        else "НЕ нажимай её, а вызови finish_test (у него нет параметров)."
    )
    rules = (
        f"Ты решаешь тест на текущей вкладке «{test_page.get('title', '')}». Вкладки не переключай.\n"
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


async def main():
    log_path = setup_full_log()
    print(f"Полный лог этого запуска: {log_path}")
    print(f"Модель: {MODEL}")
    try:
        ws_url, pages = get_tabs_info(PORT)
    except Exception as e:
        print(f"Ошибка подключения к Chrome (порт {PORT}): {e}")
        return
    if not pages:
        print("Открытых вкладок не найдено.")
        return

    print(f"\nНайдено вкладок: {len(pages)}")
    for idx, p in enumerate(pages, start=1):
        print(f"  {idx}. {_tab_name(p.get('title') or '', p.get('url') or '')}")

    choice = await asyncio.to_thread(ask_tabs, pages)
    if choice is None:
        return
    test_idx, extra_indices = choice
    test_page = pages[test_idx - 1]
    test_url = test_page.get("url", "")
    print(f"\nТест: {test_page.get('title', '')}\nСсылка: {test_url}")
    past = history_runs(test_url)
    if past:
        print(f"⚠️  Этот тест уже проходили {len(past)} раз(а):")
        for r in past[-5:]:
            print(f"   {r.get('Дата')} {r.get('Время')} — результат: {r.get('Результат') or 'не записан'}")

    print("\nСчитываю конспекты и активирую вкладку с тестом...")
    try:
        materials = await extract_materials(ws_url, [pages[i - 1]["id"] for i in extra_indices])
    except Exception as e:
        print(f"Не удалось прочитать материалы ({e}), продолжаю без них.")
        materials = ""
    lit = ref_query_from_title(test_page.get("title", ""), await page_description(ws_url, test_page["id"]))
    DRIVER.subject.topic = test_topic(test_page.get("title", ""))
    DRIVER.subject.is_opinion = is_opinion_test(test_page.get("title", ""))
    if DRIVER.subject.is_opinion:
        print("Это опрос / тест-личность: правильных ответов нет, поиск в интернете не нужен.")
    if PERSONA:
        print("🎭 Режим «в образе»: на вопросы о себе отвечаю " +
              ("своей личностью (без архетипа)" if _PERSONA_STD else f"как {PERSONA}"))
    if lit:
        DRIVER.subject.literary = lit.replace("читать полный текст", "").strip()
    if REF_AUTO and (q := lit):
        print(f"Ищу текст произведения для справки: {q} ...")
        try:
            words = re.findall(r"[А-Яа-яЁё]{4,}", q.replace("читать полный текст", ""))
            for url, text in await asyncio.wait_for(fetch_reference(ws_url, q, words), REF_CRAWL_SECONDS + 60):
                if REF.add(url, text):
                    print(f"  📖 взял текст: {url} ({len(text)} символов)")
                else:
                    print(f"  📖 {url}: тот же текст уже есть во вкладке-конспекте — не дублирую")
        except Exception as e:
            print(f"  не удалось найти текст ({e}) — продолжаю без него.")
        if not REF.sources:
            print("  текст не найден — модель будет отвечать по памяти и поиску.")
    activate_tab(test_page["id"])

    task = build_task(test_page, materials)

    print("Запускаю агента...")
    start_time = time.perf_counter()
    try:
        agent, browser = await create_agent(ws_url, task, test_page["id"])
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
        header = (f"Тест: {test_page.get('title', '')}\nСсылка: {test_url}\n"
                  f"Дата: {time.strftime('%d.%m.%Y %H:%M')}\nРезультат на странице: {score or 'не найден'}\n\n")
        full = header + full
        history_add({"Дата": time.strftime("%d.%m.%Y"), "Время": time.strftime("%H:%M"),
                     "Тест": test_page.get("title", ""), "Ссылка": test_url, "Результат": score,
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
