"""Счётчик вопросов на странице."""
from ..page_js import _PROGRESS_JS
from .test_page import TestPage


class ProgressCounter:
    """Помнит самый дальний «Вопрос 7 из 10»: на карточке разбора счётчика «Чертёж 1/5» может уже не быть."""

    def __init__(self, tab: TestPage) -> None:
        self._tab = tab
        self._furthest: tuple[int, int] | None = None   # (номер вопроса, сколько всего)

    async def update(self) -> tuple[int, int] | None:
        """Смотрит на страницу и возвращает самый дальний счётчик за весь тест."""
        seen = [tuple(found) for found in await self._tab.run_everywhere(_PROGRESS_JS) if found]
        if self._furthest:
            seen.append(self._furthest)
        # на странице бывает несколько счётчиков: главный тот, где вопросов больше
        self._furthest = max(seen, key=lambda counter: (counter[1], counter[0]), default=None)
        return self._furthest
