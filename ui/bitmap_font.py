"""Точечный шрифт из старых файлов Windows (.fon).

Им написано название в заголовке. В файле .fon каждая буква нарисована
точками, как в Windows 98. Qt такие файлы не открывает, поэтому читаем их сами.
"""
import os
import struct
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QPainter

from ui.pictures import Rows, picture_from_rows
from ui.text_font import TextFont

ENCODING = "cp1251"          # русская кодировка, в ней же и файл шрифта
FONT_RESOURCE = 0x8008       # так внутри .fon помечен шрифт одного размера


class BitmapFont(TextFont):
    """Шрифт из точек. Текст хранит строками из пикселей экрана, как значки в pictures.py."""

    def __init__(self, data: bytes, zoom: int = 1, thick: bool = False) -> None:
        """zoom — сколько пикселей занимает точка буквы, thick — жирные буквы."""
        self._data = data
        self._zoom = zoom
        self._thick = thick
        self._letters: dict[int, Rows] = {}
        self._first, self._last = data[95], data[96]
        self._dots_high: int = struct.unpack_from("<H", data, 88)[0]
        ascent, top_gap = struct.unpack_from("<HH", data, 74)
        self.height: int = self._dots_high * zoom
        self.top_gap = top_gap * zoom
        self.capital_height = (ascent - top_gap) * zoom

    def width(self, text: str) -> int:
        return sum(len(self._letter(code)[0]) for code in self._codes(text))

    def rows(self, text: str) -> Rows:
        letters = [self._letter(code) for code in self._codes(text)]
        return tuple("".join(letter[y] for letter in letters) for y in range(self.height))

    def draw(self, painter: QPainter, x: int, y: int, text: str, color: str) -> None:
        painter.drawImage(x, y, picture_from_rows(self.rows(text), {"#": color}))

    def _codes(self, text: str) -> list[int]:
        """Номера букв в шрифте. Чего в нём нет, например смайлик, заменяется на «?»."""
        return [code if self._first <= code <= self._last else ord("?")
                for code in text.encode(ENCODING, errors="replace")]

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
        """Каждая точка становится квадратом zoom на zoom."""
        wide = ("".join(dot * self._zoom for dot in row) for row in rows)
        return tuple(row for row in wide for _ in range(self._zoom))

    @staticmethod
    def _thicken(row: str) -> str:
        """Как жирный шрифт в Windows 98: буква и её копия, сдвинутая на точку вправо."""
        return "".join("#" if "#" in pair else "." for pair in zip(row + ".", "." + row))


@lru_cache
def load_font(file_name: str, points: int, zoom: int = 1, thick: bool = False) -> BitmapFont:
    """Находит в файле шрифт нужного размера. Прочитанное запоминается."""
    path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / file_name
    for data in _fonts_in_file(path.read_bytes()):
        if struct.unpack_from("<H", data, 68)[0] == points:
            return BitmapFont(data, zoom, thick)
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
