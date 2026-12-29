"""Тестовые страницы не потерялись: ссылки и картинки существуют, каждая страница есть в списке и в ответах."""
import re
from pathlib import Path

import pytest

from test_google import WHOLE
from test_pages import DONE_PAGES, FILLED_CARDS_PAGES, NO_ANSWERS, NOT_TESTS, PAUSES, QUICK, QUICK_SKIP

PAGES = Path(__file__).resolve().parent / "pages"
NAMES = sorted(path.stem for path in PAGES.glob("[0-9]*.html"))
INDEX = (PAGES / "index.html").read_text(encoding="utf-8")


def test_index_has_every_page_once() -> None:
    """12a_vnutri в списке нет нарочно: это содержимое рамки 12a, отдельно его не открывают."""
    links = re.findall(r'href="(\w+)\.html"', INDEX)
    assert sorted(links) == [name for name in NAMES if name != "12a_vnutri"]


def test_answers_are_written_for_every_page() -> None:
    answers = (PAGES / "ANSWERS.md").read_text(encoding="utf-8")
    assert sorted(re.findall(r"^## .*\(`(\w+)\.html`\)$", answers, re.M)) == [name for name in NAMES if name not in NOT_TESTS]


@pytest.mark.parametrize("name", NAMES)
def test_files_of_page_exist(name: str) -> None:
    page = (PAGES / f"{name}.html").read_text(encoding="utf-8")
    files = re.findall(r"""(?:img/[\w.-]+|(?<=["'])\w+\.html)""", page)
    assert [file for file in files if not (PAGES / file).is_file()] == []


def test_every_picture_is_used() -> None:
    pages = " ".join((PAGES / f"{name}.html").read_text(encoding="utf-8") for name in NAMES)
    assert [path.name for path in (PAGES / "img").iterdir() if f"img/{path.name}" not in pages] == []


def test_lists_have_only_real_pages() -> None:
    memo = PAGES.parent / "MANUAL_CHECK.md"    # личная памятка, в git её нет: у других этого файла не будет
    manual = memo.read_text(encoding="utf-8") if memo.is_file() else ""
    named = {*QUICK, *QUICK_SKIP, *PAUSES, *DONE_PAGES, *FILLED_CARDS_PAGES, *NO_ANSWERS, *NOT_TESTS, *WHOLE,
             *re.findall(r"`(\d\d[a-z]_\w+?)(?:\.html)?`", manual)}
    assert named <= {*NAMES}, "в списках есть страницы, которых уже нет"
