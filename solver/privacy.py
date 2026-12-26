"""Личные данные: их не должно быть ни в одном запросе."""
import re

_CONTACT_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?<!\d)(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")
_NAME = r"(?!\w+\s*:)[А-ЯЁA-Z][а-яёa-z]*(?:-[А-ЯЁA-Z][а-яёa-z]+)?\.?"   # «Группа:» после имени — уже не имя
# «Студент: Иванов Иван», «Группа: ИС-21». У группы и класса нужна цифра: «Класс: млекопитающие» — это вопрос
_PERSON_RE = re.compile(
    rf"(?<!\w)(?i:студент\w*|учащ\w+|учени\w+|участник\w*|пользовател\w+|фио|ф\.\s?и\.\s?о\.|фамилия(?:,?\s+имя)?(?:,?\s+отчество)?|имя|"
    rf"отчество)\s*:\s*{_NAME}(?:\s+{_NAME}){{0,2}}"
    r"|(?<!\w)(?i:группа|класс|логин)\s*:\s*(?=\S*\d)\S+")


class PrivacyFilter:
    """Вырезает из текста почту, телефон, имя и группу."""

    def __init__(self, private_words: list[str]) -> None:
        """private_words — имя и школа из настроек."""
        self._private_words = [word for word in private_words if word]

    def clean(self, text: str) -> str:
        text = _PERSON_RE.sub("", _CONTACT_RE.sub("", text))
        for word in self._private_words:
            text = re.sub(re.escape(word), "", text, flags=re.I)
        return text
