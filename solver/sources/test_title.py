"""Что понятно о тесте из заголовка его вкладки."""
import html
import re
from dataclasses import dataclass

from ..text import _norm_ru

# Весь тест — опрос / тест-личность (по заголовку): правильных ответов нет ни в одном вопросе
_OPINION_RE = re.compile(
    r"тест\w*\s+на\s+(?:\w+\s+)?(?:взгляд|характер|личност|темперамент|тип\b|типаж|совместим|интроверт|экстраверт|"
    r"самооценк|стресс|тревожн|лидерств|профорие|профессию)|кто\s+ты|какой\s+ты|какая\s+ты|кем\s+ты|"
    r"тест[- ]личност|психологическ\w*\s+тест|\bопрос\b|анкет|"
    r"психотип|(?:тип|портрет|склад|черт)\w*\s+(?:твоей\s+|вашей\s+)?личност|соционик|акцентуац", re.I)
_GENRE_RE = re.compile(r"(сказк|\bсказ[ау]?\b|\bсказов|рассказ|повест|роман|произведени|стихотворени|поэм|басн|пьес|новелл|"
                      r"книг|балл?ад|былин|легенд|очерк|комеди|трагеди|драм)", re.I)
_SITE_NAME_RE = re.compile(
    r"learning (?:management )?system|\blms\b|moodle|система (?:дистанционного )?обучения|учебный портал", re.I)
_JUNK_RE = re.compile(
    r"\b(онлайн|пройти|бесплатно|ответами?|ответы|с ответами|результат\w*|тест\w*|викторин\w*|квиз\w*|"
    r"проверочн\w*|контрольн\w*|работ\w*|итогов\w*|по теме|по предмету|для|по|на|из|и|класс\w*|\d+|"
    # оценки и призывы из заголовков: «Сложный тест…», «Пройдите суперсложные тесты», «Проверь свои знания»
    r"(?:супер)?сложн\w*|легк\w*|прост\w*|интересн\w*|увлекательн\w*|лучш\w*|нов\w*|крут\w*|"
    r"пройд\w*|провер\w*|узна\w*|знани\w*|насколько|хорошо|свои|ли|как|вы|ты|уровн\w*|высок\w*|"
    r"вопрос\w*|сайт\w*|online|test\w*|quiz\w*|pad|"
    # учебная обёртка: «Зачёт по лекциям 3–5», «Итоговая работа, урок 7», «Экзамен, модуль 2»
    r"зач[её]т\w*|экзамен\w*|лекци\w*|урок\w*|заняти\w*|модул\w*|раздел\w*|глав[аы]|параграф\w*|"
    r"семинар\w*|курс\w*|промежуточн\w*|аттестаци\w*|срез\w*|самостоятельн\w*)\b", re.I)
# Слова, которые сами по себе темы не называют: «Большой», «Обо всём понемногу», «Разминка перед».
# Выбрасываем, только если кроме них ничего нет: «Большой взрыв» — тема, «Большой» — нет.
_EMPTY_WORD_RE = re.compile(
    r"больш\w*|маленьк\w*|мини|обо|вс[её]м?|всего|понемногу|разн\w*|общ\w*|смешанн\w*|перед|разминк\w*|"
    r"испытани\w*|задани\w*|коротк\w*|быстр\w*|вариант\w*|попытк\w*|част[ьи]|минут\w*|начать|внимательно|читай", re.I)
_WORK_NAME_RE = re.compile(r"[«\"'“„]([^»\"'”“]{3,80})[»\"'”“]")
# автор в любом виде: «Толстой Л. Н.», «Л.Н.Толстой», «Л. Н. Толстой», «А.С. Пушкина»
_NAME_THEN_INITIALS_RE = re.compile(r"([А-ЯЁ][а-яё]{2,})\s+[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.)?")
_INITIALS_THEN_NAME_RE = re.compile(r"(?<![А-Яа-яЁё])[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.\s*)?([А-ЯЁ][а-яё]{2,})")
_NAME_CHARS = 150
_CASE_ENDINGS = {"ова": "ов", "ева": "ев", "ина": "ин", "ого": "ой", "его": "ий"}   # «Бажова» → «Бажов»


@dataclass(frozen=True)
class LiteraryWork:
    """Произведение, по которому составлен тест."""
    title: str
    author: str = ""

    @property
    def name(self) -> str:
        return f"{self.author} {self.title}".strip()

    @property
    def query(self) -> str:
        """Запрос для поиска полного текста."""
        return f"{self.name} читать полный текст"

    @property
    def key_stems(self) -> list[str]:
        """Начала слов, по которым видно, что страница про это произведение."""
        return [word.lower()[:5] for word in re.findall(r"[А-Яа-яЁё]{4,}", self.name)]

    def is_in(self, text: str) -> bool:
        """Скачанный текст — это то произведение: его название встречается целиком (не одно слово из него)."""
        title = _norm_ru(self.title)
        text = _norm_ru(text[:400000])
        if title in text:
            return True
        words = title.split()   # «Серебряное копытце» ↔ «серебряного копытца»: по основам слов подряд
        if len(words) < 2:
            return False
        stems = r"\w*\s+".join(re.escape(word[:max(3, len(word) - 2)]) for word in words)
        return bool(re.search(rf"\b{stems}\w*", text))


class TestTitle:
    """Разбирает заголовок вкладки: тема, произведение, опрос ли это."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    def __init__(self, text: str) -> None:
        self._raw = text
        self._text = html.unescape(text)

    @property
    def is_opinion(self) -> bool:
        """Весь тест — опрос или тест-личность."""
        return bool(_OPINION_RE.search(self._raw))

    @property
    def topic(self) -> str:
        """«Тест по химии: оксиды - Онлайн тест | Online Test Pad» → «химии оксиды»."""
        if _SITE_NAME_RE.search(self._text):
            return ""   # «MOSAP Learning System» — название сайта, а не тема
        text = re.split(r"\s[-|—–]\s|\s\|\s", self._text)[0]                # без «- Онлайн тест | Сайт»
        text = re.sub(r"[«»\"'“”:;,.!?()]", " ", text)
        text = _JUNK_RE.sub(" ", text)
        words = [word for word in text.split() if len(word) >= 3 and re.search(r"[^\W\d_]", word)][:6]
        if all(_EMPTY_WORD_RE.fullmatch(word) for word in words):
            return ""   # в запросе такое название только мешает
        return " ".join(words)

    @property
    def name(self) -> str:
        """Название целиком, без сайта. '' — темы в нём нет («Разминка перед экзаменом»)."""
        name = re.split(r"\s\|\s|\s[-–—]\s+(?:Пройти|Online|Онлайн|онлайн|WebAsk|Яндекс)", self._text)[0]
        return " ".join(name.split())[:_NAME_CHARS] if self.topic else ""

    def work(self, description: str = "") -> LiteraryWork | None:
        """«Тест по сказке 'Городок в табакерке', Одоевский В. Ф. - Пройти онлайн тест | Online Test Pad»
        → «Городок в табакерке», Одоевский. description — описание страницы: автор бывает только там."""
        text = re.split(r"\s+[-–—|]\s+(Пройти|Online|Онлайн|онлайн|Тест\b|WebAsk|Яндекс)", self._text)[0]
        title = _WORK_NAME_RE.search(text)
        if not title:
            return None
        author = _NAME_THEN_INITIALS_RE.search(text) or _INITIALS_THEN_NAME_RE.search(text)
        if not author and not _GENRE_RE.search(text):
            return None   # «Тест "Кто ты из Винкс"» — ни жанра, ни автора: не произведение
        if not author:   # «Тест по сказу П.П. Бажова 'Серебряное копытце'…» — автор в описании страницы
            description = html.unescape(description)
            author = _INITIALS_THEN_NAME_RE.search(description) or _NAME_THEN_INITIALS_RE.search(description)
        return LiteraryWork(title[1].strip(), self._base_form(author[1]) if author else "")

    @staticmethod
    def _base_form(author: str) -> str:
        return re.sub(r"(ова|ева|ина|ого|его)$", lambda ending: _CASE_ENDINGS[ending[1]], author)
