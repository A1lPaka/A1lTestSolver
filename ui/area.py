"""Движок расстановки: вместо лейаутов Qt.

Работает как расчёт в resizeEvent, только без ручной арифметики. Есть свободное место (Area),
от него по очереди отрезают куски и отдают деталям:

    def arrange(self, area: Area) -> None:
        bottom = area.cut_bottom(23, gap=6)          # полоска снизу под кнопку
        self.start_button.place(bottom.cut_right(75))
        self.tabs_list.place(area)                   # списку — всё, что осталось

Переставить детали — поменять строки местами. Окно изменило размер — arrange вызывается снова сам.
"""
from dataclasses import dataclass
from typing import NamedTuple


class Size(NamedTuple):
    width: int
    height: int


@dataclass
class Area:
    """Прямоугольник в точках рисунка. cut_* отрезают кусок от него самого, остальные методы его не меняют."""
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    # --- отрезать кусок (gap — пустота между куском и остатком) ---

    def cut_top(self, height: int, gap: int = 0) -> "Area":
        height = self._fit(height, self.height)
        piece = Area(self.x, self.y, self.width, height)
        used = self._fit(height + gap, self.height)
        self.y += used
        self.height -= used
        return piece

    def cut_bottom(self, height: int, gap: int = 0) -> "Area":
        height = self._fit(height, self.height)
        piece = Area(self.x, self.bottom - height, self.width, height)
        self.height -= self._fit(height + gap, self.height)
        return piece

    def cut_left(self, width: int, gap: int = 0) -> "Area":
        width = self._fit(width, self.width)
        piece = Area(self.x, self.y, width, self.height)
        used = self._fit(width + gap, self.width)
        self.x += used
        self.width -= used
        return piece

    def cut_right(self, width: int, gap: int = 0) -> "Area":
        width = self._fit(width, self.width)
        piece = Area(self.right - width, self.y, width, self.height)
        self.width -= self._fit(width + gap, self.width)
        return piece

    # --- получить новый прямоугольник ---

    def shrink(self, sides: int, top_bottom: int | None = None) -> "Area":
        """Отступ внутрь: shrink(4) — со всех сторон, shrink(4, 2) — 4 по бокам и 2 сверху и снизу."""
        vertical = sides if top_bottom is None else top_bottom
        return Area(self.x + sides, self.y + vertical,
                    max(0, self.width - 2 * sides), max(0, self.height - 2 * vertical))

    def centered(self, width: int, height: int) -> "Area":
        """Прямоугольник такого размера посередине."""
        return Area(self.x + (self.width - width) // 2, self.y + (self.height - height) // 2, width, height)

    def moved(self, dx: int, dy: int) -> "Area":
        return Area(self.x + dx, self.y + dy, self.width, self.height)

    def columns(self, *shares: int, gap: int = 0) -> list["Area"]:
        """Делит на столбцы по долям: columns(1, 1) — пополам, columns(2, 1) — левый вдвое шире."""
        return [Area(self.x + start, self.y, length, self.height)
                for start, length in self._split(self.width, shares, gap)]

    def rows(self, *shares: int, gap: int = 0) -> list["Area"]:
        """То же самое, но строками сверху вниз."""
        return [Area(self.x, self.y + start, self.width, length)
                for start, length in self._split(self.height, shares, gap)]

    @staticmethod
    def _fit(size: int, available: int) -> int:
        """Больше, чем есть, не отрезать: в маленьком окне детали сожмутся, а не вылезут за край."""
        return max(0, min(size, available))

    @staticmethod
    def _split(length: int, shares: tuple[int, ...], gap: int) -> list[tuple[int, int]]:
        """Начало и длина каждой доли. Края считаются от общей суммы, поэтому лишние точки не теряются."""
        free = max(0, length - gap * (len(shares) - 1))
        total = sum(shares)
        parts, passed = [], 0
        for number, share in enumerate(shares):
            start = free * passed // total
            passed += share
            parts.append((start + gap * number, free * passed // total - start))
        return parts
