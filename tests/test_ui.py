"""Детали окна: расстановка, нажатия, выбор. Как они выглядят, смотрит человек в витрине."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import pytest
from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from qt_wait import wait_for
from ui.area import Area
from ui.avatar_window import AvatarWindow
from ui.choices import Persona, PersonaMode
from ui.report_window import ReportWindow
from ui.run_window import RunWindow
from ui.screen_fit import fit_to_screen, fit_to_text
from ui.settings_window import SettingsWindow
from ui.showcase import Showcase, ShowcaseWindow
from ui.theme import Win98Theme
from ui.widgets import CheckBox, ListBox, ProgressBar, ScrollBar, TextBox, TitleBar, TitleButton, Win98Button
from ui.window import Win98Window

LEFT = Qt.MouseButton.LeftButton
PIXEL = 2


@pytest.fixture(scope="module")
def application():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(application):
    window = Win98Window(Win98Theme(zoom=PIXEL), "Проверка")
    window.resize(400, 500)
    window.show()
    yield window
    window.close()


def open_fully(window):
    """Открывает окно и ждёт, пока оно вырастет."""
    window.bring_to_front()
    assert wait_for(lambda: window.height() == window.maximumHeight())


def shown(widget, width=100, height=60):
    widget.place(Area(10, 30, width, height))
    widget.show()
    return widget


def click(widget, x, y):
    """Щелчок по точке рисунка."""
    QTest.mouseClick(widget, LEFT, pos=QPoint(x * PIXEL, y * PIXEL))


# --- движок расстановки ---

def test_cut_takes_piece_and_gap():
    area = Area(0, 0, 100, 50)
    assert area.cut_top(10, gap=5) == Area(0, 0, 100, 10)
    assert area.cut_bottom(10, gap=5) == Area(0, 40, 100, 10)
    assert area.cut_left(20, gap=5) == Area(0, 15, 20, 20)
    assert area.cut_right(20, gap=5) == Area(80, 15, 20, 20)
    assert area == Area(25, 15, 50, 20)


def test_cut_never_goes_outside():
    area = Area(0, 0, 100, 10)
    assert area.cut_top(30, gap=5).height == 10
    assert area.height == 0
    assert area.cut_bottom(5).height == 0


def test_columns_fill_whole_width():
    columns = Area(3, 0, 101, 10).columns(1, 1, 1, gap=4)
    assert columns[0].x == 3 and columns[-1].right == 104
    assert [right.x - left.right for left, right in zip(columns, columns[1:])] == [4, 4]


def test_rows_follow_shares():
    assert [row.height for row in Area(0, 0, 10, 30).rows(2, 1)] == [20, 10]


# --- шрифты ---

def drawn(font, text, dots_per_meter=3780):
    """Строка, написанная на мониторе с такой плотностью точек."""
    image = QImage(200, 60, QImage.Format.Format_RGB32)
    image.setDotsPerMeterX(dots_per_meter)
    image.setDotsPerMeterY(dots_per_meter)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    font.draw(painter, 0, 0, text, "#000000")
    painter.end()
    return image


def ink_width(image):
    """До какого столбца картинки дошли буквы."""
    return max(x for x in range(image.width()) for y in range(image.height())
               if image.pixelColor(x, y).lightness() < 128)


def test_text_font_draws_different_letters(application):
    font = Win98Theme(zoom=PIXEL).font
    assert drawn(font, "Жук") not in (drawn(font, ""), drawn(font, "Дом"))


@pytest.mark.parametrize("zoom, scale", [(2, 1.25), (3, 1.5), (4, 2)])
def test_text_font_is_not_enlarged_twice(application, zoom, scale):
    """Размер букв уже подобран через zoom, масштаб Windows не должен увеличить их ещё раз."""
    font = Win98Theme(zoom=zoom).font
    scaled = drawn(font, "Жук", dots_per_meter=round(3780 * scale))
    assert ink_width(scaled) == pytest.approx(ink_width(drawn(font, "Жук")), abs=2)


def test_text_font_grows_with_window(application):
    small, big = Win98Theme(zoom=2).font, Win98Theme(zoom=4).font
    assert big.capital_height == pytest.approx(small.capital_height * 2, abs=1)
    assert big.width("Конспект") == pytest.approx(small.width("Конспект") * 2, rel=0.05)    # буквы идут по целым пикселям


def test_title_is_bold(application):
    theme = Win98Theme(zoom=PIXEL)
    assert theme.title_font.width("A1lTestSolver") > theme.font.width("A1lTestSolver")


def test_title_stretch_changes_only_width(application):
    usual, wide = Win98Theme(title_stretch=100).title_font, Win98Theme(title_stretch=125).title_font
    assert wide.width("A1lTestSolver") > usual.width("A1lTestSolver")
    assert wide.capital_height == usual.capital_height


def test_font_shortens_long_text(application):
    font = Win98Theme(zoom=PIXEL).font
    short = font.shorten("Очень длинное название вкладки", 120)
    assert short.endswith("...") and font.width(short) <= 120


# --- нажатия ---

def test_button_click(window):
    button = shown(Win98Button(window, "Старт"))
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    click(button, 5, 5)
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert len(clicks) == 2


def test_button_released_outside_is_not_clicked(window):
    button = shown(Win98Button(window, "Старт"))
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    QTest.mousePress(button, LEFT, pos=QPoint(5, 5))
    assert button.is_down
    QTest.mouseMove(button, QPoint(-20, -20))
    QTest.mouseRelease(button, LEFT, pos=QPoint(-20, -20))
    assert not clicks and not button.is_down


def test_disabled_button_is_silent(window):
    button = shown(Win98Button(window, "Старт"))
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    button.setEnabled(False)
    click(button, 5, 5)
    assert not clicks


def test_focus_is_shown_only_for_keyboard(window):
    button = shown(Win98Button(window, "Старт"))
    window.activateWindow()    # неактивному окну Qt о клавиатуре не сообщает
    QTest.qWaitForWindowActive(window)
    button.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    assert not button.shows_focus
    button.clearFocus()
    button.setFocus(Qt.FocusReason.TabFocusReason)
    assert button.shows_focus


def test_check_box_toggles(window):
    box = shown(CheckBox(window, "В образе"))
    states = []
    box.toggled.connect(states.append)
    click(box, 5, 30)
    click(box, 5, 30)
    assert states == [True, False]


# --- список и прокрутка ---

def test_list_selects_clicked_row(window):
    box = shown(ListBox(window, ["один", "два", "три"]), height=48)
    click(box, 10, 2 + 11 + 3)
    assert box.current == 1


def test_second_click_clears_choice(window):
    """Снимается только там, где это разрешено: модель должна быть выбрана всегда."""
    heard = []
    for can_clear, expected in ((True, [1, -1]), (False, [1])):
        box = shown(ListBox(window, ["один", "два", "три"], can_clear=can_clear), height=48)
        heard.clear()
        box.selected.connect(heard.append)
        click(box, 10, 18)
        click(box, 10, 18)
        assert heard == expected and box.current == expected[-1]


def test_list_scrolls_to_selected(window):
    box = shown(ListBox(window, [str(number) for number in range(20)]), height=48)   # видно 4 строки
    box.select(10)
    click(box, 10, 4)
    assert box.current == 7


def test_list_keeps_choice_when_items_change(window):
    box = shown(ListBox(window, ["тест", "почта"]))
    box.select(1)
    box.set_items(["новая", "тест", "почта"])
    assert box.current == 2
    box.set_items(["тест"])
    assert box.current == -1


def test_scroll_bar_arrows_and_limits(window):
    bar = shown(ScrollBar(window), 16, 100)
    bar.set_range(total=20, visible=5)
    click(bar, 8, 95)
    assert bar.position == 1
    bar.scroll_to(100)
    assert bar.position == 15
    bar.set_range(total=3, visible=5)
    assert bar.position == 0 and not bar.is_needed


def test_scroll_bar_thumb_drag(window):
    bar = shown(ScrollBar(window), 16, 100)
    bar.set_range(total=20, visible=5)
    QTest.mousePress(bar, LEFT, pos=QPoint(16, 25 * PIXEL))
    QTest.mouseMove(bar, QPoint(16, 99 * PIXEL))
    assert bar.position == 15


# --- остальное ---

@pytest.mark.parametrize("text, zoom", [(12, 2), (15, 2), (18, 3), (21, 3), (24, 4)])
def test_look_follows_system_text(text, zoom):
    assert fit_to_text(Win98Theme(), text).zoom == zoom


class FakeScreen(QObject):
    """Монитор: масштаб Windows в процентах и свободная высота без панели задач."""
    logicalDotsPerInchChanged = Signal(float)
    availableGeometryChanged = Signal(QRect)

    def __init__(self, percent, height):
        super().__init__()
        self.percent, self.height = percent, height

    def logicalDotsPerInch(self):
        return 96 * self.percent / 100

    def availableGeometry(self):
        return QRect(0, 0, 2000, self.height)


@pytest.mark.parametrize("percent, height, zoom", [
    (100, 1032, 2), (150, 1008, 3), (175, 996, 3), (200, 984, 3), (200, 2064, 4), (150, 828, 2), (150, 696, 2), (100, 400, 1)])
def test_windows_fit_into_screen(application, percent, height, zoom):
    """Не помещается — точка на ступень мельче, но всегда целая."""
    assert fit_to_screen(Win98Theme(), FakeScreen(percent, height)).zoom == zoom


def test_tallest_window_is_known(application):
    """По этой высоте подбирается размер сразу для всех окон."""
    theme = Win98Theme(zoom=PIXEL)
    settings = SettingsWindow(theme, "модель", Persona(PersonaMode.ON), has_avatar=True)
    settings.set_avatars(["Кот", "Пёс"], "Кот")
    windows = [settings, AvatarWindow(theme), ReportWindow(theme, "Ответы"), RunWindow(theme)]
    assert max(window.preferred_size().height for window in windows) == theme.sizes.tallest_window


@pytest.mark.parametrize("is_open", [True, False])
def test_window_follows_windows_scale(application, monkeypatch, is_open):
    """Масштаб поменяли, пока программа работает: открытое окно меняется сразу, спрятанное — когда откроют."""
    screen = FakeScreen(100, 2000)
    monkeypatch.setattr(QApplication, "primaryScreen", lambda: screen)
    monkeypatch.setattr(Win98Window, "screen", lambda self: screen)
    window = Win98Window(Win98Theme(zoom=2), "Проверка")
    window.fit_to_content()
    open_fully(window)
    width = window.width()
    if not is_open:
        window.close()
    screen.percent = 150
    screen.logicalDotsPerInchChanged.emit(144)
    if not is_open:
        open_fully(window)
    assert window.width() * 2 == width * 3 and window.isVisible()
    assert 2000 - window.geometry().bottom() - 1 == 5 * 3    # стоит на прежнем месте, у трея
    window.close()


def test_progress_stays_in_limits(window):
    bar = shown(ProgressBar(window, total=10))
    bar.set_progress(50)
    assert bar.value == 10
    bar.set_progress(-1)
    assert bar.value == 0


def test_window_cannot_be_dragged(window):
    window.bring_to_front()
    place = window.pos()
    title = window.findChild(TitleBar)
    QTest.mousePress(title, LEFT, pos=QPoint(20, 10))
    QTest.mouseMove(title, QPoint(-50, -25))
    QTest.mouseRelease(title, LEFT, pos=QPoint(-50, -25))
    assert window.pos() == place


def corner_gap(window):
    """Сколько пикселей от окна до правого и нижнего края свободного места."""
    free, place = QApplication.primaryScreen().availableGeometry(), window.geometry()
    return free.right() - place.right(), free.bottom() - place.bottom()


def test_windows_open_above_tray(application):
    """Даже если прошлое окно почему-то стояло в стороне."""
    showcase = Showcase(Win98Theme(zoom=PIXEL))
    open_fully(showcase.start)
    gap = 5 * PIXEL
    assert corner_gap(showcase.start) == (gap, gap)
    showcase.start.move(0, 0)
    click(showcase.start.findChild(Win98Button), 5, 5)
    assert showcase.parts.isVisible() and not showcase.start.isVisible()
    assert wait_for(lambda: showcase.parts.height() == showcase.parts.maximumHeight())
    assert corner_gap(showcase.parts) == (gap, gap)
    showcase.parts.close()


def test_close_hides_and_window_returns_to_corner(window):
    window.move(0, 0)
    title = window.findChild(TitleBar)
    assert len(title.findChildren(TitleButton)) == 1
    QTest.mouseClick(title.findChild(TitleButton), LEFT)
    assert wait_for(lambda: not window.isVisible())
    open_fully(window)
    assert window.isVisible() and corner_gap(window) == (5 * PIXEL, 5 * PIXEL)


def test_showcase_draws_and_changes_scale(application):
    window = ShowcaseWindow(Win98Theme(zoom=2))
    size = window.size()
    window.apply_theme(Win98Theme(zoom=3))
    assert window.width() * 2 == size.width() * 3
    assert not window.grab().isNull()


# --- длинный текст ---

def test_text_box_wraps_everything(window):
    box = shown(TextBox(window, rows=3), width=80, height=40)
    text = "Первое слово и ещё много слов\n\n    отступ " + "ы" * 60
    box.set_text(text)
    room = (80 - 2 * (2 + 3) - 11) * PIXEL
    assert all(box.theme.font.width(row) <= room for row in box._items)
    assert "".join("".join(box._items).split()) == "".join(text.split())
    assert "" in box._items    # пустая строка между абзацами осталась
    click(box, 10, 10)
    assert box.current == -1
    QTest.keyClick(box, Qt.Key.Key_Down)
    assert box._scroll.position == 1
    box.set_text("Коротко")
    assert box._items == ["Коротко"] and box._scroll.position == 0


# --- окно вырастает из прежнего ---

@pytest.fixture
def pair(application):
    """Начальное окно и то, что открывается после него."""
    showcase = Showcase(Win98Theme(zoom=PIXEL))
    open_fully(showcase.start)
    yield showcase.start, showcase.parts
    showcase.start.close()
    showcase.parts.close()


def test_window_grows_from_previous(pair):
    small, big = pair
    bottom, full = small.geometry().bottom(), big.height()
    big.open_instead_of(small)
    assert big.height() == small.height() and not small.isVisible()
    heights = []
    while big.height() < full and len(heights) < 200:
        QTest.qWait(10)
        heights.append(big.height())
        assert big.geometry().bottom() == bottom
    assert heights == sorted(heights) and len(set(heights)) > 3
    QTest.qWait(50)
    assert big.minimumHeight() == big.maximumHeight() == full


def test_window_hidden_while_growing_opens_whole(pair):
    small, big = pair
    full = big.height()
    big.open_instead_of(small)
    QTest.qWait(40)
    big.close()
    open_fully(big)
    assert big.height() == full


def press_cross(window):
    QTest.mouseClick(window.findChild(TitleButton), LEFT)


@pytest.mark.parametrize("number", [0, 1])
def test_cross_flattens_window(pair, number):
    window = pair[number]
    open_fully(window)
    place, heights = window.geometry(), []
    press_cross(window)
    while window.isVisible() and len(heights) < 200:
        heights.append(window.height())
        assert window.geometry().bottom() == place.bottom()
        QTest.qWait(10)
    assert heights == sorted(heights, reverse=True) and len(set(heights)) > 3
    open_fully(window)
    assert window.geometry() == place


def test_window_returns_while_flattening(pair):
    window = pair[1]
    open_fully(window)
    place = window.geometry()
    press_cross(window)
    QTest.qWait(40)
    open_fully(window)    # щёлкнули по значку в трее
    QTest.qWait(300)
    assert window.isVisible() and window.geometry() == place


def test_cross_while_growing(pair):
    small, big = pair
    big.open_instead_of(small)
    QTest.qWait(30)
    press_cross(big)
    assert wait_for(lambda: not big.isVisible())
    open_fully(big)
    assert big.minimumHeight() == big.height() == big.preferred_size().height * PIXEL


def test_window_grows_from_tray(pair):
    window = pair[1]
    window.bring_to_front()
    heights, bottom = [window.height()], window.geometry().bottom()
    assert heights[0] < 20
    while window.height() < window.maximumHeight() and len(heights) < 200:
        QTest.qWait(10)
        heights.append(window.height())
        assert window.geometry().bottom() == bottom
    assert heights == sorted(heights) and len(set(heights)) > 3
    window.bring_to_front()    # уже открыто: второй раз не растёт
    assert window.height() == heights[-1] == window.preferred_size().height * PIXEL
