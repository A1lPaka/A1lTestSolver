"""Запуск из консоли: вопросы пользователю и вывод."""
import asyncio

from ..sources import Chrome, ChromeTab
from .history import RunHistory
from .report import Report
from .run_log import RunLog
from .settings import Settings
from .test_run import TestRun

_LINE = "=" * 40


class ConsoleApp:
    """Спрашивает, какие вкладки взять, проводит тест и печатает ответы."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._log = RunLog(settings)
        self._history = RunHistory(settings.history_file)
        self._chrome = Chrome(settings.port)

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
        run = TestRun(self._settings, self._chrome, self._log, self._history, test_tab)
        print("\nСчитываю конспекты и активирую вкладку с тестом...")
        await run.prepare(note_tabs)
        print("Запускаю агента...")
        try:
            await run.start()
        except Exception as error:
            print(f"Не удалось подключить агента к вкладке с тестом: {error}")
            return
        self._show_report(await run.solve())
        await self._finish(run)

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
    def _is_number(answer: str, tabs: list[ChromeTab]) -> bool:
        return answer.isdigit() and 1 <= int(answer) <= len(tabs)

    # --- вывод ---
    def _print_test(self, tab: ChromeTab) -> None:
        print(f"\nТест: {tab.title}\nСсылка: {tab.url}")
        past = self._history.runs_of(tab.url)
        if past:
            print(f"⚠️  Этот тест уже проходили {len(past)} раз(а):")
            for run in past[-5:]:
                print(f"   {run.date} {run.time} — результат: {run.score or 'не записан'}")

    def _show_report(self, report: Report) -> None:
        print("\n" + _LINE)
        print(f"ГОТОВО ЗА {report.seconds:.1f} СЕК. ОТВЕТЫ ПО ВОПРОСАМ:")
        print(_LINE)
        print(report.summary)
        print(f"\nТест: {report.tab.url}\nРезультат на странице: {report.shown_score}")
        report.save(self._settings.report_file)
        print(f"\nОтчёт сохранён в файл {self._settings.report_file}, полный лог — {self._log.path}")

    @staticmethod
    async def _finish(run: TestRun) -> None:
        """Сначала освобождаем память, потом ждём человека: он проверяет ответы и сам сдаёт тест."""
        await asyncio.to_thread(run.unload_model)
        try:
            await asyncio.to_thread(input, "\nПроверьте ответы во вкладке и нажмите Enter в консоли для завершения...")
        finally:
            await run.close()
