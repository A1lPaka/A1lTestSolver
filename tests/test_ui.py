"""Детали окна: расстановка, нажатия, выбор. Как они выглядят, смотрит человек в витрине."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.area import Area
from ui.showcase import Showcase, ShowcaseWindow
from ui.theme import Win98Theme
from ui.widgets import CheckBox, ListBox, ProgressBar, ScrollBar, TitleBar, Win98Button
from ui.window import Win98Window

LEFT = Qt.MouseButton.LeftButton
PIXEL = 2


@pytest.fixture(scope="module")
def application():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(application):
    window = Win98Window(Win98Theme(zoom=PIXEL), "Проверка")
    window.resize(400, 400)
    window.show()
    yield window
    window.close()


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


def test_check_box_toggles(window):
    box = shown(CheckBox(window, "В образе"))
    states = []
    box.toggled.connect(states.append)
    click(box, 5, 30)
    click(box, 5, 30)
    assert states == [True, False]


# --- список и прокрутка ---

def test_list_selects_clicked_row(window):
    box = shown(ListBox(window, ["один", "два", "три"]))
    click(box, 10, 2 + 14 + 3)
    assert box.current == 1


def test_click_hits_row_at_fractional_zoom(application):
    window = Win98Window(Win98Theme(zoom=1.5), "Проверка")
    window.resize(400, 400)
    window.show()
    box = shown(ListBox(window, ["один", "два", "три"]))
    for row in range(3):
        middle = (2 + 14 * row + 7) * 1.5
        QTest.mouseClick(box, LEFT, pos=QPoint(20, round(middle)))
        assert box.current == row
    window.close()


def test_list_scrolls_to_selected(window):
    box = shown(ListBox(window, [str(number) for number in range(20)]))   # видно 4 строки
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
    QTest.mousePress(bar, LEFT, pos=QPoint(16, 20 * PIXEL))
    QTest.mouseMove(bar, QPoint(16, 99 * PIXEL))
    assert bar.position == 15


# --- остальное ---

def test_progress_stays_in_limits(window):
    bar = shown(ProgressBar(window, total=10))
    bar.set_progress(50)
    assert bar.value == 10
    bar.set_progress(-1)
    assert bar.value == 0


def test_title_bar_moves_window(window):
    title = window.findChild(TitleBar)
    window.move(50, 50)
    QTest.mousePress(title, LEFT, pos=QPoint(20, 10))
    QTest.mouseMove(title, QPoint(50, 25))
    QTest.mouseRelease(title, LEFT, pos=QPoint(50, 25))
    assert window.pos() == QPoint(80, 65)


def test_start_window_gives_way_to_next(application):
    showcase = Showcase(Win98Theme(zoom=PIXEL))
    showcase.start.show()
    click(showcase.start.findChild(Win98Button), 5, 5)
    assert showcase.parts.isVisible() and not showcase.start.isVisible()
    showcase.parts.close()


def test_showcase_draws_and_changes_scale(application):
    window = ShowcaseWindow(Win98Theme(zoom=2))
    size = window.size()
    window.apply_theme(Win98Theme(zoom=1.5))
    assert window.width() * 4 == size.width() * 3
    assert not window.grab().isNull()
