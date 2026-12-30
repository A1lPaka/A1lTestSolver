"""Программа ведёт себя на тестовых страницах так же, как её прошлая версия из ветки main.

Быстрый набор: по странице на каждый вид вопроса, несколько первых вопросов.
Полный набор: все страницы до конца, python -m pytest -m slow
"""
import asyncio
import re
from pathlib import Path
from types import ModuleType

import pytest
from playwright.async_api import async_playwright

from page_player import PagePlayer, Playthrough
import solver

PAGES = Path(__file__).resolve().parent / "pages"
QUICK_STEPS = 2
# Страницы и сколько раз посмотреть на них. Самые долгие стоят первыми: так параллельный запуск заканчивается раньше.
QUICK = {"22a_angliyskiy_slozhnyy": 6, "16b_smeshannyy_tyazhelyy": 5, "24a_kartinki": 4} | dict.fromkeys("""
    01a_radio_checkbox 01b_div_varianty 03a_select 03c_spisok_s_poiskom 06a_korziny_html5
    11c_podgruzka 11d_dalee_posle_otveta 12a_iframe 23a_znaniya
""".split(), QUICK_STEPS)
# Здесь быстрая проверка начинает с вопроса 11: карточки, порядок, слова в пропуски, таблица, ползунок, пары.
QUICK_SKIP = {"22a_angliyskiy_slozhnyy": 10}
FULL_STEPS = 60

# Без интернета: поиск по картинкам не должен никуда ходить.
OFFLINE = "--host-resolver-rules=MAP * ~NOTFOUND"
FINAL_BUTTON = re.compile(r"сдать|завершить|закончить|готово\b", re.I)
# Вопросы (12c, 11c) и реклама поверх страницы (16b) появляются не сразу. Без паузы версии заставали страницу в разном виде.
PAUSES = {"12c_zaderzhka": 2700, "11c_podgruzka": 1000, "16b_smeshannyy_tyazhelyy": 1500}
# Здесь поведение изменено нарочно: меню вопросов, вкладки, скрытая часть страницы, склеенные поля, самодельный ползунок,
# нажатый вариант не пропадает из списка, «Узнать, кто я» не нажимается.
# Новое проверяет test_live_pages.py. Когда правки попадут в main, список надо очистить: сравнивать снова будет с чем.
CHANGED = ["02a_vvod", "07a_vopros_v_okne", "11a_vkladki", "11e_vernutsya", "12b_shadow_dom", "13a_polzunok",
           "13b_shkala", "13e_slovo_v_tekste", "15a_lichnost"]
# Не тесты: содержимое рамки 12a и конспект.
NOT_TESTS = ["12a_vnutri", "19a_konspekt"]


async def _play_both(previous: ModuleType, name: str, steps: int, skip: int) -> tuple[Playthrough, Playthrough]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=[OFFLINE])
        player = PagePlayer(browser, (PAGES / f"{name}.html").as_uri(), steps, skip, PAUSES.get(name, 0))
        old, script = await player.record(previous)
        new = await player.repeat(solver, script, len(old.seen))
        await browser.close()
    return old, new


def _check_page(previous: ModuleType, name: str, steps: int, skip: int = 0) -> Playthrough:
    old, new = asyncio.run(_play_both(previous, name, steps, skip))
    assert new.seen == old.seen, "по-разному увидел страницу"
    assert new.replies == old.replies, "по-разному поставил ответы"
    assert new.pages == old.pages, "после ответов страница выглядит по-разному"
    for play in (old, new):   # реклама всплывает по таймеру: в какой миг её закрыли, не важно
        play.actions = [action for action in play.actions if action != "клик: ×"]
    assert new.actions == old.actions, "по-разному нажимал и заполнял поля"
    assert not [text for text in new.actions if text.startswith("клик") and FINAL_BUTTON.search(text)], "нажата кнопка сдачи теста"
    return old


@pytest.mark.parametrize("name", QUICK)
def test_quick_pages(previous: ModuleType, name: str) -> None:
    old = _check_page(previous, name, QUICK[name], QUICK_SKIP.get(name, 0))
    assert old.accepted, "ни один ответ не поставлен: проверка ничего не проверила"


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted({path.stem for path in PAGES.glob("[0-9]*.html")} - {*NOT_TESTS, *CHANGED}))
def test_all_pages(previous: ModuleType, name: str) -> None:
    old = _check_page(previous, name, FULL_STEPS)
    assert old.accepted, "ни один ответ не поставлен: проверка ничего не проверила"
