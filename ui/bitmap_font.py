"""Точечный шрифт из старых файлов Windows (.fon).

Обычные шрифты Windows гладкие, и крупные пиксели из них не получить. В файле .fon каждая буква нарисована
точками, как в Windows 98. Qt такие файлы не открывает, поэтому читаем их сами.
"""
import os
import struct
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from ui.font_fixes import REDRAWN
from ui.pictures import Rows

ENCODING = "cp1251"          # русская кодировка, в ней же и файл шрифта
FONT_RESOURCE = 0x8008       # так внутри .fon помечен шрифт одного размера
ELLIPSIS = "..."
REDRAWN_FONT = ("smaller.fon", 7)    # для этого шрифта есть исправленные буквы


class BitmapFont:
    """Шрифт одного размера. Отдаёт текст строками из точек, как значки в pictures.py."""

    def __init__(self, data: bytes, thick: bool = False, redrawn: dict[str, Rows] | None = None) -> None:
        """redrawn — буквы, которые взять не из файла, а нарисованные вручную."""
        self._data = data
        self._thick = thick
        self._redrawn = redrawn or {}
        self._letters: dict[int, Rows] = {}
        self._first, self._last = data[95], data[96]
        self.height: int = struct.unpack_from("<H", data, 88)[0]
        ascent = struct.unpack_from("<H", data, 74)[0]
        self.top_gap: int = struct.unpack_from("<H", data, 76)[0]    # пусто над заглавной буквой
        self.capital_height: int = ascent - self.top_gap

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

    def _letter(self, code: int) -> Rows:
        """Рисунок буквы. Каждая готовится один раз."""
        if code not in self._letters:
            rows = self._redrawn.get(bytes([code]).decode(ENCODING, errors="replace")) or self._read_letter(code)
            self._letters[code] = tuple(self._thicken(row) for row in rows) if self._thick else rows
        return self._letters[code]

    def _read_letter(self, code: int) -> Rows:
        width, start = struct.unpack_from("<HH", self._data, 118 + (code - self._first) * 4)
        rows = []
        for y in range(self.height):
            # Рисунок хранится столбиками по 8 точек шириной.
            dots = (self._data[start + x // 8 * self.height + y] >> (7 - x % 8) & 1 for x in range(width))
            rows.append("".join("#" if dot else "." for dot in dots))
        return tuple(rows)

    @staticmethod
    def _thicken(row: str) -> str:
        """Как жирный шрифт в Windows 98: буква и её копия, сдвинутая на точку вправо."""
        return "".join("#" if "#" in pair else "." for pair in zip(row + ".", "." + row))


@lru_cache
def load_font(file_name: str, points: int, thick: bool = False) -> BitmapFont:
    """Находит в файле шрифт нужного размера. Прочитанное запоминается."""
    path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / file_name
    for data in _fonts_in_file(path.read_bytes()):
        if struct.unpack_from("<H", data, 68)[0] == points:
            return BitmapFont(data, thick, REDRAWN if (file_name, points) == REDRAWN_FONT else None)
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
