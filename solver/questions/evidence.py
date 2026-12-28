"""Что найденные в интернете тексты говорят о вариантах вопроса."""
import re

from ..text import _REF_STOP, _stems
from .question import Question, QuestionType, is_picture_name
from .rules import asks_exception, has_numeric_options
from .stress import StressQuestion

_ONE_WORD_RE = re.compile(r"[а-яa-z\-]+")
# «Кто зажёг фонарь? Ответ: Тихон»: вопрос и ответ — одно предложение, иначе ответ останется без слов вопроса
_ANSWER_AFTER_RE = re.compile(r"\?\s*(?=(?:правильный |верный )?ответ\s*[:—–-])", re.I)


def _simplify(text: str) -> str:
    return text.lower().replace("ё", "е")


class SearchEvidence:
    """Сопоставляет один найденный текст с одним вопросом. Сколько таких текстов и сходятся ли они, считает VoteCounter."""

    def __init__(self, question: Question) -> None:
        self.question = question
        self._stress = StressQuestion(question)
        self._options = [_simplify(text).strip(" .…;,«»\"") for text in question.option_texts]
        self._question_stems = set(_stems(question.text))
        option_stems = {stem for text in question.option_texts for stem in _stems(text)}
        # ключевые слова вопроса — те, что не общие и не из вариантов («шпицрутены», «Анисимов»)
        self._keywords = [stem for stem in self._question_stems if stem not in _REF_STOP and stem not in option_stems]

    @property
    def is_countable(self) -> bool:
        """Можно ли считать, за какой вариант источники. Нельзя: верных вариантов несколько или их не видно; ищут ошибку
        (верный ответ — тот, которого в выдаче нет); варианты — числа (они встречаются в текстах случайно)."""
        question = self.question
        if question.type is not QuestionType.SINGLE or asks_exception(question):
            return False
        if self._stress.is_about_stress:
            return True
        return (bool(self._keywords and self._options) and not has_numeric_options(question)
                and all(option and not is_picture_name(option.capitalize()) for option in self._options))

    def supported_option(self, text: str, title: str = "") -> str:
        """Вариант, за который этот текст; '' — ни за один или сразу за несколько."""
        if self._stress.is_about_stress:
            return self._stress.confirmed_option(f"{title} {text}") or ""
        scores = self._scores(text, title)
        best = scores[0][0]
        second = scores[1][0] if len(scores) > 1 else 0
        return scores[0][1] if best >= 0.6 and best >= 2 * second else ""

    def has_answer(self, text: str, title: str = "") -> bool:
        """Есть ли в тексте хоть один вариант в одном предложении со словами вопроса. Вариантов нет (ввод ответа) —
        достаточно предложения по вопросу."""
        if not self._keywords:
            return True
        sentences = self._sentences(text, title)
        if not self._options:
            return any(not sentence.endswith("? ") for sentence in sentences)
        return any(self._mentions_option(sentence) for sentence in sentences)

    def relevance(self, text: str) -> int:
        """Сколько разных слов вопроса есть в тексте."""
        simple = _simplify(text)
        return sum(stem in simple for stem in self._keywords)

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

    def _sentences(self, text: str, title: str) -> list[str]:
        """Предложения с ключевыми словами вопроса. Вариант засчитываем только рядом с ними: на страницах-словариках
        перечислены ВСЕ термины («штрипки — тесёмки…», «шпицрутены — прутья…»). Часть слов может быть в заголовке."""
        # одно общее слово («супергерой», «растение») встречается везде — при длинном вопросе нужны два
        need = 2 if len(self._keywords) >= 4 else 1
        titled = {stem for stem in self._keywords if stem in _simplify(title)}
        text = _ANSWER_AFTER_RE.sub(" — ", f"{title}\n{text}")
        sentences = [" " + " ".join(found[0].split()) + " " for found in re.finditer(r"[^.!?\n]{5,400}\??", _simplify(text))]
        return [sentence for sentence in sentences
                if (own := {stem for stem in self._keywords if stem in sentence}) and len(own | titled) >= need]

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

    def _scores(self, text: str, title: str) -> list[tuple[float, str]]:
        """Баллы вариантов, от большего к меньшему. Предложение, где названы сразу несколько, ничего не доказывает."""
        sentences = [sentence for sentence in self._sentences(text, title)
                     if sum(self._names(option, sentence) for option in self._options) < 2]
        scores = [(sum(self._score(option, sentence) for sentence in sentences), original)
                  for option, original in zip(self._options, self.question.option_texts)]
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
