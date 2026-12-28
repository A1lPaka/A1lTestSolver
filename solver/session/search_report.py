"""Найденное в интернете — коротко, для модели."""
from ..sources import Agreement, EngineAnswer, SearchFindings, Source, SourceKind
from ..text import short

_SNIPPET_CHARS = 320   # строка выдачи
_PAGE_CHARS = 700      # абзацы с прочитанного сайта
_CONCLUSION = ("Сделай вывод сам: выбери ответ, который подтверждает большинство независимых сайтов, или тот, который сказан "
               "прямо и надёжнее. Частота — не доказательство: сайты копируют друг друга. ")
_BY_FOUND = "Если найденное противоречит тому, что ты думал, — выбирай ПО НАЙДЕННОМУ. "


class SearchReport:
    """Отбирает самые полезные источники и укладывает их в отведённую длину."""

    def __init__(self, max_chars: int) -> None:
        self._max_chars = max_chars

    def build(self, findings: SearchFindings, note: str) -> str:
        """note — подсказка о том, сходятся ли источники."""
        lines = [f"Результаты поиска по «{findings.query}». {self._engines(findings.answers)}",
                 *self._fit([self._line(source) for source in self._ordered(findings)])]
        if note:
            lines.append(f"Скрипт: {note}")
        ending = "" if findings.verdict.agreement in (Agreement.NOTHING, Agreement.WEAK) else _CONCLUSION
        lines.append(ending + (_BY_FOUND if findings.verdict.is_clear else "") + "В memory напиши, что именно нашёл.")
        return "\n".join(lines)

    @staticmethod
    def _engines(answers: list[EngineAnswer]) -> str:
        good = ", ".join(answer.engine for answer in answers if not answer.trouble)
        bad = ", ".join(f"{answer.engine} ({answer.trouble})" for answer in answers if answer.trouble)
        return f"Ответили: {good or 'никто'}." + (f" Не ответили: {bad}." if bad else "")

    @staticmethod
    def _ordered(findings: SearchFindings) -> list[Source]:
        """Сначала по одному источнику за каждый вариант: в споре модель должна видеть обе стороны.
        Потом остальные голоса, остальные сайты и в конце ИИ с чужими тестами."""
        groups = list(findings.verdict.votes.values())
        ordered: list[Source] = []
        sites = [source for source in findings.sources if source.kind is SourceKind.SITE]
        for source in [*(group[0] for group in groups), *(source for group in groups for source in group), *sites,
                       *findings.sources]:
            if source not in ordered:
                ordered.append(source)
        return ordered

    @staticmethod
    def _line(source: Source) -> str:
        marks = [source.site]
        if source.kind is not SourceKind.SITE:
            marks.append(source.kind.value)
        if source.kind is not SourceKind.AI:
            marks.append("прочитана сама страница" if source.was_read else "есть в выдаче: " + ", ".join(source.engines))
        title = f"{short(source.title, 80)}: " if source.title else ""
        return f"• [{'; '.join(marks)}] {title}{short(source.text, _PAGE_CHARS if source.was_read else _SNIPPET_CHARS)}"

    def _fit(self, lines: list[str]) -> list[str]:
        taken, total = [], 0
        for line in lines:
            if total + len(line) <= self._max_chars:
                taken.append(line)
                total += len(line)
        return taken
