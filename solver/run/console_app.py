"""Запуск из консоли: вопросы пользователю и вывод."""
import asyncio
from collections.abc import Sequence
from threading import Thread

from ..events import Event, HumanNeeded
from ..sources import Chrome, ChromeTab
from .event_printer import EventPrinter
from .history import RunHistory
from .run_log import RunLog
from .settings import Settings
from .test_run import TestRun


class ConsoleApp:
    """Спрашивает, какие вкладки взять, и запускает тест. Ход теста печатает EventPrinter."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._log = RunLog(settings)
        self._history = RunHistory(settings.history_file)
        self._chrome = Chrome(settings.port)
        self._printer = EventPrinter()
        self._run: TestRun | None = None

    async def run(self) -> None:
        self._log.start()
        print(f"Полный лог этого запуска: {self._log.path}")
        print(f"Модель: {self._settings.model}")
        tabs = self._find_tabs()
        choice = await asyncio.to_thread(self._ask_tabs, tabs) if tabs else None
        if choice is None:
            return
        test_tab, note_tabs = choice
        self._print_test(test_tab)
        self._run = TestRun(self._settings, self._chrome, self._log, self._history, self._tell)
        await self._run.run(test_tab, note_tabs)
        watching = asyncio.create_task(self._wait_score())
        await asyncio.to_thread(input, "\nПроверьте ответы во вкладке и нажмите Enter в консоли для завершения...")
        if self._run.score_watch is not None:
            self._run.score_watch.stop()
        await asyncio.wait({watching})

    async def _wait_score(self) -> None:
        """Пока консоль открыта, человек может сдать тест: тогда станет известен балл."""
        if self._run.score_watch is not None:
            score = await self._run.score_watch.run()
            if score:
                print(f"\nРезультат на странице: {score}")

    # --- вопрос посреди работы ---
    def _tell(self, event: Event) -> None:
        self._printer.tell(event)
        if isinstance(event, HumanNeeded) and event.choices:   # ввод ждём в стороне: программа тем временем не зависает
            Thread(target=self._ask_choice, args=(event,), daemon=True).start()

    def _ask_choice(self, event: HumanNeeded) -> None:
        names = ", ".join(f"{number} — {choice.value}" for number, choice in enumerate(event.choices, 1))
        while True:
            answer = input(f"{names}. Номер и Enter: ").strip()
            if self._is_number(answer, event.choices):
                self._run.choose(event.choices[int(answer) - 1])
                return

    # --- вкладки ---
    def _find_tabs(self) -> list[ChromeTab]:
        """Открытые вкладки. Пусто — выбирать не из чего, причина уже напечатана."""
        try:
            self._chrome.connect()
            tabs = self._chrome.tabs()
        except Exception as error:
            print(f"Ошибка подключения к Chrome (порт {self._settings.port}): {error}")
            return []
        if not tabs:
            print("Открытых вкладок не найдено.")
            return []
        print(f"\nНайдено вкладок: {len(tabs)}")
        for number, tab in enumerate(tabs, 1):
            print(f"  {number}. {tab.name}")
        return tabs

    def _ask_tabs(self, tabs: list[ChromeTab]) -> tuple[ChromeTab, list[ChromeTab]] | None:
        """Вкладка с тестом и вкладки с конспектами. None — номер неверный."""
        answer = input("\nВведите номер вкладки с тестом (1, 2, 3...) и нажмите Enter: ").strip()
        if not self._is_number(answer, tabs):
            print("Неверный номер вкладки. Завершение работы.")
            return None
        test = int(answer)
        return tabs[test - 1], [tabs[number - 1] for number in self._ask_notes(tabs, test)]

    def _ask_notes(self, tabs: list[ChromeTab], test: int) -> list[int]:
        """Номера вкладок с конспектами, по одному; пустой ответ — хватит."""
        chosen: list[int] = []
        print("\nДобавьте номера вкладок с конспектами/глоссариями (или нажмите Enter для старта):")
        while answer := input(f"Номер вкладки с материалом #{len(chosen) + 1} (или Enter для старта): ").strip():
            if not self._is_number(answer, tabs):
                print(f"Введите число от 1 до {len(tabs)}.")
            elif int(answer) == test:
                print("Это вкладка с тестом — её нельзя добавить как материал.")
            elif int(answer) in chosen:
                print("Эта вкладка уже добавлена.")
            else:
                chosen.append(int(answer))
        return chosen

    @staticmethod
    def _is_number(answer: str, items: Sequence) -> bool:
        return answer.isdigit() and 1 <= int(answer) <= len(items)

    # --- вывод ---
    def _print_test(self, tab: ChromeTab) -> None:
        print(f"\nТест: {tab.title}\nСсылка: {tab.url}")
        past = self._history.runs_of(tab.url)
        if past:
            print(f"⚠️  Этот тест уже проходили {len(past)} раз(а):")
            for run in past[-5:]:
                print(f"   {run.date} {run.time} — результат: {run.score or 'не записан'}")
