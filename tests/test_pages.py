"""Новый агент ведёт себя на тестовых страницах так же, как original/agent.py.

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
from solver import driver as new_driver

PAGES = Path(__file__).resolve().parents[2] / "_selftest" / "variety"
# Самая долгая страница стоит первой: так параллельный запуск заканчивается раньше.
QUICK = """
    04b_pary_kliki 01a_radio_checkbox 01b_div_varianty 02a_vvod 02b_neskolko_poley 02c_propuski 03a_select 03b_svoy_spisok
    03c_spisok_s_poiskom 04a_pary_spiski 04c_pary_drag 05a_poryadok_drag 05b_poryadok_knopki
    06a_korziny_html5 06b_slova_v_propuski 07a_vopros_v_okne 07b_podskazka 10b_otvety_kartinki 11c_podgruzka
    11d_dalee_posle_otveta 12a_iframe 13a_polzunok 13c_tablica 21a_kartinki_matritsy
""".split()
QUICK_STEPS = 2
FULL_STEPS = 60

# Без интернета: поиск по картинкам не должен никуда ходить.
OFFLINE = "--host-resolver-rules=MAP * ~NOTFOUND"
FINAL_BUTTON = re.compile(r"сдать|завершить|закончить", re.I)

pytestmark = pytest.mark.skipif(not PAGES.exists(), reason="нет папки с тестовыми страницами _selftest/variety")


async def _play_both(original: ModuleType, name: str, steps: int) -> tuple[Playthrough, Playthrough]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=[OFFLINE])
        player = PagePlayer(browser, (PAGES / f"{name}.html").as_uri(), steps)
        old, script = await player.record(original)
        new = await player.repeat(new_driver, script, len(old.seen))
        await browser.close()
    return old, new


def _check_page(original: ModuleType, name: str, steps: int) -> Playthrough:
    old, new = asyncio.run(_play_both(original, name, steps))
    assert new.seen == old.seen, "по-разному увидел страницу"
    assert new.replies == old.replies, "по-разному поставил ответы"
    assert new.pages == old.pages, "после ответов страница выглядит по-разному"
    assert new.actions == old.actions, "по-разному нажимал и заполнял поля"
    assert not [text for text in new.actions if text.startswith("клик") and FINAL_BUTTON.search(text)], "нажата кнопка сдачи теста"
    return old


@pytest.mark.parametrize("name", QUICK)
def test_quick_pages(original: ModuleType, name: str) -> None:
    old = _check_page(original, name, QUICK_STEPS)
    assert old.accepted, "ни один ответ не поставлен: проверка ничего не проверила"


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted(path.stem for path in PAGES.glob("[0-9]*.html")))
def test_all_pages(original: ModuleType, name: str) -> None:
    _check_page(original, name, FULL_STEPS)
