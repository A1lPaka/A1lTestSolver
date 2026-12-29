"""Агент browser-use, подключённый к вкладке с тестом."""
import logging
from typing import Any

# Нужен browser-use 0.x (проверено на 0.13.14). В 1.0 убран BrowserProfile: pip install "browser-use<1"
from browser_use import Agent, Browser, BrowserProfile
from browser_use.browser.events import SwitchTabEvent

from ..model import AgentActions, QuizModel
from ..session import TestSession
from .settings import Settings

_LOGGED_RESULT = 4000   # знаков: выдача поиска для модели бывает длинной


class QuizAgent:
    """Соединяет модель, её действия и браузер. Шаги («посмотрел — подумал — сделал») крутит browser-use."""

    def __init__(self, settings: Settings, session: TestSession, model: QuizModel) -> None:
        self._settings = settings
        self._session = session
        self._model = model
        self._browser: Browser | None = None
        self._agent: Agent | None = None

    async def connect(self, ws_url: str, tab_id: str, task: str) -> None:
        self._browser = self._create_browser(ws_url)
        # browser-use при подключении берёт ПЕРВУЮ вкладку, а не активную — переключаем явно.
        # Повторный start() внутри agent.run() переподключение пропускает.
        await self._browser.start()
        await self._browser.event_bus.dispatch(SwitchTabEvent(target_id=tab_id))
        # Отдельное подключение Playwright к той же вкладке: распознавание вопросов и ответы
        try:
            await self._session.tab.attach(ws_url, tab_id)
        except Exception as error:
            logging.warning("Распознавание вопросов недоступно (%s) — агент будет отвечать кликами.", error)
            await self._session.tab.close()
        self._agent = self._create_agent(task)

    @staticmethod
    def _create_browser(ws_url: str) -> Browser:
        return Browser(cdp_url=ws_url, browser_profile=BrowserProfile(
            keep_alive=True,                           # не трогать пользовательский Chrome при завершении
            minimum_wait_page_load_time=0.25,
            wait_for_network_idle_page_load_time=0.5,  # даём сайту дорисовать следующий вопрос
            wait_between_actions=0.3,
        ))

    def _create_agent(self, task: str) -> Agent:
        return Agent(
            task=task,
            llm=self._model,
            browser=self._browser,
            use_vision="auto" if self._settings.screenshot_on_demand else False,  # скриншот только по запросу модели
            use_judge=False,
            # Свой Ctrl+C browser-use в Windows убивает программу на месте: ни отчёта, ни выгрузки модели
            enable_signal_handler=False,
            directly_open_url=False,   # ссылка внутри конспекта — не повод открывать её вместо теста
            flash_mode=True,
            # Несколько answer за шаг — для тестов, где все вопросы на одной странице.
            # Безопасно: при ошибке или смене страницы остальные действия шага не выполняются.
            max_actions_per_step=self._settings.max_shown_questions,
            max_history_items=6,
            # Много answer подряд — это и есть тест, а не зацикливание: от такой подсказки модель меняла ответы
            loop_detection_enabled=False,
            max_failures=12,   # по умолчанию 5 неудач подряд — и агент бросает тест
            llm_timeout=self._settings.timeout_thinking + 30,  # общий потолок шага; без размышлений срабатывает timeout
            tools=AgentActions(self._settings, self._session).tools,
        )

    async def run(self) -> None:
        """Решает тест до конца. Не дошёл до конца — будет ошибка: сам browser-use в этом случае просто останавливается."""
        await self._agent.run(max_steps=self._settings.max_steps, on_step_start=self._before_step,
                              on_step_end=self._log_results)
        await self._check_tab()
        if not self._agent.history.is_successful():
            errors = [error for error in self._agent.history.errors() if error]
            reason = f" ({errors[-1].splitlines()[0][:200]})" if errors else ""
            raise RuntimeError(f"агент остановился, не закончив тест{reason}")

    async def _before_step(self, _: Agent) -> None:
        """Здесь можно ждать человека сколько угодно: время шага ещё не пошло."""
        await self._check_tab()
        await self._session.wait_for_human()

    async def _check_tab(self, _: Agent | None = None) -> None:
        """Перед каждым шагом. Если вкладку закрыли, browser-use переходит на другую и стал бы нажимать там."""
        if self._session.tab.is_closed:
            raise RuntimeError("закрыта вкладка с тестом или сам Chrome")

    @staticmethod
    async def _log_results(agent: Agent) -> None:
        """Что скрипт ответил модели на её действия: это она прочитает на следующем шаге."""
        for result in agent.state.last_result or []:
            if result.error:
                logging.info("↩️ Модели: ошибка — %s", result.error[:_LOGGED_RESULT])
            elif result.extracted_content:
                logging.info("↩️ Модели: %s", result.extracted_content[:_LOGGED_RESULT])

    def stop(self) -> None:
        """Не начинать следующий шаг. Текущий прерывает TestRun."""
        if self._agent is not None:
            self._agent.stop()

    @property
    def steps(self) -> Any:
        """Журнал шагов, даже если прогон оборвался."""
        return getattr(self._agent, "history", None)

    async def close(self) -> None:
        """Отключается от Chrome. Сам Chrome остаётся открытым."""
        try:
            await self._session.tab.close()
        except Exception:
            pass
        if self._browser is None:
            return
        try:
            await self._browser.stop()
        except Exception as error:
            logging.warning("Не удалось корректно отключиться от браузера: %s", error)
