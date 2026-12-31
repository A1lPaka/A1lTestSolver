"""Ребусы в режиме модели: их разгадывает Google по снимку."""
import logging
import re

from playwright.async_api import Browser

from ..page.question_camera import NoPicture, QuestionCamera
from ..privacy import PrivacyFilter
from ..questions import Question, QuestionRules, without_site_number
from ..run.settings import Settings
from ..sources import AiMode

REBUS_STEPS = ("На картинке ребус. Разгадай его по шагам: назови каждую картинку, убери и замени буквы, как показывают "
               "запятые, цифры и знаки «=», перевёрнутое прочитай задом наперёд, сложи слово целиком и проверь его. "
               "Самая последняя строка — без пояснений")
_VERDICT_RE = re.compile(r"^\W*ОТВЕТ\s*:[ \t]*(\S.*)$", re.I | re.M)
_NOT_SEEN = "НЕ ВИДНО"


class RebusReader:
    """Небольшая модель ребусы не читает: выдумывает слово или зацикливается. Поэтому показываем ребус Google."""

    def __init__(self, ai_mode: AiMode, rules: QuestionRules, settings: Settings) -> None:
        self._ai_mode = ai_mode
        self._rules = rules
        self._privacy = PrivacyFilter([settings.registration_name, settings.registration_school])
        self._camera = QuestionCamera(self._privacy)
        self._answers: dict[str, str] = {}   # вопрос → разгадка; пусто — спрашивали, и не вышло

    def suits(self, question: Question) -> bool:
        return self._rules.is_rebus(question)

    async def read(self, browser: Browser | None, question: Question) -> str:
        """Разгадка или ''. Об одном ребусе спрашиваем один раз."""
        key = question.key + question.picture.url
        if key not in self._answers and browser is not None and self._ai_mode.is_available:
            self._answers[key] = await self._ask(browser, question)
        return self._answers.get(key, "")

    async def _ask(self, browser: Browser, question: Question) -> str:
        try:
            shot = await self._camera.shoot(question)
        except NoPicture as error:
            logging.info("Ребус отправить не вышло: %s", error)
            return ""
        answer = await self._ai_mode.ask(browser, self._prompt(question), shot.jpeg) if shot else ""
        found = _VERDICT_RE.findall(answer)
        verdict = found[-1].replace("**", "").strip() if found else ""   # в решении «ОТВЕТ:» мог быть и раньше
        return "" if verdict.upper().startswith(_NOT_SEEN) else verdict

    def _prompt(self, question: Question) -> str:
        options = ["Варианты:", *(f"- {text}" for text in question.option_texts)] if question.option_texts else []
        form = "точный текст верного варианта" if options else "разгаданное слово"
        return self._privacy.clean("\n".join([
            f"Вопрос теста: {without_site_number(question.text.lstrip('…')).strip()}", *options,
            f"Если ребуса на картинке не видно, напиши: «ОТВЕТ: {_NOT_SEEN}».", f"{REBUS_STEPS}: «ОТВЕТ: » и {form}."]))
