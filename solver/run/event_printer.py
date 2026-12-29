"""События словами."""
from ..events import ErrorHappened, Event, Finished, HelpNeeded, HumanDone, HumanNeeded, Note, Outcome, Stage, StageStarted

_LINE = "=" * 40
_STAGES = {
    Stage.PREPARING: "Считываю конспекты и активирую вкладку с тестом...",
    Stage.CONNECTING: "Запускаю агента...",
    Stage.SOLVING: "Решаю тест. Остановить: Ctrl+C.",
    Stage.READING_SCORE: "Смотрю результат на странице, потом покажу отчёт. Не закрывайте окно.",
    Stage.UNLOADING: "Выгружаю модель из памяти...",
}
_OUTCOMES = {Outcome.DONE: "ГОТОВО", Outcome.STOPPED: "ОСТАНОВЛЕНО", Outcome.FAILED: "ПРЕРВАНО ОШИБКОЙ"}


class EventPrinter:
    """Печатает события. RunLog записывает всё напечатанное в файл, поэтому и окну он нужен: ради полного лога."""

    def tell(self, event: Event) -> None:
        text = self._text(event)
        if text:
            print(text)

    def _text(self, event: Event) -> str:
        match event:
            case StageStarted(stage):
                return "\n" + _STAGES[stage]
            case Note(text):
                return "  " + text
            case HelpNeeded(text):
                return "🙋 " + text
            case HumanNeeded(text, place):
                return f"✋ Жду вас ({place.value}): {text}"
            case HumanDone():
                return "✋ Спасибо, продолжаю."
            case ErrorHappened(text):
                return "\n❌ " + text
            case Finished():
                return self._report(event)
        return ""   # вопросы и ответы уже есть в логе, подробнее, чем в событиях

    @staticmethod
    def _report(event: Finished) -> str:
        if not event.summary:
            return ""
        return (f"\n{_LINE}\n{_OUTCOMES[event.outcome]} ЗА {event.seconds:.1f} СЕК. ОТВЕТЫ ПО ВОПРОСАМ:\n{_LINE}\n"
                f"{event.summary}\n\nРезультат на странице: {event.score or 'не найден'}")
