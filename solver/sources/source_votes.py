"""Сколько независимых источников за каждый вариант и сходятся ли они."""
import re
from dataclasses import dataclass, field
from enum import Enum

from ..questions import SearchEvidence
from .search_results import Source, SourceKind

_PIECE = 4            # тексты сравниваем кусками по столько слов
_COPY_SHARE = 0.5     # половина кусков одинакова — текст переписан с другого сайта


class Agreement(Enum):
    """Что вышло из сравнения источников."""
    AGREE = "источники сходятся"
    SINGLE = "ответ назвал только один сайт"
    DISPUTE = "источники спорят"
    WEAK = "ответ назвали только ИИ или чужие тесты"
    FOUND = "сведения по вопросу есть, варианты не подсчитать"
    NOTHING = "ответа не видно"


@dataclass(frozen=True)
class Verdict:
    """Итог поиска. votes — вариант и его независимые источники, первым самый частый."""
    agreement: Agreement
    votes: dict[str, list[Source]] = field(default_factory=dict)

    @property
    def is_clear(self) -> bool:
        """Искать дальше незачем."""
        return self.agreement in (Agreement.AGREE, Agreement.SINGLE, Agreement.FOUND)

    @property
    def leader(self) -> str:
        """Вариант, на котором источники сошлись; '' — такого нет."""
        return next(iter(self.votes), "") if self.agreement in (Agreement.AGREE, Agreement.SINGLE) else ""


class VoteCounter:
    """Один источник — один голос. Копии чужого текста не считаются, ответ ИИ и чужие тесты сами ничего не решают."""

    def __init__(self, evidence: SearchEvidence | None) -> None:
        """evidence знает вопрос. None — непонятно, о каком вопросе запрос: тогда судит только модель."""
        self._evidence = evidence

    def count(self, sources: list[Source]) -> Verdict:
        evidence = self._evidence
        if evidence is None:
            return Verdict(Agreement.FOUND if sources else Agreement.NOTHING)
        if not evidence.is_countable:
            kinds = {source.kind for source in sources if source.option or evidence.has_answer(source.text, source.title)}
            return Verdict(Agreement.FOUND if SourceKind.SITE in kinds else Agreement.WEAK if kinds else Agreement.NOTHING)
        votes = self._votes(evidence, sources)
        return Verdict(self._agreement(list(votes.values())), votes)

    def _votes(self, evidence: SearchEvidence, sources: list[Source]) -> dict[str, list[Source]]:
        votes: dict[str, list[Source]] = {}
        # обычные сайты первыми: если тест и сайт повторяют один текст, голос остаётся за сайтом
        for source in sorted(sources, key=lambda source: source.kind is not SourceKind.SITE):
            option = source.option or evidence.supported_option(source.text, source.title)
            if option and not any(self._is_copy(source, other) for other in votes.get(option, [])):
                votes.setdefault(option, []).append(source)
        return dict(sorted(votes.items(), key=lambda item: -len(item[1])))

    @staticmethod
    def _agreement(groups: list[list[Source]]) -> Agreement:
        if not groups:
            return Agreement.NOTHING
        if all(source.kind is not SourceKind.SITE for group in groups for source in group):
            return Agreement.WEAK
        sites = sum(source.kind is SourceKind.SITE for source in groups[0])
        others = sum(len(group) for group in groups[1:])   # «по одному за каждый из остальных» — тоже спор
        if others and (sites < 2 * len(groups[1]) or sites <= others):
            return Agreement.DISPUTE
        return Agreement.AGREE if sites >= 2 else Agreement.SINGLE

    def _is_copy(self, source: Source, other: Source) -> bool:
        first, second = self._pieces(source.text), self._pieces(other.text)
        smaller = min(len(first), len(second))
        return smaller > 0 and len(first & second) / smaller >= _COPY_SHARE

    def _pieces(self, text: str) -> set[tuple[str, ...]]:
        """Куски текста без слов самого вопроса: вопрос повторяют все, это ещё не копия."""
        return self._cut(text) - self._cut(self._evidence.question.text)

    @staticmethod
    def _cut(text: str) -> set[tuple[str, ...]]:
        words = re.findall(r"\w+", text.lower())
        return {tuple(words[i:i + _PIECE]) for i in range(len(words) - _PIECE + 1)}
