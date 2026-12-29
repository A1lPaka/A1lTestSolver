"""Размер кадра: точки рисунка становятся крупнее, края остаются мягкими, но не мыльными."""
import math
from fractions import Fraction

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QPixmap


def scaled(image: QImage, scale: float) -> QPixmap:
    """Сначала увеличивает точки в целое число раз, потом сглаженно уменьшает до нужного размера."""
    exact = Fraction(scale).limit_denominator(100)
    enlarge = exact.numerator if exact.denominator <= 2 else 2 * math.ceil(scale)
    # В этом формате прозрачные точки не дают тёмной каймы при сглаживании.
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    size = QSize(max(1, round(image.width() * scale)), max(1, round(image.height() * scale)))
    big = image.scaled(image.size() * enlarge)
    return QPixmap.fromImage(big.scaled(size, mode=Qt.TransformationMode.SmoothTransformation))
