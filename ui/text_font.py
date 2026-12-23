"""Общее для всех шрифтов окна: что от шрифта нужно холсту."""
from abc import ABC, abstractmethod

from PySide6.QtGui import QPainter

ELLIPSIS = "..."


class TextFont(ABC):
    """Шрифт одного размера. Все размеры — в пикселях экрана."""

    top_gap: int           # пусто над заглавной буквой
    capital_height: int    # высота заглавной буквы

    @abstractmethod
    def width(self, text: str) -> int:
        """Ширина строки."""

    @abstractmethod
    def draw(self, painter: QPainter, x: int, y: int, text: str, color: str) -> None:
        """Пишет строку. x, y — её левый верхний угол."""

    def shorten(self, text: str, width: int) -> str:
        """Текст, который помещается в width. Если обрезан, в конце многоточие."""
        if self.width(text) <= width:
            return text
        while text and self.width(text + ELLIPSIS) > width:
            text = text[:-1]
        return text.rstrip() + ELLIPSIS
