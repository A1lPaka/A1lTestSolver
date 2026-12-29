"""Окошко с аватаром: он выезжает снизу, просыпается, потом покой по кругу. Программа ищет, ИИ думает,
нужен человек или случилась ошибка — это видно по нему."""
from collections.abc import Iterator
from dataclasses import replace
from functools import partial

from PySide6.QtCore import QEasingCurve, QRect, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QHideEvent, QPainter, QPaintEvent, QPixmap, QShowEvent

from ui.area import Size
from ui.avatar.avatar_files import ACTIONS, Avatar, AvatarSettings
from ui.avatar.dots import with_dots
from ui.avatar.scaling import scaled
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme

RISE_MS = 700      # сколько выезжает снизу
WAIT_MS = 1000     # показывать нечего: как часто проверять, не появилось ли
# Занятие кончилось: сколько ещё ждать нового такого же, иначе аватар дёргался бы на каждом вопросе. Человек помог — руку опускает сразу.
ACTION_END_MS = {"error": 0, "done": 0, "call": 0, "think": 2000, "search": 2000}
LONG_MS = 500      # такой долгий кадр посреди занятия не досматривает, если пора заняться другим
READY_LIMIT = 80   # сколько готовых кадров помнить: в поиске их сотни, а новый готовится за пару миллисекунд
USUAL_ZOOM = 2     # точка окна при масштабе Windows 100 %: для него указан размер в настройках аватара



class AvatarView(PixelWidget):
    """Вдавленное окошко с однотонным фоном. Что не влезло, обрезает рамка."""

    def __init__(self, parent: PixelWidget, avatar: Avatar | None) -> None:
        """None — аватаров нет, окошко останется пустым."""
        super().__init__(parent)
        self._avatar: Avatar | None = None
        self._ready: dict[int, QPixmap] = {}    # кадры нужного размера: каждый готовится, когда понадобился впервые
        self._frame = 0                         # номер кадра, который сейчас виден
        self.is_awake = False
        self._is_calm = False         # сейчас покой, его можно прервать
        self._doing = ""              # какое занятие сейчас идёт по кругу; пусто — никакое
        self._actions: set[str] = set()              # чем сейчас занят, из ACTIONS
        self._places = dict.fromkeys(ACTIONS, 0)     # докуда дошла лента: поиск в следующий раз продолжит с этого места
        self._ends = {action: QTimer(self, singleShot=True, interval=ACTION_END_MS[action]) for action in ACTIONS}
        for action, timer in self._ends.items():
            timer.timeout.connect(partial(self._end_action, action))
        self._timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._next_frame)
        self._hidden_part = 0.0    # какая доля роста ещё не выехала
        self._rise = QVariantAnimation(self, startValue=1.0, endValue=0.0, duration=RISE_MS)
        self._rise.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._rise.valueChanged.connect(self._show_risen)
        self._rise.finished.connect(self._timer.start)    # шевелиться начинает, когда выехал
        self.show_avatar(avatar)

    # --- кого и как показывать ---

    def show_avatar(self, avatar: Avatar | None) -> None:
        self._avatar = avatar
        self._ready = {}
        self._forget_actions()
        self.wake_up()

    def change_settings(self, settings: AvatarSettings) -> None:
        """Меняет вид на ходу, анимация не прерывается."""
        old, self._avatar = self._avatar.settings, replace(self._avatar, settings=settings)
        if (old.size, old.has_dots) != (settings.size, settings.has_dots):
            self._ready = {}
        self.update()

    def apply_theme(self, theme: Win98Theme) -> None:
        is_resized = theme.zoom != self.theme.zoom
        super().apply_theme(theme)
        if is_resized:
            self._ready = {}
            self.wake_up()

    def preferred_size(self) -> Size:
        return Size(self.theme.sizes.window_width, self.theme.sizes.avatar_height)

    def _picture(self) -> QPixmap:
        if self._frame not in self._ready:
            if len(self._ready) >= READY_LIMIT:
                del self._ready[next(iter(self._ready))]    # самый старый
            image, settings = self._avatar.frames[self._frame], self._avatar.settings
            self._ready[self._frame] = scaled(with_dots(image) if settings.has_dots else image,
                                              settings.size * self.theme.zoom / USUAL_ZOOM)
        return self._ready[self._frame]

    # --- движение ---

    def wake_up(self, is_awake: bool = False) -> None:
        """Начать с пробуждения или, если уже проснулся, с покоя. Пока аватара не видно, он ждёт на первом кадре."""
        self.is_awake = is_awake
        self._frames = self._live()
        self._next_frame()

    def play(self) -> None:
        """Показать всё с самого начала: выезжает снизу и просыпается."""
        self._timer.stop()
        self._forget_actions()
        self.wake_up()
        self._show_risen(1.0)
        self._rise.start()

    def play_idle(self) -> None:
        """Сразу покой, без пробуждения."""
        self._forget_actions()
        self._play_awake()

    def play_action(self, action: str) -> None:
        """Сразу занятие из ACTIONS: начало, а потом сама лента."""
        self._forget_actions()
        self._actions.add(action)
        self._play_awake()

    def _play_awake(self) -> None:
        self._rise.stop()
        self._show_risen(0.0)
        self.wake_up(is_awake=True)
        self._timer.start()

    def show_action(self, action: str, is_on: bool) -> None:
        """Занятие началось или кончилось. Ещё не проснулся — сначала проснётся. Конец не сразу: вдруг тут же снова."""
        if not is_on:
            self._ends[action].start()
            return
        self._ends[action].stop()
        self._actions.add(action)
        for other, timer in self._ends.items():
            if timer.isActive():    # подумал и пошёл искать: прежнее занятие кончилось, ждать его больше незачем
                timer.stop()
                self._actions.discard(other)
        if self._is_calm and self._action:
            self._next_frame()    # не ждёт, пока кончится долгий кадр покоя
        else:
            self._leave_long_frame()

    def _end_action(self, action: str) -> None:
        self._actions.discard(action)
        self._leave_long_frame()

    def _leave_long_frame(self) -> None:
        """Стоит с поднятой рукой, а человек уже помог: ждать, пока кончится пауза, незачем."""
        if self._doing and self._doing != self._action and self._timer.interval() >= LONG_MS:
            self._next_frame()

    def _forget_actions(self) -> None:
        for timer in self._ends.values():
            timer.stop()
        self._actions.clear()
        self._places = dict.fromkeys(ACTIONS, 0)

    @property
    def _action(self) -> str:
        """Что показывать. Раздумий не нарисовали, а идёт поиск — покажет поиск. Пусто — покой."""
        return next((action for action in ACTIONS if action in self._actions
                     and self._avatar and self._avatar.settings.loop_of(action)), "")

    def stop_on(self, frame: int) -> None:
        """Замереть на кадре, чтобы его рассмотреть."""
        self._rise.stop()
        self._timer.stop()
        self._frame = frame
        self._show_risen(0.0)

    def _live(self) -> Iterator[tuple[int, int]]:
        """Вся его жизнь: номер кадра и сколько миллисекунд он виден. Проснулся, а дальше покой, который прерывают занятия.

        Ленту в редакторе меняют на ходу, поэтому она каждый раз берётся из настроек заново.
        """
        self._is_calm = False
        self._doing = ""
        place = 0
        while self._avatar and not self.is_awake and place < len(self._avatar.settings.wake):
            step = self._avatar.settings.wake[place]
            yield step.frame, step.duration()
            place += 1
        self.is_awake = True
        place = 0
        while self._avatar:
            if self._action:
                yield from self._act(self._action)
                continue
            self._is_calm = True
            idle = self._avatar.settings.idle
            if idle:
                step = idle[place % len(idle)]
                yield step.frame, step.duration()
                place += 1
            else:    # покоя нет: остаётся на том кадре, где проснулся
                yield self._frame if self._frame in self._avatar.frames else next(iter(self._avatar.frames)), WAIT_MS
        while True:
            yield 0, WAIT_MS    # аватаров нет

    def _act(self, action: str) -> Iterator[tuple[int, int]]:
        """Достал лупу, задумался, поднял руку или сломался. Занят, пока это не кончится, потом возвращается обратно."""
        self._is_calm = False
        start = self._avatar.settings.start_of(action)
        for step in start:
            yield step.frame, step.duration()
        if action != "search":    # строка в лупе бежит дальше с того же места, остальное каждый раз сначала
            self._places[action] = 0
        self._doing = action
        skipped: dict[int, int] = {}
        while self._action == action:
            steps = self._avatar.settings.loop_of(action)
            place = self._places[action] % len(steps)
            if place == 0:
                skipped = self._avatar.settings.skipped_repeats(steps)
            step = steps[place]
            self._places[action] += 1
            yield skipped.get(place, step.frame), step.duration()
        self._doing = ""
        for step in reversed(start):
            yield step.frame, step.duration()

    def _next_frame(self) -> None:
        self._frame, duration = next(self._frames)
        self._timer.setInterval(duration)
        self.update()

    def _show_risen(self, hidden_part: float) -> None:
        self._hidden_part = hidden_part
        self.update()

    # --- вид ---

    def draw(self, canvas: Canvas) -> None:
        settings = self._avatar.settings if self._avatar else AvatarSettings()
        canvas.fill(self.cells, settings.background)
        canvas.sunken(self.cells)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Аватар стоит на нижнем краю посередине, плюс сдвиг из настроек. Точки у него свои, поэтому рисуем в пикселях экрана."""
        super().paintEvent(event)
        if self._avatar is None:
            return
        border = self.theme.sizes.border * self.theme.zoom
        inside: QRect = self.rect().adjusted(border, border, -border, -border)
        picture = self._picture()
        height = picture.height()
        settings, zoom = self._avatar.settings, self.theme.zoom
        left = (self.width() - picture.width()) // 2 + settings.shift_x * zoom
        top = inside.bottom() + 1 - height + settings.shift_y * zoom
        painter = QPainter(self)
        painter.setClipRect(inside)
        painter.drawPixmap(left, top + round(self._hidden_part * height), picture)
        painter.end()

    # --- события Qt ---

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._show_risen(1.0)
        self._rise.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._rise.stop()
        self._timer.stop()
