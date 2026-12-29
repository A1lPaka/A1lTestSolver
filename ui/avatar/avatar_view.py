"""Окошко с аватаром: он выезжает снизу, просыпается, потом покой по кругу. Программа ищет, ИИ думает,
нужен человек или случилась ошибка — это видно по нему."""
from collections.abc import Generator, Iterator
from dataclasses import replace
from functools import partial
from itertools import takewhile

from PySide6.QtCore import QEasingCurve, QRect, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QHideEvent, QImage, QPainter, QPaintEvent, QPixmap, QShowEvent

from ui.area import Size
from ui.avatar.avatar_files import ACTIONS, Avatar, AvatarSettings, Step
from ui.avatar.dots import with_dots
from ui.avatar.scaling import scaled
from ui.canvas import Canvas
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme

RISE_MS = 700      # сколько выезжает снизу
WAIT_MS = 1000     # показывать нечего: как часто проверять, не появилось ли
# Занятие кончилось: сколько ещё ждать нового такого же. Сколько думать, решает work_rhythm.py. Человек помог — руку опускает сразу.
ACTION_END_MS = {"error": 0, "done": 0, "call": 0, "think": 0, "search": 2000}
LONG_MS = 500      # такой долгий кадр посреди занятия — пауза: на нём можно остановиться, если пора заняться другим
HURRY = 2          # во сколько раз быстрее доигрывает прежнее, если ждёт новое занятие
URGENT = ("error", "call")    # это человеку надо увидеть поскорее
URGENT_HURRY = 4
SETTLE_MS = 100    # из покоя пора за дело: дольше этого ни один кадр прерванного движения не виден
SETTLE_STEPS = 20  # если до спокойной позы дальше, движение просто обрывается
REST_MS = 500      # сколько спокойно стоит между двумя занятиями
URGENT_REST_MS = 100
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
        self._is_resting = False      # передышка между занятиями
        self._doing = ""              # каким занятием занят; пусто — никаким или уже опускает руку
        self._is_paused = False       # стоит на паузе посреди занятия
        self._speed = 1               # во сколько раз ускорен нынешний кадр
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
        self._rise.finished.connect(self._start_moving)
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

    def change_backdrop(self, picture: QImage | None) -> None:
        self._avatar = replace(self._avatar, backdrop=picture)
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
        self._start_rising()

    def _start_rising(self) -> None:
        self._show_risen(1.0)
        self._rise.start()
        if self._avatar and self._avatar.settings.wakes_rising:
            self._start_moving()

    def _start_moving(self) -> None:
        """Обычно зовётся, когда выехал. Если уже шевелится, время кадра не сбивается."""
        if not self._timer.isActive():
            self._timer.start()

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
        self._react()

    def _end_action(self, action: str) -> None:
        self._actions.discard(action)
        self._react()

    def _react(self) -> None:
        """Занятия поменялись. Покой и паузу прерывает сразу, остальное доигрывает, но быстрее."""
        is_waiting = self._action != self._doing
        if is_waiting and (self._is_calm or self._is_paused):
            self._next_frame()
        elif self._timer.isActive() and self._hurry > self._speed and not (self._is_resting and self._hurry == HURRY):
            self._timer.setInterval(round(self._timer.remainingTime() * self._speed / self._hurry))
            self._speed = self._hurry

    @property
    def _hurry(self) -> int:
        """Во сколько раз быстрее двигаться сейчас. Своё занятие аватар всегда показывает с обычной скоростью."""
        if self._action in ("", self._doing):
            return 1
        return URGENT_HURRY if self._action in URGENT else HURRY

    def _forget_actions(self) -> None:
        for timer in self._ends.values():
            timer.stop()
        self._actions.clear()
        self._places = dict.fromkeys(ACTIONS, 0)

    @property
    def _action(self) -> str:
        """Что показывать. Раздумий не нарисовали, а идёт поиск — покажет поиск. Пусто — покой.

        Занятие кончилось раньше, чем аватар до него дошёл, — начинать его уже незачем.
        """
        return next((action for action in ACTIONS if action in self._actions
                     and (action == self._doing or not self._ends[action].isActive())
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
        self._is_calm = self._is_resting = self._is_paused = False
        self._doing = ""
        place = 0
        while self._avatar and not self.is_awake and place < len(self._avatar.settings.wake):
            yield self._hurried(self._avatar.settings.wake[place])
            place += 1
        self.is_awake = True
        place = 0
        while self._avatar:
            if self._action:
                place = yield from self._settle(place)
                if self._action:    # пока успокаивался, дело могло кончиться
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

    def _settle(self, place: int) -> Generator[tuple[int, int], None, int]:
        """Почёсывался, а пора за дело: возвращается в спокойную позу, вперёд или назад по ленте, куда ближе.

        Спокойная поза — первый кадр покоя. place — место на ленте, которое показалось бы следующим.
        Возвращает место, с которого покой потом продолжится: это снова спокойная поза.
        """
        idle = self._avatar.settings.idle
        if not idle or place == 0:
            return place
        calm, shown = idle[0].frame, (place - 1) % len(idle)
        if self._frame == calm or self._frame != idle[shown].frame:
            return shown if idle[shown].frame == calm else place
        ways = [[(shown + step * side) % len(idle) for step in range(1, len(idle) + 1)] for side in (1, -1)]
        way = min(([*takewhile(lambda index: idle[index].frame != calm, way)] for way in ways), key=len)
        if len(way) > SETTLE_STEPS:
            return place
        self._is_calm = False
        for index in way:
            yield idle[index].frame, round(min(idle[index].duration(), SETTLE_MS) / self._hurry)
        side = 1 if way == ways[0][:len(way)] else -1
        return (shown + side * (len(way) + 1)) % len(idle)

    def _act(self, action: str) -> Iterator[tuple[int, int]]:
        """Достал лупу, задумался, поднял руку или сломался. Занят, пока это не кончится, потом возвращается обратно и отдыхает."""
        self._is_calm = False
        self._doing = action
        start = self._avatar.settings.start_of(action)
        for step in start:
            yield self._hurried(step)
        if action != "search":    # строка в лупе бежит дальше с того же места, остальное каждый раз сначала
            self._places[action] = 0
        yield from self._repeat(action)
        self._doing = ""
        for step in reversed(start):
            yield self._hurried(step)
        self._is_resting = True
        idle = self._avatar.settings.idle
        yield idle[0].frame if idle else self._frame, URGENT_REST_MS if self._action in URGENT else REST_MS
        self._is_resting = False

    def _repeat(self, action: str) -> Iterator[tuple[int, int]]:
        """Лента занятия по кругу. Пора заканчивать — доигрывает до ближайшей паузы. Пауз на ленте нет — бросает сразу."""
        skipped: dict[int, int] = {}
        can_stop = True
        while True:
            steps = self._avatar.settings.loop_of(action)
            if self._action != action and (can_stop or all(step.ms < LONG_MS for step in steps)):
                return
            place = self._places[action] % len(steps)
            if place == 0:
                skipped = self._avatar.settings.skipped_repeats(action)
            step = steps[place]
            can_stop = step.ms >= LONG_MS or place in skipped    # лишний повтор — это тоже просто стоит
            if self._action != action and can_stop:
                return
            self._places[action] += 1
            self._is_paused = step.ms >= LONG_MS
            yield self._hurried(replace(step, frame=skipped.get(place, step.frame)))
            self._is_paused = False

    def _hurried(self, step: Step) -> tuple[int, int]:
        return step.frame, round(step.duration() / self._hurry)

    def _next_frame(self) -> None:
        self._frame, duration = next(self._frames)
        self._speed = self._hurry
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
        painter = QPainter(self)
        painter.setClipRect(inside)
        if self._avatar.backdrop is not None:
            backdrop = self._avatar.backdrop
            # Пиксельный рисунок увеличивается ровно в целое число раз и остаётся чётким, остальное сглаживается.
            is_even = inside.width() % backdrop.width() == 0 and inside.height() % backdrop.height() == 0
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not is_even)
            painter.drawImage(inside, backdrop)
        picture = self._picture()
        height = picture.height()
        settings, zoom = self._avatar.settings, self.theme.zoom
        left = (self.width() - picture.width()) // 2 + settings.shift_x * zoom
        top = inside.bottom() + 1 - height + settings.shift_y * zoom
        rise = inside.bottom() + 1 - top    # от нижнего края окошка, куда бы аватара ни сдвинули
        painter.drawPixmap(left, top + round(self._hidden_part * rise), picture)
        painter.end()

    # --- события Qt ---

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._start_rising()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._rise.stop()
        self._timer.stop()
