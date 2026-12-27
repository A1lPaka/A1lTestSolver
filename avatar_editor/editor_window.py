"""Окно программы: выбрать аватара, собрать ему ленту кадров, подобрать размер и фон. Всё видно сразу."""
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from app.background import Background
from avatar_editor.film_strip import FilmStrip
from ui.area import Area
from ui.avatar import Avatar, AvatarFolder, AvatarSettings, AvatarView, Step
from ui.avatar.avatar_files import LIMITS, MS_LIMITS, Steps, is_color
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme
from ui.widgets import CheckBox, Label, ListBox, NumberField, Row, TextField, Win98Button
from ui.window import Win98Window

WINDOW_WIDTH = 363     # шире окон основной программы: рядом с аватаром стоят настройки, под ним лента
VIEW_WIDTH = 197       # окошко аватара такое же, как в основной программе: что обрежется здесь, обрежется и там
AVATAR_ROWS = 4
MS_STEP = 10
SIZE_STEP = 0.25
ANIMATIONS = ("wake", "idle")
ANIMATION_NAMES = ["Пробуждение, один раз", "Покой, по кругу"]


class EditorWindow(Win98Window):
    """Пишет в папку avatars, и основная программа увидит это при следующем тесте."""

    def __init__(self, theme: Win98Theme, folder: AvatarFolder, background: Background) -> None:
        super().__init__(replace(theme, sizes=replace(theme.sizes, window_width=WINDOW_WIDTH)), "Настройки аватара")
        self._folder = folder
        self._background = background    # запись на диск идёт в отдельном потоке
        self._saved_name = folder.chosen()
        self._avatar: Avatar | None = None
        self._changed: dict[str, AvatarSettings] = {}    # что поменяли и ещё не сохранили
        self._past: list[AvatarSettings] = []            # какими настройки были раньше, для кнопки «Отменить»
        self._is_warned = False                          # уже предупредили, что правки не сохранены
        self._create_look()
        self._create_strip()
        self._create_buttons()
        self._open_folder()
        self.fit_to_content()

    # --- детали ---

    def _create_look(self) -> None:
        self._names_label = Label(self, "Аватар")
        self._names = ListBox(self, rows=AVATAR_ROWS)
        self._names.selected.connect(lambda index: self._show(self._folder.load(self._names.items[index])))
        self._view = AvatarView(self, None)
        self._size = NumberField(self, "Размер точки", LIMITS["size"], SIZE_STEP)
        self._size.changed.connect(lambda value: self._change(size=value))
        self._cut = NumberField(self, "Срезать снизу", LIMITS["cut"], 1)
        self._cut.changed.connect(lambda value: self._change(cut=round(value)))
        self._back_row = Row(self)
        self._back = TextField(self._back_row, hint="#707070")
        self._back.edited.connect(self._change_background)
        self._back_row.put(Label(self._back_row, "Цвет фона"), self._back)
        self._dots = CheckBox(self, "Сеточка")
        self._dots.toggled.connect(lambda is_on: self._change(has_dots=is_on))

    def _create_strip(self) -> None:
        self._animations_label = Label(self, "Анимация")
        self._animations = ListBox(self, ANIMATION_NAMES, rows=len(ANIMATION_NAMES))
        self._animations.set_items(ANIMATION_NAMES, 0)
        self._animations.selected.connect(lambda _: self._open_animation())
        self._strip_label = Label(self, "Лента: щёлкни по кадру или перетащи его")
        self._strip = FilmStrip(self)
        self._strip.selected.connect(self._choose_step)
        self._strip.moved.connect(self._move_step)
        self._strip.delete_pressed.connect(self._delete_step)
        self._time_row = Row(self)
        self._ms = NumberField(self._time_row, "Виден, мс", MS_LIMITS, MS_STEP)
        self._ms.changed.connect(lambda ms: self._change_step(ms=round(ms)))
        self._ms_to = NumberField(self._time_row, "Случайно до, мс", (0, MS_LIMITS[1]), MS_STEP)
        self._ms_to.changed.connect(lambda ms: self._change_step(ms_to=round(ms)))
        self._time_row.put(self._ms, self._ms_to)
        self._fill_row = Row(self)
        self._first = NumberField(self._fill_row, "Взять кадры с", (0, 9999))
        self._last = NumberField(self._fill_row, "по", (0, 9999))
        self._fill = self._button(self._fill_row, "Заменить ленту", self._fill_strip)
        self._fill_row.put(self._first, self._last, self._fill, shares=(4, 2, 4))

    def _create_buttons(self) -> None:
        self._step_row = Row(self)
        self._copy = self._button(self._step_row, "Копия", self._copy_step)
        self._delete = self._button(self._step_row, "Удалить", self._delete_step)
        self._undo = self._button(self._step_row, "Отменить", self._go_back)
        self._step_row.put(self._copy, self._delete, self._undo)
        self._end_row = Row(self)
        self._play = self._button(self._end_row, "Проиграть", self._play_animation)
        self._save = self._button(self._end_row, "Сохранить", self._save_all)
        self._close = self._button(self._end_row, "Закрыть", self.collapse)
        self._end_row.put(self._play, self._save, self._close)

    @staticmethod
    def _button(row: Row, text: str, action: object) -> Win98Button:
        button = Win98Button(row, text)
        button.clicked.connect(action)
        return button

    # --- открыть, сохранить, закрыть ---

    @property
    def avatar(self) -> Avatar | None:
        """Выбранный аватар вместе с правками."""
        return self._avatar

    def _open_folder(self) -> None:
        names = self._folder.names()
        avatar = self._folder.load_chosen()
        self._names.set_items(names, names.index(avatar.name) if avatar else -1)
        self._show(avatar)

    def _show(self, avatar: Avatar | None) -> None:
        if avatar is not None and avatar.name in self._changed:
            avatar = replace(avatar, settings=self._changed[avatar.name])
        self._avatar = avatar
        self._past = []
        self._view.show_avatar(avatar)
        self._strip.set_images(avatar.frames if avatar else {})
        for part in (self._size, self._cut, self._back_row, self._dots, self._strip, self._fill_row, self._play):
            part.setEnabled(avatar is not None)
        if avatar is not None:
            self._first.show_value(min(avatar.frames))
            self._last.show_value(max(avatar.frames))
        self._show_look()
        self._show_strip(-1)
        self._refresh_save()
        if self._view.isVisible():
            self._view.play()

    def _save_all(self) -> None:
        name, changed = self._avatar.name, dict(self._changed)

        def write() -> None:
            for changed_name, settings in changed.items():
                self._folder.save(changed_name, settings)
            self._folder.choose(name)

        self._background.do(write, on_error=lambda: self._save.set_text("Не сохранилось"))
        self._changed = {}
        self._saved_name = name
        self._refresh_save("Сохранено")

    def _refresh_save(self, done: str = "Сохранить") -> None:
        """Сохранять нечего — кнопка серая."""
        has_news = self._avatar is not None and bool(self._changed or self._avatar.name != self._saved_name)
        self._save.setEnabled(has_news)
        self._save.set_text(done)
        self._is_warned = False
        self._close.set_text("Закрыть")

    def collapse(self) -> None:
        """Правки не сохранены — первое нажатие только предупреждает, второе закрывает."""
        if self._changed and not self._is_warned:
            self._is_warned = True
            self._close.set_text("Не сохранять?")
        else:
            super().collapse()

    # --- правки вида ---

    def _show_look(self) -> None:
        settings = self._avatar.settings if self._avatar else AvatarSettings()
        self._size.show_value(settings.size)
        self._cut.show_value(settings.cut)
        self._back.set_text(settings.background)
        self._dots.set_checked(settings.has_dots)

    def _change(self, **values: object) -> None:
        """Поле могли заполнить мы сами, тогда ничего не изменилось и запоминать нечего."""
        if self._avatar is None:
            return
        settings = replace(self._avatar.settings, **values)
        if settings != self._avatar.settings:
            self._past.append(self._avatar.settings)
            self._use(settings)

    def _change_background(self, text: str) -> None:
        """Пока цвет не допечатан, остаётся прежний."""
        if is_color(text):
            self._change(background=text)

    def _use(self, settings: AvatarSettings) -> None:
        self._avatar = replace(self._avatar, settings=settings)
        self._changed[self._avatar.name] = settings
        self._view.change_settings(settings)
        self._show_strip(self._strip.current)
        self._refresh_save()

    def _go_back(self) -> None:
        if self._past:
            self._use(self._past.pop())
            self._show_look()
            self._show_strip(self._strip.current)

    # --- лента ---

    @property
    def _kind(self) -> str:
        return ANIMATIONS[self._animations.current]

    @property
    def _steps(self) -> Steps:
        return getattr(self._avatar.settings, self._kind) if self._avatar else ()

    def _show_strip(self, current: int) -> None:
        """Обновляет ленту, поля времени под ней и кнопки."""
        settings = self._avatar.settings if self._avatar else AvatarSettings()
        self._strip.show_steps(self._steps, current, settings.background)
        current = self._strip.current
        is_chosen = current >= 0
        for part in (self._time_row, self._copy, self._delete):
            part.setEnabled(is_chosen)
        self._undo.setEnabled(bool(self._past))
        if is_chosen:
            step = self._steps[current]
            for field, ms in ((self._ms, step.ms), (self._ms_to, step.ms_to)):
                if field.value != ms:    # иначе сбился бы курсор у того, кто сейчас печатает
                    field.show_value(ms)

    def _open_animation(self) -> None:
        self._show_strip(-1)
        self._play_animation()

    def _play_animation(self) -> None:
        if self._kind == "wake":
            self._view.play()
        else:
            self._view.play_idle()

    def _choose_step(self, index: int) -> None:
        """Аватар замирает на этом кадре."""
        self._show_strip(index)
        self._view.stop_on(self._steps[index].frame)

    def _change_step(self, **values: int) -> None:
        index = self._strip.current
        steps = list(self._steps)
        steps[index] = replace(steps[index], **values)
        self._change_steps(steps, index)

    def _change_steps(self, steps: list[Step], current: int) -> None:
        """Новая лента. current — какой кадр выбрать после этого."""
        self._change(**{self._kind: tuple(steps)})
        self._show_strip(current)

    def _move_step(self, old: int, new: int) -> None:
        steps = list(self._steps)
        steps.insert(new, steps.pop(old))
        self._change_steps(steps, new)

    def _copy_step(self) -> None:
        """Копия встаёт сразу после выбранного кадра."""
        index = self._strip.current
        steps = list(self._steps)
        steps.insert(index + 1, steps[index])
        self._change_steps(steps, index + 1)

    def _delete_step(self) -> None:
        index = self._strip.current
        if index >= 0:
            self._change_steps([*self._steps[:index], *self._steps[index + 1:]], index)

    def _fill_strip(self) -> None:
        """Лента из кадров с такого-то по такой-то. Можно и задом наперёд: с 22 по 1."""
        first, last = round(self._first.value), round(self._last.value)
        frames = [frame for frame in sorted(self._avatar.frames) if min(first, last) <= frame <= max(first, last)]
        if frames:
            self._change_steps([Step(frame) for frame in (frames if first <= last else reversed(frames))], -1)
            self._play_animation()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Z and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self._go_back()
        else:
            super().keyPressEvent(event)

    # --- расстановка ---

    def _side(self) -> list[tuple[PixelWidget, int]]:
        """Детали слева от аватара, сверху вниз, и пустота под каждой."""
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        return [(self._names_label, near), (self._names, gap), (self._size, near), (self._cut, near),
                (self._back_row, near), (self._dots, gap), (self._animations_label, near), (self._animations, 0)]

    def _bottom(self) -> list[tuple[PixelWidget, int]]:
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        return [(self._strip_label, near), (self._strip, gap), (self._time_row, gap), (self._step_row, gap),
                (self._fill_row, 2 * gap), (self._end_row, 0)]

    def content_height(self) -> int:
        return (self.theme.sizes.avatar_height + self.theme.sizes.gap
                + sum(part.preferred_size().height + gap for part, gap in self._bottom()))

    def arrange_content(self, area: Area) -> None:
        top = area.cut_top(self.theme.sizes.avatar_height, self.theme.sizes.gap)
        self._view.place(top.cut_right(VIEW_WIDTH, 2 * self.theme.sizes.gap))
        for place, parts in ((top, self._side()), (area, self._bottom())):
            for part, gap in parts:
                part.place(place.cut_top(part.preferred_size().height, gap))

    def _move_above_tray(self) -> None:
        """Эта программа стоит посередине экрана: в углу у часов место основной. Низ не двигается, пока окно растёт."""
        free = QApplication.primaryScreen().availableGeometry()
        full = self.preferred_size().height * self.theme.zoom
        bottom = min(free.bottom() + 1, free.center().y() + full // 2)
        self.move(free.center().x() - self.width() // 2, max(free.y(), bottom - self.height()))
