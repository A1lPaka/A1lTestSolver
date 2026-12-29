"""Окно хода теста с аватаром: ответ в облачке, как в комиксах, под ним сам аватар и «Стоп»."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from ui.area import Area
from ui.avatar import Avatar, AvatarView, GoogleRhythm, ModelRhythm
from ui.pictures import BUBBLE_TAIL, picture_from_rows
from ui.pixel_widget import PixelWidget
from ui.run_window import RunWindow
from ui.theme import Win98Theme


class BubbleTail(QWidget):
    """Хвостик облачка. Лежит поверх двух деталей сразу, поэтому прозрачный, и щелчки проходят сквозь него."""

    def __init__(self, parent: PixelWidget) -> None:
        super().__init__(parent)
        self._picture = QImage()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def put(self, x: int, y: int, theme: Win98Theme) -> None:
        """x и y — в точках рисунка."""
        self._picture = self._draw(theme)
        zoom = theme.zoom
        self.setGeometry(x * zoom, y * zoom, self._picture.width() * zoom, self._picture.height() * zoom)
        self.raise_()

    @staticmethod
    def _draw(theme: Win98Theme) -> QImage:
        """Обе линии контура выходят из нижней рамки облака, в промежутке темнеют и вливаются в верхнюю рамку аватара."""
        colors, sizes = theme.colors, theme.sizes
        frame_top = sizes.border + sizes.gap    # строка хвостика, на которой начинается рамка аватара
        image = picture_from_rows(BUBBLE_TAIL, {"w": colors.field})
        for y, row in enumerate(BUBBLE_TAIL):
            part = min(1, max(0, y - sizes.border + 1) / (sizes.gap + 1))
            outer = _mix(QColor(colors.white), QColor(colors.shadow), part)
            if y >= frame_top + sizes.line:
                outer = QColor(colors.dark)
            inner = _mix(QColor(colors.light), QColor(colors.shadow), part)
            for x, letter in enumerate(row):
                if letter in "#+":
                    image.setPixelColor(x, y, outer if letter == "#" else inner)
        return image

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.drawImage(self.rect(), self._picture)
        painter.end()


def _mix(start: QColor, end: QColor, part: float) -> QColor:
    """part: 0 — первый цвет, 1 — второй."""
    pairs = zip(start.getRgb()[:3], end.getRgb()[:3])
    return QColor(*(round(first + (second - first) * part) for first, second in pairs))


class AvatarWindow(RunWindow):
    """Показывается вместо RunWindow, если в настройках стоит галочка. Этап и номер вопроса здесь не видны."""

    def create_extra(self) -> None:
        self._stage.hide()
        self._question.hide()
        self._avatar = AvatarView(self, None)
        self._google_rhythm = GoogleRhythm(self, self._avatar.show_action)
        self._model_rhythm = ModelRhythm(self._avatar.show_action)
        self._rhythm: GoogleRhythm | ModelRhythm = self._model_rhythm
        self._tail = BubbleTail(self)

    def show_avatar(self, avatar: Avatar | None, is_google: bool = False) -> None:
        """is_google — отвечает Google, а не модель: работают они по-разному, и аватар тоже."""
        self._rhythm.stop()
        self._rhythm = self._google_rhythm if is_google else self._model_rhythm
        self._rhythm.set_searching(False)
        self._avatar.show_avatar(avatar)

    def show_start(self) -> None:
        super().show_start()
        self._rhythm.stop()
        self._avatar.wake_up()

    def show_work(self, is_on: bool) -> None:
        if is_on:
            self._rhythm.hear_news()
        else:
            self._rhythm.stop()

    def show_search(self, is_on: bool) -> None:
        self._rhythm.set_searching(is_on)

    def show_call(self, is_on: bool) -> None:
        self._avatar.show_action("call", is_on)

    def show_done(self) -> None:
        self._avatar.show_action("done", True)

    def show_broken(self) -> None:
        self._avatar.show_action("error", True)

    def _rows(self) -> list[tuple[PixelWidget, int]]:
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        return [(self._answer_label, near), (self._answer, gap), (self._avatar, gap), (self._stop, 0)]

    def arrange_content(self, area: Area) -> None:
        super().arrange_content(area)
        zoom = self.theme.zoom
        bubble_bottom = (self._answer.y() + self._answer.height()) // zoom
        self._tail.put(area.x + self.theme.sizes.bubble_tail_x, bubble_bottom - self.theme.sizes.border, self.theme)
