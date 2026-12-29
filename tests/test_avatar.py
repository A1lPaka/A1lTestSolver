"""Аватар: папка с кадрами и настройками, движение и программа, где собирают ленту кадров."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # окна не появляются на экране

import shutil

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit

from app.background import Background
from avatar_editor.editor_window import EditorWindow
from qt_wait import wait_for
from ui.avatar import AvatarFolder, AvatarSettings, GoogleRhythm, ModelRhythm, Step
from ui.avatar.avatar_files import AVATARS_DIR
from ui.avatar.avatar_view import READY_LIMIT
from ui.avatar.dots import with_dots
from ui.avatar_window import AvatarWindow
from ui.theme import Win98Theme

LEFT = Qt.MouseButton.LeftButton
MINE = "Agent_Avatar"


@pytest.fixture(scope="module")
def application():
    yield QApplication.instance() or QApplication([])


def draw_frames(folder, *names):
    """Кадры разной ширины: 1, 2, 3... Так видно, какой из них какой."""
    folder.mkdir(exist_ok=True)
    for width, name in enumerate(names, start=1):
        image = QImage(width, 5, QImage.Format.Format_ARGB32)
        image.fill(QColor("red"))
        image.save(str(folder / f"{name}.png"))


@pytest.fixture
def folder(application, tmp_path):
    """Копия настоящего аватара и чужой: четыре кадра прямо из Pixelorama, без настроек."""
    shutil.copytree(AVATARS_DIR / MINE, tmp_path / MINE)
    draw_frames(tmp_path / "Кот", "Кот_0001", "Кот_0002", "Кот_0003", "Кот_0004")
    (tmp_path / "Не аватар").mkdir()
    return AvatarFolder(tmp_path)


def view_of(avatar):
    window = AvatarWindow(Win98Theme())
    window.show_avatar(avatar)
    return window, window._avatar


def life(view, steps):
    seen = []
    for _ in range(steps):
        seen.append((view._frame, view._timer.interval()))
        view._next_frame()
    return seen


def frames_of(steps):
    return [step.frame for step in steps]


# --- папка ---

def test_new_avatar_plays_all_frames(folder):
    """Положили папку с кадрами и больше ничего не делали: все кадры идут по кругу."""
    assert folder.names() == [MINE, "Кот"]
    assert folder.load("нет такого").name == MINE
    cat = folder.load("Кот")
    assert cat.settings == AvatarSettings(idle=(Step(1), Step(2), Step(3), Step(4)))
    _, view = view_of(cat)
    assert life(view, 6) == [(1, 83), (2, 83), (3, 83), (4, 83), (1, 83), (2, 83)]


def test_no_avatars_is_not_an_error(application, tmp_path):
    folder = AvatarFolder(tmp_path / "нет папки")
    assert folder.names() == [] and folder.load("") is None
    window, _ = view_of(None)
    window.show()
    window.grab()
    window.close()
    EditorWindow(Win98Theme(), folder, Background()).grab()


def test_backdrop_is_not_a_frame(folder):
    """background.png — фон на всё окошко, а не кадр."""
    draw_frames(folder._path / "Кот", "background")
    cat = folder.load("Кот")
    assert list(cat.frames) == [1, 2, 3, 4] and folder.load(MINE).backdrop is None
    window, view = view_of(cat)
    view._show_risen(1.0)    # аватар ещё не выехал
    assert view.grab().toImage().pixelColor(20, 20) == QColor("red")
    window.close()


def test_settings_are_saved(folder):
    settings = AvatarSettings(size=2.0, background="#102030", has_dots=False, wake=(Step(3, 40),),
                              idle=(Step(1, 100, 200), Step(1, 50)))
    folder.save("Кот", settings)
    assert folder.load("Кот").settings == settings


@pytest.mark.parametrize("text", ["", "[]", '{"size": "много", "wake": [[1, 0], [99, 50], 5], "idle": 3, "shift_x": true}'])
def test_broken_settings_are_ignored(folder, text):
    (folder._path / "Кот" / "settings.json").write_text(text, encoding="utf-8")
    assert folder.load("Кот").settings == AvatarSettings(idle=(Step(1), Step(2), Step(3), Step(4)))


@pytest.mark.parametrize("names, widths", [
    (["к10", "к2", "к1"], {1: 3, 2: 2, 10: 1}),                       # 2 раньше 10, даже без нулей впереди
    (["стоит_1", "встал_2", "встал_1"], {1: 3, 2: 2, 3: 1}),          # два рисунка с одинаковыми номерами
    (["б", "а"], {1: 2, 2: 1}),                                       # номеров нет
])
def test_frame_order(folder, names, widths):
    draw_frames(folder._path / "Новый", *names)
    assert {number: image.width() for number, image in folder.load("Новый").frames.items()} == widths


def test_frame_saved_twice(folder):
    """Имя с нулями и без — один кадр, берётся более новый файл."""
    draw_frames(folder._path / "Новый", "к_1", "к_0001")
    os.utime(folder._path / "Новый" / "к_0001.png", (1, 1))
    assert {number: image.width() for number, image in folder.load("Новый").frames.items()} == {1: 1}


def test_nothing_above_hair(folder):
    """Кисти, которые уходят за низ холста, не должны вылезать наверху: над волосами пусто."""
    avatar = folder.load(MINE)
    bolts = {step.frame for step in avatar.settings.error} | {opened for _, opened in avatar.settings.replacements}    # молнии, наоборот, улетают вверх
    for image in (image for frame, image in avatar.frames.items() if frame not in bolts):
        assert not any(image.pixelColor(x, y).alpha() for y in range(15) for x in range(image.width()))


def test_dots_keep_shape(folder):
    clean = folder.load(MINE).frames[23]
    dotted = with_dots(clean)
    alpha = QImage.Format.Format_Alpha8
    assert dotted.convertToFormat(alpha) == clean.convertToFormat(alpha)
    assert dotted != clean.convertToFormat(dotted.format())


# --- движение ---

def test_mine_wakes_then_glances(folder):
    """Пробуждение со своими скоростями, потом влево (32), вправо (50), влево-вправо; между ними моргает (33)."""
    avatar = folder.load(MINE)
    _, view = view_of(avatar)
    wake = [(step.frame, step.ms) for step in avatar.settings.wake]
    assert not view.is_awake and life(view, 22) == wake and view.is_awake
    seen = life(view, 100)
    calm = [ms for frame, ms in seen if frame == 23 and ms > 1000]
    assert min(calm) >= 2000 and max(calm) <= 4000 and len(set(calm)) > 1
    assert [frame for frame, _ in seen if frame != 23][:7] == [32, 33, 50, 33, 32, 50, 33]


def test_without_idle_stays_as_woke(folder):
    folder.save("Кот", AvatarSettings(wake=(Step(1), Step(3))))
    _, view = view_of(folder.load("Кот"))
    assert [frame for frame, _ in life(view, 5)] == [1, 3, 3, 3, 3]


def test_search_interrupts_calm(folder):
    """Лупа: начало, по кругу, а в конце начало задом наперёд. Следующий поиск читает дальше с того же места."""
    folder.save("Кот", AvatarSettings(wake=(Step(1),), idle=(Step(1, 5000),), search_start=(Step(2), Step(3)),
                                      search=(Step(4), Step(1), Step(3))))
    _, view = view_of(folder.load("Кот"))
    view.show_action("search", True)    # ещё просыпается: сначала досыпает
    assert [frame for frame, _ in life(view, 5)] == [1, 2, 3, 4, 1]
    view.show_action("search", False)
    view.show_action("search", True)    # тут же новый поиск: лупу не убирает
    assert not view._ends["search"].isActive() and [frame for frame, _ in life(view, 2)] == [3, 4]
    view._ends["search"].timeout.emit()
    assert [frame for frame, _ in life(view, 4)] == [1, 3, 2, 1] and view._timer.interval() == 5000
    view.show_action("search", True)
    assert [frame for frame, _ in life(view, 3)] == [2, 3, 3]


def test_calm_move_is_not_cut(folder):
    """Посреди покоя пора искать: быстро возвращается в спокойную позу короткой дорогой, а потом покой начинает с неё."""
    folder.save("Кот", AvatarSettings(idle=(Step(1, 900), Step(2, 300), Step(3, 300), Step(4, 300), Step(3, 60)), search=(Step(4, 100),)))
    _, view = view_of(folder.load("Кот"))
    assert [frame for frame, _ in life(view, 2)] == [1, 2] and view._frame == 3
    view.show_action("search", True)
    assert life(view, 2) == [(2, 50), (4, 100)]
    view._end_action("search")
    assert [frame for frame, _ in life(view, 4)] == [4, 1, 1, 2]


def test_error_has_beginning(folder):
    folder.save("Кот", AvatarSettings(idle=(Step(1),), error_start=(Step(2),), error=(Step(3), Step(4))))
    _, view = view_of(folder.load("Кот"))
    view.show_action("error", True)
    assert [frame for frame, _ in life(view, 5)] == [2, 3, 4, 3, 4]


def test_no_search_frames_stays_calm(folder):
    _, view = view_of(folder.load("Кот"))
    view.show_action("search", True)
    assert [frame for frame, _ in life(view, 5)] == [1, 2, 3, 4, 1]


def test_thinking_replaces_search(folder):
    """Google задумался посреди поиска: лупу убирает, отдыхает, думает, а потом достаёт её снова."""
    folder.save("Кот", AvatarSettings(idle=(Step(1),), search_start=(Step(2),), search=(Step(3),), think=(Step(4), Step(1))))
    _, view = view_of(folder.load("Кот"))
    view.show_action("search", True)
    assert [frame for frame, _ in life(view, 3)] == [2, 3, 3]
    view.show_action("think", True)
    assert [frame for frame, _ in life(view, 4)] == [3, 2, 1, 4]
    view.show_action("think", False)
    assert view._ends["think"].isActive()    # следующий вопрос близко: пока думает
    view._ends["think"].timeout.emit()
    assert [frame for frame, _ in life(view, 4)] == [1, 1, 2, 3]


def test_search_after_thinking_starts_at_once(folder):
    """Подумал и пошёл искать: руку опускает сразу, отдыхает и достаёт лупу. Нашёл и снова думает — так же."""
    folder.save("Кот", AvatarSettings(idle=(Step(1),), search=(Step(3),), think_start=(Step(2),), think=(Step(4),)))
    _, view = view_of(folder.load("Кот"))
    view.show_action("think", True)
    assert [frame for frame, _ in life(view, 3)] == [2, 4, 4]
    view.show_action("think", False)
    view.show_action("search", True)
    assert not view._ends["think"].isActive() and [frame for frame, _ in life(view, 4)] == [4, 2, 1, 3]
    view.show_action("search", False)
    view.show_action("think", True)
    assert not view._ends["search"].isActive() and [frame for frame, _ in life(view, 4)] == [3, 1, 2, 4]


def test_mine_scratches_temple(folder):
    """Поднимает руку, чешет висок от 3 до 5 раз, держит палец сверху, моргает и чешет снова, пока думает. Опускает теми же кадрами."""
    _, view = view_of(folder.load(MINE))
    view.play_action("think")
    assert [frame for frame, _ in life(view, 5)] == [222, 223, 224, 225, 226]
    rounds = [life(view, 13) for _ in range(40)]
    assert {sum(frame == 227 for frame, _ in one) for one in rounds} == {3, 4, 5}
    assert all(one[0][0] == 227 and [frame for frame, _ in one[-3:]] == [228, 300, 228] and one[-1][1] >= 700 for one in rounds)
    view._ends["think"].timeout.emit()    # начал чесать: дочёсывает до паузы и только потом опускает руку
    end = [frame for frame, _ in life(view, 17)]
    down = end.index(226)
    assert end[down:down + 6] == [226, 225, 224, 223, 222, 23] and end[:down].count(227) >= 3 and 300 not in end


def test_calls_human_until_helped(folder):
    """Нужен человек: лупу убирает и машет по кругу. Помогли — опускает руку сразу, позовут ещё — машет сначала."""
    folder.save("Кот", AvatarSettings(idle=(Step(1),), search=(Step(3),), call_start=(Step(2),), call=(Step(4), Step(3, 4000))))
    _, view = view_of(folder.load("Кот"))
    view.show_action("search", True)
    assert [frame for frame, _ in life(view, 2)] == [3, 3]
    view.show_action("search", False)
    view.show_action("call", True)
    assert [frame for frame, _ in life(view, 6)] == [3, 1, 2, 4, 3, 4]
    assert (view._frame, view._timer.interval()) == (3, 4000)
    view.show_action("call", False)
    wait_for(lambda: view._frame == 2)    # долгую паузу не досматривает
    assert [frame for frame, _ in life(view, 3)] == [2, 1, 1]
    view.show_action("call", True)
    assert [frame for frame, _ in life(view, 3)] == [2, 4, 3]
    view._next_frame()
    view.show_action("call", False)
    view.show_action("search", True)    # помогли, и поиск идёт дальше
    assert [frame for frame, _ in life(view, 3)] == [2, 1, 3]


def test_mine_waves(folder):
    """Два взмаха, рука остаётся наверху, он моргает и смотрит по сторонам, потом снова два взмаха."""
    avatar = folder.load(MINE)
    _, view = view_of(avatar)
    view.play_action("call")
    seen = life(view, 4 + 2 * len(avatar.settings.call))
    assert [frame for frame, _ in seen[:12]] == [238, 239, 240, 241, 242, 243, 242, 243, 242, 252, 242, 253]
    pauses = [ms for frame, ms in seen if frame == 242 and ms > 1000]
    assert min(pauses) >= 2000 and max(pauses) <= 4000 and len(set(pauses)) > 1
    view.show_action("call", False)
    view._end_action("call")
    end = [frame for frame, _ in life(view, 9)]    # домахивает и опускает руку
    down = end.index(241)
    assert end[down:down + 5] == [241, 240, 239, 238, 23]


def test_error_blinks_differently(folder):
    """Моргает каждый круг случайное число раз. Лишние моргания заменяются открытыми глазами, длина круга та же."""
    folder.save("Кот", AvatarSettings(idle=(Step(1),), error=(Step(2), Step(3), Step(2), Step(3), Step(2), Step(3)),
                                      repeats={"error": (1, 2)}, replacements=((3, 4),)))
    _, view = view_of(folder.load("Кот"))
    view.play_action("error")
    seen = [frame for frame, _ in life(view, 6 * 50)]
    assert {tuple(seen[start:start + 6]) for start in range(0, len(seen), 6)} == {(2, 3, 2, 4, 2, 4), (2, 3, 2, 3, 2, 4)}


def test_mine_breaks(folder):
    """Ошибка важнее всего, даже просьбы о помощи. Зрачки кружатся, потом он моргает от 3 до 5 раз."""
    avatar = folder.load(MINE)
    _, view = view_of(avatar)
    view.play_action("call")
    life(view, 5)
    view.show_action("error", True)
    seen = [frame for frame, _ in life(view, 6 + 36 * 60)]
    start = seen.index(255)
    assert start <= 10 and 242 not in seen[start:]
    closed = dict(avatar.settings.replacements)
    rounds = [seen[place:place + 36] for place in range(start, len(seen) - 35, 36)]
    assert all(one[:3] == [255, 256, 257] for one in rounds)
    assert {sum(frame in closed for frame in one) for one in rounds} == {3, 4, 5}


def test_mine_freezes_when_done(folder):
    """Тест завершён: поднимает палец, подмигивает один раз и больше не двигается."""
    _, view = view_of(folder.load(MINE))
    view.play_action("think")
    life(view, 7)
    view.show_action("done", True)
    seen = [frame for frame, _ in life(view, 40)]
    start = seen.index(296)
    assert start <= 18 and seen[start:start + 3] == [296, 297, 298] and set(seen[start + 3:]) == {299}


def busy_cat(folder):
    """Раздумья с паузой: два движения (4, 3) и долгий кадр 2. Рука — кадр 3, покой — кадр 1."""
    folder.save("Кот", AvatarSettings(
        idle=(Step(1, 5000),), search_start=(Step(2, 80),), search=(Step(3, 80), Step(2, 80)),
        think_start=(Step(3, 80),), think=(Step(4, 200), Step(3, 200), Step(2, 2000)),
        call_start=(Step(3, 80),), call=(Step(4, 200), Step(2, 2000)), error=(Step(4, 80),)))
    return view_of(folder.load("Кот"))[1]


@pytest.mark.parametrize("action, hurry, rest", [("search", 2, 500), ("call", 4, 100), ("error", 4, 100)])
def test_finishes_faster_then_rests(folder, action, hurry, rest):
    """Ждёт новое занятие: доигрывает до паузы и опускает руку быстрее, отдыхает, а новое идёт с обычной скоростью."""
    view = busy_cat(folder)
    view.show_action("think", True)
    assert life(view, 2) == [(3, 80), (4, 200)] and view._frame == 3
    view.show_action("think", False)
    view.show_action(action, True)
    view._next_frame()
    assert life(view, 2) == [(3, 80 // hurry), (1, rest)] and view._timer.interval() == 80


def test_nothing_waits_no_hurry(folder):
    view = busy_cat(folder)
    view.show_action("think", True)
    life(view, 1)
    view._end_action("think")
    assert life(view, 5) == [(4, 200), (3, 200), (3, 80), (1, 500), (1, 5000)]


def test_only_last_action_is_shown(folder):
    """Пока опускал руку, поиск успел кончиться и начались раздумья: поиск пропускает."""
    view = busy_cat(folder)
    view.show_action("call", True)
    life(view, 1)
    view.show_action("call", False)
    view.show_action("search", True)
    view.show_action("search", False)
    view.show_action("think", True)
    assert [frame for frame, _ in life(view, 5)] == [4, 3, 1, 3, 4]


def test_missed_action_is_skipped(folder):
    """Раздумья начались и кончились, пока он опускал руку: показывать уже нечего."""
    view = busy_cat(folder)
    view.show_action("call", True)
    life(view, 1)
    view.show_action("call", False)
    view.show_action("think", True)
    view.show_action("think", False)
    assert life(view, 4)[1:] == [(3, 80), (1, 500), (1, 5000)]


def test_frame_on_screen_hurries_too(folder):
    """Кадр уже виден: ускоряется и он, а не только следующие. Дважды подряд не ускоряется."""
    view = busy_cat(folder)
    view.play_action("think")
    life(view, 1)
    view.show_action("think", False)
    view.show_action("call", True)
    assert view._timer.interval() <= 50
    left = view._timer.interval()
    view._react()
    assert view._timer.interval() == left


def test_undrawn_thinking_stays_search(folder):
    """Раздумья ещё не нарисованы: остаётся лупа, как раньше."""
    folder.save("Кот", AvatarSettings(idle=(Step(1),), search=(Step(3),)))
    _, view = view_of(folder.load("Кот"))
    view.show_action("search", True)
    view.show_action("think", True)
    assert [frame for frame, _ in life(view, 4)][1:] == [3, 3, 3]


def test_mine_reads_whole_line(folder):
    """Строка в лупе бежит до конца и начинается снова, а готовых кадров в памяти немного."""
    _, view = view_of(folder.load(MINE))
    view.play_action("search")
    seen = []
    for _ in range(171):
        seen.append(view._frame)
        view._picture()
        view._next_frame()
    assert seen == [56, 57, 58, 59, *range(60, 222), *range(60, 65)] and len(view._ready) == READY_LIMIT


def test_rises_from_below(folder):
    window, view = view_of(folder.load(MINE))
    window.bring_to_front()
    assert view._hidden_part > 0 and not view._timer.isActive()    # ещё выезжает
    assert wait_for(lambda: view._hidden_part == 0 and view._timer.isActive())
    window.close()
    assert not view._timer.isActive()


def test_wakes_while_rising(folder):
    """Аватар появляется из ничего: ждать на первом кадре, пока выедет, ему незачем."""
    folder.save("Кот", AvatarSettings(wakes_rising=True, wake=(Step(1, 60), Step(2, 60), Step(3, 5000)), idle=(Step(4),)))
    window, view = view_of(folder.load("Кот"))
    window.bring_to_front()
    assert view._hidden_part > 0 and view._timer.isActive()
    assert wait_for(lambda: view._frame == 3) and view._hidden_part > 0
    assert wait_for(lambda: view._hidden_part == 0) and view._timer.remainingTime() < 4900    # кадр не начался заново
    window.close()


# --- программа с лентой ---

@pytest.fixture
def editor(folder):
    """Открыт кот, его лента покоя: 1, 2, 3, 4."""
    folder.choose("Кот")
    background = Background()
    window = EditorWindow(Win98Theme(), folder, background)
    window.open()
    window._animations.select(1)
    yield window
    window.close()
    background.stop()


def type_text(field, text):
    edit = field.findChild(QLineEdit)
    edit.selectAll()
    QTest.keyClicks(edit, text)


def click(button):
    QTest.mouseClick(button, LEFT)


def drag(strip, start, end, is_after=False):
    """Тащит кадр мышью: на левую половину другого — перед ним, на правую — после него."""
    zoom = strip.theme.zoom
    first, second = strip._cell(start), strip._cell(end)
    side = second.width * 3 // 4 if is_after else second.width // 4
    QTest.mousePress(strip, LEFT, pos=QPoint((first.x + 20) * zoom, (first.y + 10) * zoom))
    QTest.mouseMove(strip, QPoint((second.x + side) * zoom, (second.y + 10) * zoom))
    strip.grab()
    QTest.mouseRelease(strip, LEFT, pos=QPoint((second.x + side) * zoom, (second.y + 10) * zoom))


@pytest.mark.parametrize("start, end, is_after, result, current", [
    (0, 2, False, [2, 1, 3, 4], 1), (0, 3, True, [2, 3, 4, 1], 3), (3, 0, False, [4, 1, 2, 3], 0),
    (1, 1, True, [1, 2, 3, 4], 1)])
def test_drag(editor, start, end, is_after, result, current):
    drag(editor._strip, start, end, is_after)
    assert frames_of(editor.avatar.settings.idle) == result and editor._strip.current == current


def test_long_strip_is_one_line(editor):
    """Кадров больше, чем влезает: выбранный всегда виден, а к краю можно тащить — лента поедет сама."""
    editor._names.select(0)
    editor._animations.select(0)
    strip, zoom = editor._strip, editor.theme.zoom
    wake = frames_of(editor.avatar.settings.wake)
    assert len({strip._cell(index).y for index in range(22)}) == 1 and list(strip._shown())[0] == 0
    strip.select(21)
    assert strip._shown()[-1] == 21
    bar = strip._scroll
    QTest.mouseClick(bar, LEFT, pos=QPoint(4 * zoom, 4 * zoom))    # стрелка влево
    assert strip._shown()[-1] == 20
    strip.select(20)
    start = strip._cell(20)
    QTest.mousePress(strip, LEFT, pos=QPoint((start.x + 20) * zoom, 20 * zoom))
    QTest.mouseMove(strip, QPoint(4 * zoom, 20 * zoom))
    assert wait_for(lambda: strip._scroll.position == 0, seconds=5)
    QTest.mouseRelease(strip, LEFT, pos=QPoint(4 * zoom, 20 * zoom))
    assert frames_of(editor.avatar.settings.wake)[:3] == [wake[20], *wake[:2]] and strip.current == 0
    assert not strip._edge_scroll.isActive()


def test_copy_delete_undo(editor):
    assert not editor._copy.isEnabled() and not editor._undo.isEnabled()
    editor._strip.select(1)
    assert editor._view._frame == 2 and not editor._view._timer.isActive()    # замер на выбранном кадре
    click(editor._copy)
    assert frames_of(editor.avatar.settings.idle) == [1, 2, 2, 3, 4] and editor._strip.current == 2
    editor._strip.select(0)
    QTest.keyClick(editor._strip, Qt.Key.Key_Delete)
    assert frames_of(editor.avatar.settings.idle) == [2, 2, 3, 4]
    click(editor._undo)
    QTest.keyClick(editor._strip, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert frames_of(editor.avatar.settings.idle) == [1, 2, 3, 4] and not editor._undo.isEnabled()


def test_delete_everything(editor):
    editor._strip.select(3)
    for _ in range(4):
        click(editor._delete)
    assert editor.avatar.settings.idle == () and not editor._delete.isEnabled()
    editor._play_animation()
    editor.grab()


def test_time_of_one_place(editor):
    """У копии своё время: меняется место на ленте, а не кадр."""
    editor._strip.select(0)
    click(editor._copy)
    type_text(editor._ms, "200")
    type_text(editor._ms_to, "400")
    assert editor.avatar.settings.idle[:2] == (Step(1), Step(1, 200, 400))
    type_text(editor._ms, "5")    # слишком мало: остаётся последнее подходящее
    assert editor.avatar.settings.idle[1].ms == 200


def test_repeats_are_set(editor, folder):
    """Поля работают только там, где есть что повторять. Число можно отменить и сохранить."""
    assert not editor._repeats_row.isEnabled()
    editor._names.select(0)
    editor._animations.select(9)
    assert editor._repeats_row.isEnabled() and editor._view._frame == 255
    type_text(editor._repeats_from, "1")
    type_text(editor._repeats_to, "2")
    assert editor.avatar.settings.repeats_of("error") == (1, 2) and editor.avatar.settings.repeats_of("think") == (3, 5)
    click(editor._undo)
    assert editor.avatar.settings.repeats_of("error") == (1, 5) and editor._repeats_to.value == 5
    click(editor._save)
    assert wait_for(lambda: folder.load(MINE).settings.repeats_of("error") == (1, 5))
    assert folder.load(MINE).settings == editor.avatar.settings


def test_fill_from_range(editor):
    editor._animations.select(0)
    type_text(editor._last, "2")
    click(editor._fill)
    editor._animations.select(1)
    type_text(editor._first, "4")
    click(editor._fill)
    settings = editor.avatar.settings
    assert frames_of(settings.wake) == [1, 2] and frames_of(settings.idle) == [4, 3, 2]


def test_add_frames(editor):
    """После выбранного кадра, а если не выбран — в конец."""
    type_text(editor._first, "2")
    type_text(editor._last, "3")
    click(editor._add)
    assert frames_of(editor.avatar.settings.idle) == [1, 2, 3, 4, 2, 3] and editor._strip.current == 5
    editor._strip.select(0)
    click(editor._add)
    assert frames_of(editor.avatar.settings.idle) == [1, 2, 3, 2, 3, 4, 2, 3] and editor._strip.current == 2


def press_pad(pad, x, y):
    QTest.mouseClick(pad, LEFT, pos=QPoint((x * 16 + 24) * pad.theme.zoom, (y * 16 + 24) * pad.theme.zoom))


def test_moves_everywhere(editor):
    def shift():
        return editor.avatar.settings.shift_x, editor.avatar.settings.shift_y

    before = editor._view.grab().toImage()
    for direction, result in (((1, 0), (1, 0)), ((0, 1), (1, 1)), ((0, 1), (1, 2)), ((-1, 0), (0, 2)),
                              ((-1, 0), (-1, 2)), ((0, -1), (-1, 1))):
        press_pad(editor._pad, *direction)
        assert shift() == result
    assert editor._view.grab().toImage() != before
    press_pad(editor._pad, 1, 1)    # угол креста пустой
    assert shift() == (-1, 1)
    click(editor._undo)             # весь ряд нажатий отменяется разом
    assert shift() == (0, 0) and not editor._undo.isEnabled()
    press_pad(editor._pad, 0, 1)
    press_pad(editor._pad, 0, 0)
    assert shift() == (0, 0)


def test_held_arrow_keeps_moving(editor):
    zoom = editor.theme.zoom
    QTest.mousePress(editor._pad, LEFT, pos=QPoint(40 * zoom, 24 * zoom))
    assert wait_for(lambda: editor.avatar.settings.shift_x >= 4)
    QTest.mouseRelease(editor._pad, LEFT, pos=QPoint(40 * zoom, 24 * zoom))
    assert not editor._pad._repeat.isActive()


def test_second_click_replays(editor):
    zoom = editor.theme.zoom
    editor._strip.select(2)
    assert not editor._view._timer.isActive()
    QTest.mouseClick(editor._animations, LEFT, pos=QPoint(20 * zoom, 18 * zoom))    # «Покой», он уже выбран
    assert editor._view._timer.isActive() and editor._view._frame == 1


def test_sees_new_frames(editor, folder):
    """Кадр дорисовали, а другой удалили, пока редактор открыт. Несохранённые правки остаются."""
    editor._strip.select(0)
    type_text(editor._ms, "200")
    draw_frames(folder._path / "Кот", "Кот_0005")
    (folder._path / "Кот" / "Кот_0002.png").unlink()
    editor.refresh_folder()
    assert list(editor.avatar.frames) == [1, 3, 4, 5]
    assert editor.avatar.settings.idle == (Step(1, 200), Step(3), Step(4)) and editor._save.isEnabled()
    draw_frames(folder._path / "Пёс", "Пёс_1")
    editor.refresh_folder()
    assert editor._names.items == [MINE, "Кот", "Пёс"] and editor.avatar.name == "Кот"


def test_buttons_are_equal(editor):
    buttons = [editor._copy, editor._delete, editor._undo, editor._add, editor._fill,
               editor._play, editor._save, editor._close]
    widths = [button.width() for button in buttons]
    assert max(widths) - min(widths) <= editor.theme.zoom and len({button.height() for button in buttons}) == 1


def test_look_changes_at_once(editor):
    old = editor._view._picture().width()
    type_text(editor._size, "3")
    assert editor._view._picture().width() > old
    type_text(editor._back, "#1020")
    assert editor.avatar.settings.background == "#707070"
    type_text(editor._back, "#102030")
    assert editor._view.grab().toImage().pixelColor(8, 8) == QColor("#102030")


def test_saves_every_changed_avatar(editor, folder):
    editor._strip.select(0)
    click(editor._delete)
    editor._names.select(0)
    assert frames_of(editor.avatar.settings.idle)[0] == 23
    type_text(editor._size, "3")
    click(editor._save)
    assert wait_for(lambda: folder.chosen() == MINE)
    assert frames_of(folder.load("Кот").settings.idle) == [2, 3, 4] and folder.load(MINE).settings.size == 3
    assert not editor._save.isEnabled()


def test_looking_changes_nothing(editor):
    """Просто посмотрели: кнопка серая."""
    for index in (0, 1):
        editor._names.select(index)
        editor._animations.select(0)
        editor._animations.select(1)
        editor._strip.select(2)
    assert not editor._changed and not editor._save.isEnabled()


def test_backdrop_is_picked(editor, folder, tmp_path, monkeypatch):
    """Картинка видна сразу, а в папку попадает по «Сохранить». Её можно отменить и убрать."""
    picture = QImage(400, 170, QImage.Format.Format_RGB32)    # шире окошка: берётся середина, а не сплющенная вся
    picture.fill(QColor("red"))
    for x in range(110, 290):
        for y in range(170):
            picture.setPixelColor(x, y, QColor("blue"))
    file = str(tmp_path / "моя.png")
    picture.save(file)
    saved = tmp_path / "Кот" / "background.png"
    corner = lambda: editor._view.grab().toImage().pixelColor(30, 30)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (file, ""))
    click(editor._pick)
    assert corner() == QColor("blue") and not saved.exists() and not editor._back.isEnabled()
    click(editor._undo)
    assert corner() == QColor("#707070") and editor._back.isEnabled() and not editor._unpick.isEnabled()
    click(editor._pick)
    click(editor._save)
    assert wait_for(saved.exists) and folder.load("Кот").backdrop.width() == 193
    click(editor._unpick)
    click(editor._save)
    assert wait_for(lambda: not saved.exists())
    (tmp_path / "плохая.png").write_text("не картинка")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(tmp_path / "плохая.png"), ""))
    click(editor._pick)
    assert editor.avatar.backdrop is None and not editor._has_edits


def test_warns_before_losing_changes(editor):
    editor._dots.set_checked(False)
    click(editor._close)
    assert editor.isVisible()
    click(editor._close)
    assert not editor.isVisible()


def test_model_searches_only_for_real():
    """Считает — думает, сколько бы новостей ни было. Лупа только на время поиска, и помощь человека её не сбивает."""
    seen = []
    rhythm = ModelRhythm(lambda action, is_on: seen.append((action, is_on)))
    rhythm.hear_news()
    rhythm.hear_news()
    assert seen == [("think", True)]
    rhythm.set_searching(True)
    rhythm.hear_news()
    assert seen[1:] == [("think", False), ("search", True)]
    rhythm.stop()
    rhythm.hear_news()
    assert seen[3:] == [("search", False), ("search", True)]
    rhythm.set_searching(False)
    rhythm.hear_news()
    rhythm.stop()
    assert seen[5:] == [("search", False), ("think", True), ("think", False)]


def test_thinks_only_when_quiet(application):
    """Лупа, пока что-то происходит. Две секунды тишины — раздумье, и длится оно не меньше положенного."""
    seen = []
    rhythm = GoogleRhythm(application, lambda action, is_on: seen.append((action, is_on)))
    rhythm.hear_news()
    rhythm.hear_news()
    assert seen == [("search", True)] and rhythm._quiet.isActive()
    rhythm._quiet.timeout.emit()
    rhythm.hear_news()    # ответ пришёл сразу: руку не дёргает, додумывает
    assert seen[1:] == [("think", True)] and rhythm._min_think.isActive()
    rhythm._min_think.stop()
    rhythm._min_think.timeout.emit()
    assert seen[2:] == [("think", False)] and rhythm._quiet.isActive()
    rhythm._quiet.timeout.emit()
    rhythm._min_think.stop()
    rhythm._min_think.timeout.emit()    # новостей нет — думает дальше
    assert seen[3:] == [("think", True)]
    rhythm.hear_news()
    assert seen[4:] == [("think", False)]
    rhythm.stop()
    rhythm.stop()
    assert seen[5:] == [("search", False)] and not rhythm._quiet.isActive()
