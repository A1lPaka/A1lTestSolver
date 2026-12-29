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
from solver import session as new_agent

PAGES = Path(__file__).resolve().parent / "pages"
QUICK_STEPS = 2
# Страницы и сколько раз посмотреть на них. Самые долгие стоят первыми: так параллельный запуск заканчивается раньше.
QUICK = {"22a_angliyskiy_slozhnyy": 6, "16b_smeshannyy_tyazhelyy": 5, "24a_kartinki": 4} | dict.fromkeys("""
    01a_radio_checkbox 01b_div_varianty 02a_vvod 03a_select 03c_spisok_s_poiskom 06a_korziny_html5 07a_vopros_v_okne
    11c_podgruzka 11d_dalee_posle_otveta 12a_iframe 13a_polzunok 23a_znaniya
""".split(), QUICK_STEPS)
# Здесь быстрая проверка начинает с вопроса 11: карточки, порядок, слова в пропуски, таблица, ползунок, пары.
QUICK_SKIP = {"22a_angliyskiy_slozhnyy": 10}
FULL_STEPS = 60

# Без интернета: поиск по картинкам не должен никуда ходить.
OFFLINE = "--host-resolver-rules=MAP * ~NOTFOUND"
FINAL_BUTTON = re.compile(r"сдать|завершить|закончить|готово\b", re.I)
# Последний вопрос — карточки. Когда все лежат на местах, старый агент переставал видеть вопрос, а новый видит нарочно:
# так он проверяет и поправляет разложенное. Поэтому в самом конце новый пишет на одну строку больше.
FILLED_CARDS_PAGES = ["22a_angliyskiy_slozhnyy"]
FILLED_CARDS_LINE = "\nУже отвечено на странице: 1 (их не трогай)."
# Нарочное отличие: старый агент терял начало длинного вопроса («…конец вопроса»), новый показывает его целиком.
CUT_TITLE = re.compile(r"(В\d+ \[[^\n]*?\] «)…(.+»)")
# Нарочное отличие: реклама всплыла вместе со списком. Старый агент принимал её слова за пункты, новый — нет.
AD_ITEMS = re.compile(r" \| «(?:×|Реклама|Подарок каждому студенту!|ПРОДОЛЖИТЬ)»")
# Здесь «Готово» сдаёт весь тест. Старый агент её нажимал, новый оставляет человеку: остальное одинаково.
DONE_PAGES = ["13a_polzunok", "13e_slovo_v_tekste"]
# Вопросы появляются с задержкой 2,5 с. Без паузы оба агента видят пустую страницу, и проверка ничего не проверяет.
PAUSES = {"12c_zaderzhka": 2700}
# Shadow DOM не видят оба агента, поэтому ответов тут нет: сравнивается только то, что они видят.
NO_ANSWERS = ["12b_shadow_dom"]
# Не тесты: содержимое рамки 12a и конспект.
NOT_TESTS = ["12a_vnutri", "19a_konspekt"]


def _cut_like_old(new: str, old: str) -> str:
    """Режет вопрос нового агента там же, где старый: конец обязан совпасть, а начало — найтись."""
    lines, old_lines = new.split("\n"), old.split("\n")
    for i, (line, old_line) in enumerate(zip(lines, old_lines)):
        cut = CUT_TITLE.fullmatch(old_line)
        if cut and line.startswith(cut[1]) and line.endswith(cut[2]) and len(line) > len(old_line) - 1:
            lines[i] = old_line
    return "\n".join(lines)


async def _play_both(original: ModuleType, name: str, steps: int, skip: int) -> tuple[Playthrough, Playthrough]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=[OFFLINE])
        player = PagePlayer(browser, (PAGES / f"{name}.html").as_uri(), steps, skip, PAUSES.get(name, 0))
        old, script = await player.record(original)
        new = await player.repeat(new_agent, script, len(old.seen))
        await browser.close()
    return old, new


def _check_page(original: ModuleType, name: str, steps: int, skip: int = 0) -> Playthrough:
    old, new = asyncio.run(_play_both(original, name, steps, skip))
    if name in DONE_PAGES and "клик: Готово" in old.actions:
        old.actions.remove("клик: Готово")
        old.seen.pop()   # старый увидел результат, новый — вопросы и финальную кнопку
        assert "видна финальная кнопка «Готово»" in new.seen.pop()
    if name in FILLED_CARDS_PAGES and steps == FULL_STEPS:
        assert FILLED_CARDS_LINE in new.seen[-1], "разложенные карточки больше не видны"
        new.seen[-1] = new.seen[-1].replace(FILLED_CARDS_LINE, "")
    new.seen = [_cut_like_old(text, *old.seen[i:i + 1] or [""]) for i, text in enumerate(new.seen)]
    assert not [text for text in new.seen if AD_ITEMS.search(text)], "слова рекламы попали в варианты"
    old.seen = [AD_ITEMS.sub("", text) for text in old.seen]
    assert new.seen == old.seen, "по-разному увидел страницу"
    assert new.replies == old.replies, "по-разному поставил ответы"
    assert new.pages == old.pages, "после ответов страница выглядит по-разному"
    assert new.actions == old.actions, "по-разному нажимал и заполнял поля"
    assert not [text for text in new.actions if text.startswith("клик") and FINAL_BUTTON.search(text)], "нажата кнопка сдачи теста"
    return old


# Идёт долго, поэтому стоит раньше остальных: начнётся последней — все будут её ждать.
def test_done_button_is_left_to_human(original: ModuleType) -> None:
    _check_page(original, "13a_polzunok", FULL_STEPS)


@pytest.mark.parametrize("name", QUICK)
def test_quick_pages(original: ModuleType, name: str) -> None:
    old = _check_page(original, name, QUICK[name], QUICK_SKIP.get(name, 0))
    assert old.accepted, "ни один ответ не поставлен: проверка ничего не проверила"


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted({path.stem for path in PAGES.glob("[0-9]*.html")} - {*NOT_TESTS}))
def test_all_pages(original: ModuleType, name: str) -> None:
    old = _check_page(original, name, FULL_STEPS)
    assert old.accepted or name in NO_ANSWERS, "ни один ответ не поставлен: проверка ничего не проверила"
