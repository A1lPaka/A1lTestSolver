"""Что найденные в интернете тексты говорят о вариантах вопроса."""
import re

from ..text import _REF_STOP, _norm_ru, _stems, short
from .question import Question, QuestionType, is_picture_name
from .rules import asks_exception, has_numeric_options

_ONE_WORD_RE = re.compile(r"[а-яa-z\-]+")


def _simplify(text: str) -> str:
    return text.lower().replace("ё", "е")


class SearchEvidence:
    """Сопоставляет выдачу поиска с одним вопросом."""

    def __init__(self, question: Question) -> None:
        self._question = question
        self._options = [_simplify(text).strip(" .…;,«»\"") for text in question.option_texts]
        self._question_stems = set(_stems(question.text))
        option_stems = {stem for text in question.option_texts for stem in _stems(text)}
        # ключевые слова вопроса — те, что не общие и не из вариантов («шпицрутены», «Анисимов»)
        self._keywords = [stem for stem in self._question_stems if stem not in _REF_STOP and stem not in option_stems]

    def hint(self, text: str, prior: str = "") -> str:
        """Подсказка модели, если выдача заметно чаще подтверждает один вариант. prior — ответ модели до поиска."""
        question = self._question
        if asks_exception(question) or has_numeric_options(question):
            return ""   # числа в выдаче встречаются случайно («260» на странице про «2,6 × 10») — это не довод
        if not self._keywords or any(not option or is_picture_name(option.capitalize()) for option in self._options):
            return ""
        scores = self._scores(text)
        if sum(score for score, _ in scores) < 2 or question.type is not QuestionType.SINGLE:
            return ""
        best = scores[0][0]
        second = scores[1][0] if len(scores) > 1 else 0
        if best < 3 or best < 2 * max(second, 0.5):
            return ""   # без явного перевеса баллы только сбивают модель («судя по баллам скрипта — цыган»)
        return self._advice(scores, prior)

    def has_answer(self, text: str) -> bool:
        """Есть ли в выдаче хоть один вариант в одном предложении со словами вопроса."""
        if not self._keywords:
            return True
        return any(self._mentions_option(sentence) for sentence in self._sentences(text))

    def paragraphs(self, text: str, limit: int = 1000) -> str:
        """Абзацы страницы про этот вопрос; первыми — те, где есть и вариант ответа."""
        if not self._keywords:
            return ""
        need = 2 if len(self._keywords) >= 3 else 1
        found = []
        for chunk in self._chunks(text or ""):
            simple = _simplify(chunk)
            matched = sum(stem in simple for stem in self._keywords)
            if matched >= need:
                has_option = any(len(option) > 2 and option[:max(4, len(option) - 2)] in simple for option in self._options)
                found.append((has_option, matched, chunk))
        found.sort(key=lambda item: (not item[0], -item[1]))
        return " … ".join(self._fit([chunk for _, _, chunk in found], limit))

    @staticmethod
    def _chunks(text: str) -> list[str]:
        """Абзацы; длинный абзац — по предложениям, чтобы не тащить простыню."""
        chunks = []
        for paragraph in re.split(r"\n\s*\n|\n", text):
            paragraph = " ".join(paragraph.split())
            if len(paragraph) > 450:
                chunks += [found[0].strip() for found in re.finditer(r"[^.!?]{20,450}[.!?]?", paragraph)]
            elif len(paragraph) >= 40:
                chunks.append(paragraph)
        return chunks

    @staticmethod
    def _fit(chunks: list[str], limit: int) -> list[str]:
        """Не больше трёх разных кусков, вместе не длиннее limit."""
        taken: list[str] = []
        for chunk in chunks:
            if len(taken) < 3 and chunk not in taken and sum(map(len, taken)) + len(chunk) <= limit:
                taken.append(chunk)
        return taken

    def _sentences(self, text: str) -> list[str]:
        """Предложения с ключевыми словами вопроса. Вариант засчитываем только рядом с ними: на страницах-словариках
        перечислены ВСЕ термины («штрипки — тесёмки…», «шпицрутены — прутья…»)."""
        # одно общее слово («супергерой», «растение») встречается везде — при длинном вопросе нужны два
        need = 2 if len(self._keywords) >= 4 else 1
        sentences = [" " + " ".join(found[0].split()) + " " for found in re.finditer(r"[^.!?\n]{5,400}", _simplify(text))]
        return [sentence for sentence in sentences if sum(stem in sentence for stem in self._keywords) >= need]

    def _own_stems(self, option: str) -> list[str]:
        """Слова варианта, которых нет в самом вопросе."""
        return [stem for stem in _stems(option) if stem not in self._question_stems]

    def _mentions_option(self, sentence: str) -> bool:
        for option in self._options:
            stems = self._own_stems(option)
            if len(option) > 3 and option in sentence:
                return True
            if stems and sum(stem in sentence for stem in stems) / len(stems) >= 0.6:
                return True
        return False

    def _scores(self, text: str) -> list[tuple[float, str]]:
        """Баллы вариантов, от большего к меньшему. Предложение, где названы сразу несколько, ничего не доказывает."""
        sentences = [sentence for sentence in self._sentences(text)
                     if sum(self._names(option, sentence) for option in self._options) < 2]
        scores = [(sum(self._score(option, sentence) for sentence in sentences), original)
                  for option, original in zip(self._options, self._question.option_texts)]
        return sorted(scores, key=lambda item: -item[0])

    def _score(self, option: str, sentence: str) -> float:
        """2 — вариант назван прямо, меньше 1 — встретилась часть его слов."""
        if self._names(option, sentence):
            return 2
        stems = self._own_stems(option)
        if not stems or _ONE_WORD_RE.fullmatch(option):
            return 0
        sentence = self._without_longer_options(option, sentence)
        part = sum(stem in sentence for stem in stems) / len(stems)
        return part if part >= 0.6 else 0

    def _names(self, option: str, sentence: str) -> bool:
        """Вариант назван в предложении."""
        sentence = self._without_longer_options(option, sentence)
        if len(option) <= 3:   # «да», «нет», «8» — точное слово, а не кусок
            return bool(re.search(rf"(?<![\w]){re.escape(option)}(?![\w])", sentence))
        if _ONE_WORD_RE.fullmatch(option):   # то же слово в другой форме, но не другое с тем же началом
            start = re.escape(option[:max(4, len(option) - 2)])
            return bool(re.search(rf"(?<![\w]){start}\w{{0,3}}(?![\w])", sentence))
        return option in sentence

    def _without_longer_options(self, option: str, sentence: str) -> str:
        """«Видно» и «Не видно»: длинный вариант, содержащий короткий, вырезаем, чтобы «не видно»
        не засчитывалось за «видно»."""
        for other in self._options:
            if other != option and option in other:
                sentence = sentence.replace(other, " ")
        return sentence

    @staticmethod
    def _advice(scores: list[tuple[float, str]], prior: str) -> str:
        best_score, best = scores[0]
        listing = ", ".join(f"«{short(text, 50)}» — {score:.0f}" for score, text in scores)
        if not prior or _norm_ru(prior) == _norm_ru(best):
            return (f"в выдаче заметно чаще подтверждается вариант «{best}» (баллы: {listing}). "
                    "Выбирай его, если только выдача явно не говорит обратное.")
        if best_score < 6:
            return ""   # слабый перевес против уже выбранного ответа — только сбивает («Легион» → «Джин Грей»)
        return (f"по частоте слов в выдаче впереди «{best}» (баллы: {listing}), а ты до поиска выбрал "
                f"«{prior}». Частота — слабый довод: в выдаче бывают чужие тесты и случайные совпадения. "
                "Выбери то, что выдача говорит ПРЯМО (определение, цитата, явное «ответ: …»); "
                "если прямо не сказано — оставь свой ответ, если уверен в правиле или факте.")
