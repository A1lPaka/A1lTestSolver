"""Подписи к картинкам из поиска по картинке."""
import asyncio

from ..action_log import SEARCH
from ..questions import Question, QuestionRules
from ..run.settings import Settings
from ..sources import ImageLabel, ImageSearch
from .test_page import TestPage

_MAX_FAILS = 2   # столько неудач подряд (обычно капча) — и поиск по картинкам выключается


class PictureLabels:
    """Узнаёт в Яндексе, что на картинке. Ищет только когда это поможет: число поисков за тест ограничено."""

    def __init__(self, tab: TestPage, rules: QuestionRules, search: ImageSearch, settings: Settings) -> None:
        self._tab = tab
        self._search = search
        self._rules = rules
        self._settings = settings
        self._labels: dict[str, str] = {}   # адрес картинки → подпись; пусто — искали и не нашли
        self._searched: set[str] = set()           # вопросы, для картинок которых поиск уже был
        self._searches = 0
        self._fails = 0                            # сколько раз подряд ничего не нашлось

    @property
    def _is_available(self) -> bool:
        return self._settings.image_search and self._fails < _MAX_FAILS and self._tab.browser is not None

    async def label_options(self, number: int, question: Question) -> None:
        """Подписывает варианты-картинки."""
        unlabeled = [option for option in question.options if option.image_url and not option.hint]
        if not unlabeled or not self._is_available or self._rules.is_opinion(question):
            return
        new = [option.image_url for option in unlabeled if option.image_url not in self._labels]
        if new and question.key not in self._searched and self._searches + len(new) <= self._settings.max_image_searches:
            self._searched.add(question.key)
            SEARCH.info("🔍 В%d: ищу по картинкам в Яндексе (%d шт.)…", number, len(new))
            await self._search_all(new)
        found = [option for option in unlabeled if self._labels.get(option.image_url)]
        for option in found:
            option.hint = "Яндекс: " + self._labels[option.image_url]
        if found:
            SEARCH.info("🔍 В%d: подписал %d из %d картинок.", number, len(found), len(unlabeled))

    async def label_question(self, number: int, question: Question) -> None:
        """Подписывает картинку самого вопроса, только когда вопрос про неё (ребус, схема, портрет):
        иллюстрации («пловец», «лыжник») дают в Яндексе шум и сбивают модель."""
        url = question.picture.url
        if question.picture.rebus_answer:
            return   # уже разгадан
        if not (url and question.picture.is_subject and self._is_available
                and self._searches < self._settings.max_image_searches):
            return
        if url not in self._labels:
            SEARCH.info("🔍 В%d: ищу картинку из вопроса в Яндексе…", number)
            self._labels[url] = (await self._find(url)).text
        if self._labels[url]:
            question.picture.search_hint = self._labels[url]

    async def _search_all(self, urls: list[str]) -> None:
        """Ищет несколько картинок одновременно, но не больше image_searches_at_once сразу."""
        slots = asyncio.Semaphore(self._settings.image_searches_at_once)

        async def search_one(url: str) -> None:
            async with slots:
                if self._fails >= _MAX_FAILS:
                    return
                label = await self._find(url)
                self._labels[url] = label.text
                self._fails = 0 if label.text else self._fails + 1
                if label.is_captcha:
                    SEARCH.info("🔍 Яндекс показал капчу — пройдите её один раз на yandex.ru/images.")

        await asyncio.gather(*(search_one(url) for url in dict.fromkeys(urls)))
        if self._fails >= _MAX_FAILS:
            SEARCH.info("🔍 Поиск по картинке не даёт результатов — дальше отвечаю по снимку.")

    async def _find(self, url: str) -> ImageLabel:
        self._searches += 1
        try:
            return await asyncio.wait_for(self._search.find(self._tab.browser, url), self._settings.image_search_timeout)
        except Exception:
            return ImageLabel()
