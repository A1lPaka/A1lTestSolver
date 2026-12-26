"""Личные данные: их не должно быть ни в одном запросе."""
import re

_CONTACT_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?<!\d)(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")
_NAME = r"(?!\w+\s*:)[А-ЯЁA-Z][а-яёa-z]*(?:-[А-ЯЁA-Z][а-яёa-z]+)?\.?"   # «Группа:» после имени — уже не имя
# «Студент: Иванов Иван», «Группа: ИС-21». У группы и класса нужна цифра: «Класс: млекопитающие» — это вопрос
_PERSON_RE = re.compile(
    rf"(?<!\w)(?i:студент\w*|учащ\w+|учени\w+|участник\w*|пользовател\w+|фио|ф\.\s?и\.\s?о\.|фамилия(?:,?\s+имя)?(?:,?\s+отчество)?|имя|"
    rf"отчество)\s*:\s*{_NAME}(?:\s+{_NAME}){{0,2}}"
    r"|(?<!\w)(?i:группа|класс|логин)\s*:\s*(?=\S*\d)\S+")

# Строка целиком из имени или группы: «Иванов Иван», «Иванов И. И.», «ИС-21». Так сайт подписывает, кто вошёл
_NAME_LINE_RE = re.compile(r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+(?:[А-ЯЁ]\.\s*[А-ЯЁ]?\.?|[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+)?)"
                           r"|[А-ЯЁ]{2,5}-?\d{0,2}-\d{2,3}")


class PrivacyFilter:
    """Вырезает из текста почту, телефон, имя и группу."""

    def __init__(self, private_words: list[str]) -> None:
        """private_words — имя и школа из настроек."""
        self._private_words = [word for word in private_words if word]

    def is_private(self, texts: list[str], options: list[str]) -> bool:
        """Есть ли личное в том, что попадёт на снимок. Имена в вариантах («Лев Толстой») — не личные.
        На текст вопроса не смотрим: имя, написанное рядом с картинкой, попадает и в него."""
        own = " ".join(options)
        lines = [" ".join(line.split()) for text in texts for line in (text or "").split("\n")]
        return any(line and line not in own and (self.clean(line) != line or _NAME_LINE_RE.fullmatch(line)) for line in lines)

    def clean(self, text: str) -> str:
        text = _PERSON_RE.sub("", _CONTACT_RE.sub("", text))
        for word in self._private_words:
            text = re.sub(re.escape(word), "", text, flags=re.I)
        return text
