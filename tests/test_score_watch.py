"""Ожидание балла после теста: настоящий скрытый Chromium, а «человек» сдаёт тест через своё подключение."""
import asyncio
import socket
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import Page, async_playwright

from solver.page import ResultPlace
from solver.page.question_lines import QuestionLines
from solver.questions import Question
from solver.run import score_watch
from solver.run.score_watch import ScoreWatch
from solver.sources import Chrome

QUESTION = Question.from_page({"type": "text", "text": "Как верно сравнить 5/6 и 4/5?", "fields": [{"id": "f"}]})
# Длинная страница; «Сдать» спрашивает подтверждение. О прокрутке и нажатиях страница рассказывает сама
TEST = """<body style="height:5000px"><p>Как верно сравнить 5/6 и 4/5?</p>
<button onclick="if (confirm('Точно сдать?')) setTimeout(() => {
  document.querySelector('p').textContent = 'Ваш результат: 8 из 10 баллов' }, 300)">Сдать тест</button>
<script>window.touched = []; for (const name of ['scroll', 'click', 'keydown', 'focus'])
  addEventListener(name, () => touched.push(name), true)</script>"""
AROUND = "<h1>Другие тесты</h1><p>Ваш результат: максимум 15 из 15 баллов</p>"


def watch_with(tmp_path: Path, pages: dict[str, str], act: Callable[[Page, ScoreWatch], Any], frame: str = "",
               monkeypatch: pytest.MonkeyPatch | None = None) -> tuple[str, list[str]]:
    """Открывает первую из pages, ждёт балла, а в это время act делает то, что сделал бы человек."""
    for name, html in pages.items():
        (tmp_path / name).write_text(f"<!DOCTYPE html><meta charset='utf-8'>{html}", encoding="utf-8")
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    saved: list[str] = []

    async def run() -> str:
        async with async_playwright() as playwright:
            context = await playwright.chromium.launch_persistent_context(
                tmp_path / "profile", args=[f"--remote-debugging-port={port}", "--host-resolver-rules=MAP * ~NOTFOUND"])
            page = context.pages[0]
            await page.goto((tmp_path / next(iter(pages))).as_uri())
            chrome = Chrome(port)
            await asyncio.to_thread(chrome.connect)
            tab, = await asyncio.to_thread(chrome.tabs)
            lines = QuestionLines()
            lines.remember(QUESTION)
            watch = ScoreWatch(chrome, tab, ResultPlace((tmp_path / frame).as_uri() if frame else "", lines), saved.append)
            waiting = asyncio.create_task(watch.run())
            await asyncio.sleep(1)    # успел подключиться и посмотреть
            await act(page, watch)
            score = await asyncio.wait_for(waiting, 10)
            await context.close()
            return score
    return asyncio.run(run()), saved


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(score_watch, "_LOOK_EVERY", 0.1)
    monkeypatch.setattr(score_watch, "_SETTLE", 0.2)


def test_human_submits_himself(tmp_path: Path) -> None:
    """Пока ждём, страницу никто не трогает. На «Точно сдать?» отвечает человек, а не программа."""
    async def submit(page: Page, watch: ScoreWatch) -> None:
        assert await page.evaluate("[touched, scrollY]") == [[], 0]
        questions = []

        async def answer(dialog: Any) -> None:
            questions.append(dialog.message)
            await asyncio.sleep(0.7)    # человек думает, программа тем временем поглядывает на вкладку
            await dialog.accept()

        page.on("dialog", answer)
        await page.click("button")
        assert questions == ["Точно сдать?"]

    score, saved = watch_with(tmp_path, {"test.html": TEST}, submit)
    assert "8 из 10" in score and saved == [score]


def test_only_frame_with_test_is_read(tmp_path: Path) -> None:
    """Вокруг теста чужие баллы: их за результат не принимаем."""
    async def submit(page: Page, watch: ScoreWatch) -> None:
        page.on("dialog", lambda dialog: dialog.accept())
        await page.frames[1].click("button")

    score, _ = watch_with(tmp_path, {"site.html": AROUND + '<iframe src="test.html"></iframe>', "test.html": TEST}, submit, "test.html")
    assert "8 из 10" in score and "15" not in score


@pytest.mark.parametrize("end", ["попросили", "закрыли вкладку", "вышло время"])
def test_waiting_ends_without_score(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, end: str) -> None:
    async def finish(page: Page, watch: ScoreWatch) -> None:
        if end == "попросили":
            await asyncio.to_thread(watch.stop)
        elif end == "закрыли вкладку":
            await page.context.new_page()    # чтобы Chrome не закрылся вместе с последней вкладкой
            await page.close()

    if end == "вышло время":
        monkeypatch.setattr(score_watch, "_LIMIT", 1.5)
    started = time.perf_counter()
    assert watch_with(tmp_path, {"test.html": TEST}, finish) == ("", []) and time.perf_counter() - started < 15
