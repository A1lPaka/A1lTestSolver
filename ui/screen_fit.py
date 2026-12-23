"""Подгонка вида под экран: насколько увеличить картинку и какой толщины рисовать рамки."""
from dataclasses import dataclass, replace

from PySide6.QtCore import QSize

from ui.theme import Win98Theme


@dataclass(frozen=True)
class ScreenFit:
    """Правило для экранов, у которых короткая сторона не меньше min_side пикселей."""
    min_side: int
    zoom: int    # увеличение, только целое: иначе мыло
    line: int    # толщина линии рамки в точках рисунка

    @property
    def line_pixels(self) -> int:
        """Толщина линии на экране."""
        return self.zoom * self.line


# Хочешь другие рамки на каком-то экране — меняй line в его строке. От больших экранов к маленьким.
SCREEN_FITS = (
    ScreenFit(min_side=2000, zoom=4, line=2),    # 4К: линия 8 пикселей
    ScreenFit(min_side=1700, zoom=3, line=2),    # 3200x1800: 6 пикселей
    ScreenFit(min_side=1300, zoom=2, line=2),    # 2К: 4 пикселя
    ScreenFit(min_side=900, zoom=2, line=1),     # Full HD: 2 пикселя
    ScreenFit(min_side=0, zoom=1, line=1),       # 1366x768: 1 пиксель
)


def find_fit(screen: QSize) -> ScreenFit:
    side = min(screen.width(), screen.height())    # короткая сторона: экран могли повернуть боком
    return next(fit for fit in SCREEN_FITS if side >= fit.min_side)


def fit_to_screen(theme: Win98Theme, screen: QSize) -> Win98Theme:
    """Тот же вид, подогнанный под экран."""
    fit = find_fit(screen)
    return replace(theme, zoom=fit.zoom, sizes=replace(theme.sizes, line=fit.line))
