"""Поиск по вопросу целиком: поисковики, сайты и запасной источник — режим ИИ Google."""

from playwright.async_api import Browser

from ..action_log import SEARCH
from ..questions import Question, SearchEvidence
from ..sources import SearchFindings, VoteCounter, WebSearch
from .ai_adviser import AI_SITE, AiAdviser
from .search_hints import SearchHints
from .search_report import SearchReport


class Researcher:
    """Решает, хватает ли найденного, и готовит из него текст для модели."""

    def __init__(self, search: WebSearch, adviser: AiAdviser, hints: SearchHints, report: SearchReport) -> None:
        self._search = search
        self._adviser = adviser
        self._hints = hints
        self._report = report

    async def find(self, ws_url: str, browser: Browser | None, questions: list[Question], query: str) -> str:
        """Текст для модели; '' — не нашлось совсем ничего. browser — подключение к Chrome для режима ИИ."""
        evidence = self._hints.evidence(questions, query)
        findings = await self._search.find(ws_url, query, evidence)
        if evidence is not None:
            await self._ask_ai(browser, findings, evidence)
            self._hints.remember_verdict(evidence.question, findings.verdict)
        self._log(findings)
        if not findings.sources:
            return ""
        return self._report.build(findings, self._hints.note(evidence.question, findings.verdict) if evidence else "")

    async def _ask_ai(self, browser: Browser | None, findings: SearchFindings, evidence: SearchEvidence) -> None:
        """Только если неясно и после чтения сайтов. Блок ИИ в выдаче Google отвечает то же самое — второй раз не спрашиваем."""
        if findings.verdict.is_clear or any(source.site == AI_SITE for source in findings.sources):
            return
        advice = await self._adviser.ask(browser, evidence.question)
        if advice is not None:
            findings.sources.append(advice)
            findings.verdict = VoteCounter(evidence).count(findings.sources)

    @staticmethod
    def _log(findings: SearchFindings) -> None:
        sites = ", ".join(f"{source.site} [{'+'.join(source.engines)}]" for source in findings.sources)
        SEARCH.info("📚 Источников %d: %s", len(findings.sources), sites or "—")
        votes = "; ".join(f"«{option}» — {', '.join(source.site for source in voters)}"
                          for option, voters in findings.verdict.votes.items())
        SEARCH.info("📚 Итог: %s%s", findings.verdict.agreement.value, f". {votes}" if votes else "")
