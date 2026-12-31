"""О чём тест."""
from dataclasses import dataclass


@dataclass
class TestSubject:
    """Что известно о тесте до начала: из заголовка вкладки и конспектов."""

    __test__ = False   # имя начинается с Test, но это не проверка pytest

    topic: str = ""                 # «химия оксиды» — добавляется к коротким запросам
    title: str = ""                 # название теста целиком: ИИ по нему понимает, о какой эпохе или предмете речь
    literary: str = ""              # название произведения, если тест по нему («Городок в табакерке»)
    is_opinion: bool = False        # весь тест — опрос / тест-личность
    has_whole_notes: bool = False   # конспект отдан модели целиком

    @property
    def title_line(self) -> str:
        """Строка для запроса к ИИ; '' — название ни о чём не говорит."""
        return f"Название теста: «{self.title}»." if self.title else ""
