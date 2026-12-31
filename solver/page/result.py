"""Страница результата: как её узнать и какой на ней балл."""
import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from ..page_js import _DEEP_ALLTEXT_JS, _DEEP_TEXT_JS, _TEST_AREA_JS
from ..page_phrases import RESULT_PAGE_RE, SCORE_RE
from .question_lines import QuestionLines
from .shadow import real_frame
from .test_page import TestPage

# «5/5», отзыв и под ним кнопка «Пройти ещё раз»
_BARE_SCORE_RE = re.compile(r"^\s*(\d{1,3})\s*/\s*(\d{1,3})\s*\n[^\0]{0,800}?\n\s*пройти (?:тест )?ещ[её] раз", re.I | re.M)
_COUNTING_RE = re.compile(r"(?:ид[её]т|выполняется)\s+(?:подсч[её]т|обработк|проверк)\w*\s+(?:результат|ответ)", re.I)
_QUESTION_SCORE_RE = re.compile(r"балл\w*\s*:?\s*(\d+(?:[.,]\d+)?)\s*из\s*(\d+(?:[.,]\d+)?)", re.I)
_TABLE_RE = re.compile(r"(?:набрано|количество)\s+баллов[^\d]{0,40}?(\d+(?:[.,]\d+)?)\D{0,30}?"
                       r"максимальн[^\d]{0,50}?(\d+(?:[.,]\d+)?)", re.I)
_TABLE_PERCENT_RE = re.compile(r"процент\w*[^\d]{0,30}?(\d{1,3}(?:[.,]\d{1,2})?)", re.I)
_SCORE_NEARBY_RE = re.compile(r"результат|правильн|верн|набрал|балл|ответил|итог|score", re.I)
_VERDICT_RE = re.compile(r"(?:^|[.!?:»]\s)\s*(?:ваш[аеи]?|тво[йяеи]|вы|ты)[^\S\n]+(?:[а-яё\-]+[^\S\n]+){0,2}?[—:–-]\s*([^\n.!?|]{2,80})", re.I | re.M)
# «Средний балл 6 из 10», «Чаще всего набирают 40%» — это о других людях
_OTHERS_RE = re.compile(r"средн|част(?:о|ый|ая|ое|ые)\b|чаще|популярн|друг(?:их|ие)\b|участник|пользовател|люд(?:и|ей)\b|большинств|проходи|прошли|рекорд|лучше,? чем", re.I)
_RATIO_RE = re.compile(r"(\d+)\s*(?:из|/)\s*(\d+)")
_PERCENT_RE = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%")
_NOT_VERDICT_RE = re.compile(r"имя|ответ|ошибк|email|почт|телефон|возраст|класс", re.I)
_RESULT_TITLE_RE = re.compile(r"(?:ваш|твой)?\s*результат\s*:?", re.I)
_NOT_RESULT_NAME_RE = re.compile(r"\d|показать|пройти|ответ|результат", re.I)


def _one_line(text: str) -> str:
    return " ".join(text.split())


class ScoreText:
    """Находит итог теста в тексте страницы: баллы, проценты или вывод теста-личности."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._question_scores = _QUESTION_SCORE_RE.findall(text)   # разбор: «Баллов: 1 из 1», «Баллов: 0 из 1»

    def find(self) -> str:
        """Итог одной строкой или '', если это не страница результата."""
        if not RESULT_PAGE_RE.search(self._text) and len(self._question_scores) < 2:
            return ""
        table = self._from_table()
        if table:
            return table
        bare = _BARE_SCORE_RE.search(self._text)
        if bare:   # раньше процентов: в статье над тестом бывает «только 5% проходит без ошибок»
            return f"{bare[1]} из {bare[2]}"
        scores = self._scores()
        if scores:
            return ", ".join(self._agreeing(scores)[:3])
        if re.search(r"результат", self._text, re.I) or RESULT_PAGE_RE.search(self._text):
            return self._verdict() or self._titled_result()
        return ""

    def _from_table(self) -> str:
        """«Количество баллов (правильных ответов) 26 Максимально возможное количество баллов 28 Процент 92.86»."""
        flat = _one_line(self._text)
        table = _TABLE_RE.search(flat)
        if not table:
            return ""
        percent = _TABLE_PERCENT_RE.search(flat[table.end():table.end() + 80])
        return f"{table[1]} из {table[2]} баллов" + (f" ({percent[1]}%)" if percent else "")

    def _scores(self) -> list[str]:
        """Все похожие на итог числа; сначала сумма по вопросам, потом те, рядом с которыми слово «результат»."""
        total = self._sum_of_questions()
        near, other = [], []
        for match in SCORE_RE.finditer(self._text):
            score = _one_line(match[0])
            if self._is_about_others(match):
                continue
            if re.fullmatch(r"\d+\s*балл\w*\s*из\s*1", score) or score in [*total, *near, *other]:
                continue   # «1 балл из 1» одного вопроса — не итог
            # на одностраничном тесте вопросы остаются на экране: «100%» в варианте ответа — не итог
            before = self._text[max(0, match.start() - 70):match.start()]
            (near if _SCORE_NEARBY_RE.search(before + score) else other).append(score)
        return total + (near or other)

    def _is_about_others(self, match: re.Match[str]) -> bool:
        """Во фразе с числом (а если оно стоит отдельной строкой, то в строке над ним) речь о чужих результатах."""
        before = re.split(r"\n|[.!?;]\s", self._text[:match.start()])
        after = re.split(r"\n|[.!?;](?:\s|$)", self._text[match.end():], maxsplit=1)[0]
        phrase = f"{before[-1]} {after}"
        if not re.search(r"\w", phrase):
            phrase = next((line for line in reversed(before[:-1]) if line.strip()), "")
        return bool(_OTHERS_RE.search(phrase))

    @staticmethod
    def _agreeing(scores: list[str]) -> list[str]:
        """Рядом с «Верно 6 из 7» проценты без подписи бывают чужими: оставляем только те, что сходятся с этим счётом."""
        ratio = next((found for score in scores if (found := _RATIO_RE.search(score)) and int(found[2])), None)
        if ratio is None:
            return scores
        mine = 100 * int(ratio[1]) / int(ratio[2])

        def is_foreign(score: str) -> bool:
            percent = _PERCENT_RE.fullmatch(score)
            return percent is not None and abs(float(percent[1].replace(",", ".")) - mine) > 1
        return [score for score in scores if not is_foreign(score)]

    def _sum_of_questions(self) -> list[str]:
        """Есть только разбор по вопросам, без общего итога — складываем сами."""
        if len(self._question_scores) < 2:
            return []
        got = sum(float(points.replace(",", ".")) for points, _ in self._question_scores)
        most = sum(float(maximum.replace(",", ".")) for _, maximum in self._question_scores)
        if most <= 0 or any(self._maximum(_one_line(match[0])) >= most for match in SCORE_RE.finditer(self._text)):
            return []
        return [f"{got:g} из {most:g} баллов (сумма по вопросам)"]

    @staticmethod
    def _maximum(score: str) -> float:
        """10 из «7 из 10»; нет такого — 0."""
        found = re.findall(r"из\s*(\d+)", score) if re.search(r"\d+\s*из\s*\d+", score) else []
        return float(found[0]) if found else 0

    def _verdict(self) -> str:
        """Тест-личность: итог — не баллы, а текст («Ваша идеология — либерализм», «Ты — Блум», «Ваш тип: …»)."""
        for match in _VERDICT_RE.finditer(self._text):
            if not _NOT_VERDICT_RE.search(match[0]):
                return _one_line(match[0])
        return ""

    def _titled_result(self) -> str:
        """Заголовок «Результат» / «Ваш результат», а под ним — имя итога («Дафна») и описание."""
        lines = [line.strip() for line in self._text.splitlines() if line.strip()]
        for i, line in enumerate(lines[:-1]):
            name = lines[i + 1]
            if _RESULT_TITLE_RE.fullmatch(line) and 1 < len(name) <= 60 and not _NOT_RESULT_NAME_RE.search(name):
                return name + self._description(name, lines[i + 2] if i + 2 < len(lines) else "")
        return ""

    @staticmethod
    def _description(name: str, line: str) -> str:
        """Первое предложение описания; если оно начинается с имени итога, имя не повторяем."""
        if len(line) <= 20:
            return ""
        sentence = re.split(r"(?<=[.!?])\s", line)[0][:120]
        if sentence.startswith(name + " "):
            sentence = sentence[len(name):].lstrip(" -—–")
        return f" — {sentence}"


@dataclass(frozen=True)
class ResultPlace:
    """Что надо знать о тесте, чтобы искать балл уже после отключения от Chrome."""
    frame_url: str                  # фрейм, в котором был тест; пусто — тест прямо на странице
    question_lines: QuestionLines   # тексты вопросов: их за балл не принимаем


class ResultReader:
    """Узнаёт страницу результата и читает с неё балл. Помнит балл, замеченный раньше: страница может перезагрузиться."""

    def __init__(self, tab: TestPage, question_lines: QuestionLines) -> None:
        self._tab = tab
        self._question_lines = question_lines
        self._noticed = ""
        self._foreign_lines: set[str] = set()   # были на странице ещё до первого ответа: это не итог

    async def is_result_page(self) -> bool:
        """«Ваш результат: 19 баллов», «Правильных ответов 7 из 10»."""
        for text in await self._texts():
            lines = (line for line in text.splitlines() if line.strip() not in self._foreign_lines)
            if RESULT_PAGE_RE.search("\n".join(lines)):
                return True
        return False

    async def notice_foreign_lines(self) -> None:
        """Вызывать до первого ответа: «Сумеешь ответить правильно на 7/9?» в списке других тестов — не итог этого."""
        self._foreign_lines = {line.strip() for text in await self._texts() for line in text.splitlines()
                               if RESULT_PAGE_RE.search(line)}

    async def has_running_score(self) -> bool:
        """До первого ответа было «Правильных ответов: 0 из 5», стало «1 из 5»: счёт идёт по ходу теста."""
        before = {re.sub(r"\d+", "#", line) for line in self._foreign_lines}
        return any(line.strip() not in self._foreign_lines and re.sub(r"\d+", "#", line.strip()) in before
                   for text in await self._texts() for line in text.splitlines())

    async def _texts(self) -> list[str]:
        """Текст каждого фрейма без самих вопросов."""
        texts = []
        for frame in self._tab.frames_test_first():
            try:   # итог длинного теста на одной странице — в самом низу
                text = await asyncio.wait_for(frame.evaluate(_DEEP_TEXT_JS, 20000), 3)
            except Exception:
                continue
            texts.append(self._question_lines.drop_from(text))
        return texts

    async def notice_score(self) -> None:
        """Если балл сейчас на экране, запоминает его."""
        self._noticed = await self.score_now() or self._noticed

    async def final_score(self) -> str:
        """Балл в конце теста или '', если его на экране ещё нет: тогда балла дождётся ScoreWatch."""
        if not self._tab.is_ready:
            return ""
        await self.notice_score()
        if not self._noticed:
            await self._log_page_start()
        return self._noticed

    @property
    def place(self) -> ResultPlace:
        """Где и как потом искать балл. Спрашивать, пока вкладка подключена."""
        frame = self._tab.live_test_frame if self._tab.is_ready else None
        return ResultPlace("" if frame is None or real_frame(frame) is self._tab.page.main_frame else frame.url, self._question_lines)

    async def wait_counting(self, limit: float = 20) -> None:
        """«Идёт подсчёт результатов… 9» — результат появится через несколько секунд: ждём его."""
        end = time.perf_counter() + limit
        while time.perf_counter() < end:
            try:
                text = await asyncio.wait_for(self._tab.page.evaluate(_DEEP_TEXT_JS, 20000), 3)
            except Exception:
                return
            if not _COUNTING_RE.search(text):
                return
            await asyncio.sleep(1.5)

    async def score_now(self) -> str:
        """Балл, который сейчас на экране, или ''. Только читает текст: не нажимает и не листает.
        Сначала смотрим там, где шёл тест: вокруг бывают чужие проценты («только 5% проходит», «сериалы на 100%»)."""
        for frame in self._tab.frames_test_first():
            score = await self._score_in_test_area(frame)
            if score:
                return score
            try:
                text = await asyncio.wait_for(frame.evaluate(_DEEP_TEXT_JS, 20000), 3)
                if not SCORE_RE.search(text) or not RESULT_PAGE_RE.search(text):
                    text += "\n" + await asyncio.wait_for(frame.evaluate(_DEEP_ALLTEXT_JS, 40000), 3)
            except Exception:
                continue
            score = ScoreText(self._question_lines.drop_from(text)).find()
            if score:
                return score
        return ""

    async def _score_in_test_area(self, frame: Any) -> str:
        try:
            texts = await asyncio.wait_for(frame.evaluate(_TEST_AREA_JS, 20000), 3) or []
        except Exception:
            return ""
        found = (ScoreText(self._question_lines.drop_from(text)).find() for text in texts)
        return next((score for score in found if score), "")

    async def _log_page_start(self) -> None:
        """В полный лог — начало страницы, чтобы было видно, как сайт пишет результат."""
        both = f"(l) => ({_DEEP_TEXT_JS})(l) + ' ||| ' + ({_DEEP_ALLTEXT_JS})(l)"
        try:
            text = await asyncio.wait_for(self._tab.page.evaluate(both, 600), 3)
            logging.info("Результат не распознан. Начало страницы: %s", _one_line(text))
        except Exception:
            pass
