"""Точечный шрифт поменьше: линии букв такие же толстые, как рамки, а пустота внутри букв сжата.

Просто увеличить буквы вдвое — слишком крупно, в полтора раза — линии выходят то в 1 пиксель, то в 2.
Поэтому точки, из которых состоят линии, увеличиваются полностью, а остальные вдвое слабее.
"""
from ui.bitmap_font import BitmapFont
from ui.pictures import Rows

SHRINK = 0.75       # ширина буквы по сравнению с обычным увеличением
LINE_LENGTH = 3     # столько закрашенных точек подряд по вертикали — уже линия, а не край кривой


class CompactFont(BitmapFont):
    """Тот же шрифт из файла, но примерно на четверть меньше."""

    def _row_sizes(self) -> list[int]:
        """Одинаково для всех букв, иначе они встанут на разной высоте."""
        capital = [y for y, row in enumerate(self._read_letter(self._code("Н"))) if "#" in row]
        small = self._read_letter(self._code("н"))
        small_top = next(y for y, row in enumerate(small) if "#" in row)
        crossbar = max(range(self._dots_high), key=lambda y: small[y].count("#"))
        lines = {capital[0], small_top, crossbar, capital[-1]}
        return [self._zoom if y in lines else self._small_dot for y in range(self._dots_high)]

    def _column_sizes(self, rows: Rows) -> list[int]:
        """Вертикальные линии — полной толщины. До нужной ширины буква добирается от середины к краям."""
        columns = ["".join(column) for column in zip(*rows)]
        sizes = [self._zoom if "#" * LINE_LENGTH in column else self._small_dot for column in columns]
        middle = (len(columns) - 1) / 2
        spare = [x for x, size in enumerate(sizes) if size < self._zoom]
        spare.sort(key=lambda x: ("#" not in columns[x], abs(x - middle)))    # пустые поля — в последнюю очередь
        for x in spare:
            if sum(sizes) >= int(len(columns) * self._zoom * SHRINK + 0.5):
                break
            sizes[x] = self._zoom
        return sizes

    @property
    def _small_dot(self) -> int:
        return (self._zoom + 1) // 2
