"""Несколько деталей в одну строку."""
from ui.area import Area, Size
from ui.pixel_widget import PixelWidget


class Row(PixelWidget):
    """Делит свою ширину между деталями по долям. Детали создают с этой строкой вместо родителя, потом зовут put()."""

    def __init__(self, parent: PixelWidget) -> None:
        super().__init__(parent)
        self._parts: tuple[PixelWidget, ...] = ()
        self._shares: tuple[int, ...] = ()

    def put(self, *parts: PixelWidget, shares: tuple[int, ...] = ()) -> None:
        """shares=(2, 1) — первая деталь вдвое шире второй. Не указаны — все одинаковые."""
        self._parts = parts
        self._shares = shares or (1,) * len(parts)
        self.arrange(self.cells)

    def preferred_size(self) -> Size:
        sizes = [part.preferred_size() for part in self._parts]
        return Size(sum(size.width for size in sizes), max(size.height for size in sizes))

    def arrange(self, area: Area) -> None:
        if self._parts:
            for part, place in zip(self._parts, area.columns(*self._shares, gap=self.theme.sizes.gap)):
                height = min(part.preferred_size().height, place.height)
                part.place(place.centered(place.width, height))
