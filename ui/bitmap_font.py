"""Точечный шрифт из старых файлов Windows (.fon).

Обычные шрифты Windows гладкие, и крупные пиксели из них не получить. В файле .fon каждая буква нарисована
точками, как в Windows 98. Qt такие файлы не открывает, поэтому читаем их сами.
"""
import os
import struct
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from ui.pictures import Rows

ENCODING = "cp1251"          # русская кодировка, в ней же и файл шрифта
FONT_RESOURCE = 0x8008       # так внутри .fon помечен шрифт одного размера
ELLIPSIS = "..."


class BitmapFont:
    """Шрифт одного размера. Отдаёт текст строками из пикселей экрана, как значки в pictures.py."""

    def __init__(self, data: bytes, zoom: int = 1, thick: bool = False) -> None:
        """zoom — сколько пикселей занимает точка буквы, thick — жирные буквы."""
        self._data = data
        self._zoom = zoom
        self._thick = thick
        self._letters: dict[int, Rows] = {}
        self._first, self._last = data[95], data[96]
        self._dots_high: int = struct.unpack_from("<H", data, 88)[0]
        ascent, top_gap = struct.unpack_from("<HH", data, 74)
        self._rows = self._row_sizes()
        self.height: int = sum(self._rows)
        self.top_gap: int = sum(self._rows[:top_gap])    # пусто над заглавной буквой
        self.capital_height: int = sum(self._rows[top_gap:ascent])

    def width(self, text: str) -> int:
        return sum(len(self._letter(code)[0]) for code in self._codes(text))

    def rows(self, text: str) -> Rows:
        letters = [self._letter(code) for code in self._codes(text)]
        return tuple("".join(letter[y] for letter in letters) for y in range(self.height))

    def shorten(self, text: str, width: int) -> str:
        """Текст, который помещается в width точек. Если обрезан, в конце многоточие."""
        if self.width(text) <= width:
            return text
        while text and self.width(text + ELLIPSIS) > width:
            text = text[:-1]
        return text.rstrip() + ELLIPSIS

    def _codes(self, text: str) -> list[int]:
        """Номера букв в шрифте. Чего в нём нет, например смайлик, заменяется на «?»."""
        return [code if self._first <= code <= self._last else ord("?")
                for code in text.encode(ENCODING, errors="replace")]

    @staticmethod
    def _code(letter: str) -> int:
        return letter.encode(ENCODING)[0]

    def _letter(self, code: int) -> Rows:
        """Рисунок буквы в пикселях экрана. Каждая готовится один раз."""
        if code not in self._letters:
            rows = self._read_letter(code)
            if self._thick:
                rows = tuple(self._thicken(row) for row in rows)
            self._letters[code] = self._enlarge(rows)
        return self._letters[code]

    def _read_letter(self, code: int) -> Rows:
        """Рисунок буквы из файла, точка в точку."""
        width, start = struct.unpack_from("<HH", self._data, 118 + (code - self._first) * 4)
        rows = []
        for y in range(self._dots_high):
            # Рисунок хранится столбиками по 8 точек шириной.
            dots = (self._data[start + x // 8 * self._dots_high + y] >> (7 - x % 8) & 1 for x in range(width))
            rows.append("".join("#" if dot else "." for dot in dots))
        return tuple(rows)

    def _enlarge(self, rows: Rows) -> Rows:
        columns = self._column_sizes(rows)
        wide = ["".join(dot * size for dot, size in zip(row, columns)) for row in rows]
        return tuple(row for row, size in zip(wide, self._rows) for _ in range(size))

    def _row_sizes(self) -> list[int]:
        """Высота каждой строки точек в пикселях."""
        return [self._zoom] * self._dots_high

    def _column_sizes(self, rows: Rows) -> list[int]:
        """Ширина каждого столбика точек в пикселях."""
        return [self._zoom] * len(rows[0])

    @staticmethod
    def _thicken(row: str) -> str:
        """Как жирный шрифт в Windows 98: буква и её копия, сдвинутая на точку вправо."""
        return "".join("#" if "#" in pair else "." for pair in zip(row + ".", "." + row))


@lru_cache
def load_font(file_name: str, points: int, zoom: int = 1, thick: bool = False,
              kind: type[BitmapFont] = BitmapFont) -> BitmapFont:
    """Находит в файле шрифт нужного размера. Прочитанное запоминается."""
    path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / file_name
    for data in _fonts_in_file(path.read_bytes()):
        if struct.unpack_from("<H", data, 68)[0] == points:
            return kind(data, zoom, thick)
    raise ValueError(f"В шрифте {file_name} нет размера {points}")


def _fonts_in_file(data: bytes) -> Iterator[bytes]:
    """Перебирает размеры: .fon — это старая программа Windows, а шрифты лежат в её ресурсах."""
    header = struct.unpack_from("<I", data, 0x3C)[0]
    table = header + struct.unpack_from("<H", data, header + 0x24)[0]
    shift = struct.unpack_from("<H", data, table)[0]
    place = table + 2
    while (kind := struct.unpack_from("<H", data, place)[0]) != 0:
        count = struct.unpack_from("<H", data, place + 2)[0]
        place += 8
        for _ in range(count):
            start, length = struct.unpack_from("<HH", data, place)
            place += 12
            if kind == FONT_RESOURCE:
                yield data[start << shift:(start + length) << shift]
