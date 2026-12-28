"""Что нашли поисковики: строки выдачи и общий список сайтов без повторов."""
import base64
import re
from dataclasses import dataclass, field
from enum import Enum
from itertools import zip_longest
from urllib.parse import parse_qs, urlparse

# Чужие тесты и разработки: ответы там часто неверные. Показываем с пометкой, но сами эти сайты не читаем
_TESTS_RE = re.compile(r"onlinetestpad|testograd|moretestov|webask|kahoot|quizizz|myquiz|udoba|uchitelya|infourok|"
                       r"(?:^|[.-])tests?[.-]|quiz|vikto", re.I)
_ENGINES_RE = re.compile(r"(?:^|\.)(?:google\.[a-z.]+|yandex\.[a-z]+|ya\.ru|bing\.com|microsoft\.com)$", re.I)
_SECOND_LEVEL = ("com", "co", "org", "net", "edu", "gov", "ac")   # «site.com.ua»: сайт — это три части, а не две


class SourceKind(Enum):
    """Насколько источнику можно верить."""
    SITE = "сайт"
    TESTS = "сайт с чужими тестами, ответы бывают неверные"
    AI = "это ответ ИИ, он тоже ошибается"


@dataclass(frozen=True)
class SearchHit:
    """Одна строка выдачи."""
    site: str
    title: str
    text: str
    link: str = ""
    is_ai: bool = False


@dataclass(frozen=True)
class EngineAnswer:
    """Что ответил один поисковик. trouble — почему выдачи нет."""
    engine: str
    hits: list[SearchHit] = field(default_factory=list)
    trouble: str = ""
    seconds: float = 0.0


@dataclass
class Source:
    """Один сайт или один ответ ИИ. Сколько бы раз сайт ни нашёлся, источник один."""
    site: str
    kind: SourceKind
    title: str
    text: str
    link: str = ""
    engines: list[str] = field(default_factory=list)
    option: str = ""          # вариант, который источник назвал явно; пусто — смотрим по тексту
    was_read: bool = False    # прочитана сама страница, а не только строка выдачи


def real_link(link: str) -> str:
    """Bing прячет адрес сайта внутри своей ссылки: «…&u=a1<адрес в base64>»."""
    packed = parse_qs(urlparse(link).query).get("u", [""])[0] if "bing.com/ck/" in link else ""
    if not packed.startswith("a1"):
        return link
    try:
        return base64.urlsafe_b64decode(packed[2:] + "=" * (-len(packed[2:]) % 4)).decode("utf-8")
    except ValueError:
        return link


def site_name(address: str) -> str:
    """«https://ru.wikipedia.org › wiki» → «wikipedia.org»: разделы одного сайта — один источник."""
    host = (urlparse(address.split()[0]).hostname or "") if address.strip() else ""
    parts = host.split(".")
    is_long = len(parts) > 2 and parts[-2] in _SECOND_LEVEL and len(parts[-1]) == 2
    return ".".join(parts[-3 if is_long else -2:])


class SourceMerger:
    """Складывает выдачи в один список: первые места всех поисковиков, потом вторые и так далее."""

    def merge(self, answers: list[EngineAnswer]) -> list[Source]:
        sources: dict[str, Source] = {}
        for row in zip_longest(*(answer.hits for answer in answers)):
            for answer, hit in zip(answers, row):
                if hit is not None and not _ENGINES_RE.search(hit.site):
                    self._add(sources, answer.engine, hit)
        return list(sources.values())

    @staticmethod
    def _add(sources: dict[str, Source], engine: str, hit: SearchHit) -> None:
        source = sources.get(hit.site)
        if source is None:
            kind = SourceKind.AI if hit.is_ai else SourceKind.TESTS if _TESTS_RE.search(hit.site) else SourceKind.SITE
            sources[hit.site] = Source(hit.site, kind, hit.title, hit.text, hit.link, [engine])
            return
        if engine not in source.engines:
            source.engines.append(engine)
        if hit.text[:60] not in source.text:
            source.text = f"{source.text} … {hit.text}"
        if "google." in site_name(source.link):   # у Google вместо адреса — его собственный переход
            source.link = hit.link or source.link
