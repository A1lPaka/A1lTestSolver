"""Окно программы: выбрать аватара, собрать ему ленту кадров, подобрать размер и фон. Всё видно сразу."""
from dataclasses import replace

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QFileDialog

from app.background import Background
from avatar_editor.film_strip import FilmStrip
from avatar_editor.move_pad import MovePad
from ui.area import Area
from ui.avatar import Avatar, AvatarFolder, AvatarSettings, AvatarView, Step
from ui.avatar.avatar_files import ANIMATIONS, LIMITS, MS_LIMITS, REPEAT_LIMITS, Steps, fitted_backdrop, is_color
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme
from ui.widgets import CheckBox, Label, ListBox, NumberField, Row, TextField, Win98Button
from ui.window import Win98Window

WINDOW_WIDTH = 420     # шире окон основной программы: рядом с аватаром стоят настройки, под ним лента
VIEW_WIDTH = 197       # окошко аватара такое же, как в основной программе: что обрежется здесь, обрежется и там
AVATAR_ROWS = 2
ANIMATION_ROWS = 3     # остальные анимации — прокруткой
MS_STEP = 10
SIZE_STEP = 0.25
PICTURES = "Картинки (*.png *.jpg *.jpeg *.bmp *.gif *.webp)"
ANIMATION_NAMES = ["Пробуждение, один раз", "Покой, по кругу", "Начало поиска, один раз", "Поиск, по кругу",
                   "Начало раздумий, один раз", "Раздумья, по кругу",
                   "Начало ожидания, один раз", "Ожидание помощи, по кругу",
                   "Начало ошибки, один раз", "Ошибка, по кругу", "Завершение, один раз"]    # как в ANIMATIONS


def _without_missing(settings: AvatarSettings, frames: dict) -> AvatarSettings:
    """Кадр могли удалить из папки, пока он стоял на ленте."""
    pairs = tuple(pair for pair in settings.replacements if all(frame in frames for frame in pair))
    return replace(settings, replacements=pairs, **{animation: tuple(step for step in getattr(settings, animation) if step.frame in frames)
                                for animation in ANIMATIONS})


class EditorWindow(Win98Window):
    """Пишет в папку avatars, и основная программа увидит это при следующем тесте."""

    def __init__(self, theme: Win98Theme, folder: AvatarFolder, background: Background) -> None:
        super().__init__(replace(theme, sizes=replace(theme.sizes, window_width=WINDOW_WIDTH)), "Настройки аватара")
        # Обычное окно, а не «поверх всех»: рядом рисуют в Pixelorama.
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowMinimizeButtonHint)
        self._folder = folder
        self._background = background    # запись на диск идёт в отдельном потоке
        self._saved_name = folder.chosen()
        self._avatar: Avatar | None = None
        self._changed: dict[str, AvatarSettings] = {}    # что поменяли и ещё не сохранили
        self._new_backdrops: dict[str, QImage | None] = {}    # то же про картинку фона; None — её убрали
        self._past: list[Avatar] = []                    # каким аватар был раньше, для кнопки «Отменить»
        self._last_edit = ""                             # что меняли последним, см. _change
        self._seen_pictures: set = set()                 # какие кадры лежали в папке, когда её читали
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
        self._size.changed.connect(lambda value: self._change("size", size=value))
        self._pad_label = Label(self, "Сдвиг")
        self._pad = MovePad(self)
        self._pad.moved.connect(self._move_avatar)
        self._pad.centered.connect(lambda: self._change("shift", shift_x=0, shift_y=0))
        self._back_row = Row(self)
        self._back = TextField(self._back_row, hint="#707070")
        self._back.edited.connect(self._change_background)
        self._back_row.put(Label(self._back_row, "Цвет фона"), self._back)
        self._picture_row = Row(self)
        self._pick = self._button(self._picture_row, "Картинка...", self._pick_backdrop)
        self._unpick = self._button(self._picture_row, "Убрать", lambda: self._change_backdrop(None))
        self._picture_row.put(self._pick, self._unpick, shares=(3, 2))
        self._dots = CheckBox(self, "Сеточка")
        self._dots.toggled.connect(lambda is_on: self._change("", has_dots=is_on))

    def _create_strip(self) -> None:
        self._animations_label = Label(self, "Анимация")
        self._animations = ListBox(self, ANIMATION_NAMES, rows=ANIMATION_ROWS)
        self._animations.set_items(ANIMATION_NAMES, 0)
        self._animations.selected.connect(lambda _: self._open_animation())
        self._animations.pressed_again.connect(self._play_animation)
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
        self._repeats_row = Row(self)
        self._repeats_from = NumberField(self._repeats_row, "Повторов, от", REPEAT_LIMITS)
        self._repeats_from.changed.connect(lambda count: self._change_repeats(0, round(count)))
        self._repeats_to = NumberField(self._repeats_row, "Случайно до", REPEAT_LIMITS)
        self._repeats_to.changed.connect(lambda count: self._change_repeats(1, round(count)))
        self._repeats_row.put(self._repeats_from, self._repeats_to)
        self._fill_row = Row(self)
        numbers = Row(self._fill_row)
        self._first = NumberField(numbers, "Кадры с", (0, 9999))
        self._last = NumberField(numbers, "по", (0, 9999))
        numbers.put(self._first, self._last, shares=(3, 2))
        self._add = self._button(self._fill_row, "Добавить", self._add_frames)
        self._fill = self._button(self._fill_row, "Заменить всё", self._replace_all)
        self._fill_row.put(numbers, self._add, self._fill)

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

    def open(self) -> None:
        """Сразу целиком и посередине экрана, без анимации."""
        self.show()
        free = QApplication.primaryScreen().availableGeometry()
        self.move(free.center().x() - self.width() // 2, max(free.y(), free.center().y() - self.height() // 2))

    def _move_above_tray(self) -> None:
        """Это окно стоит там, где его поставил человек."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """За заголовок окно можно перетащить. Само движение делает Windows."""
        if event.button() == Qt.MouseButton.LeftButton and self.mouse_cell(event)[1] < self.theme.sizes.title_height:
            self.windowHandle().startSystemMove()

    def _open_folder(self, name: str = "") -> None:
        """name — кого показать. Пусто — того, кого выбрали в прошлый раз."""
        names = self._folder.names()
        self._seen_pictures = self._folder.pictures()
        avatar = self._folder.load(name or self._folder.chosen())
        self._names.set_items(names, names.index(avatar.name) if avatar else -1)
        self._show(avatar)

    def _show(self, avatar: Avatar | None) -> None:
        if avatar is not None and avatar.name in self._changed:
            avatar = replace(avatar, settings=_without_missing(self._changed[avatar.name], avatar.frames))
        if avatar is not None and avatar.name in self._new_backdrops:
            avatar = replace(avatar, backdrop=self._new_backdrops[avatar.name])
        self._avatar = avatar
        self._past = []
        self._last_edit = ""
        self._view.show_avatar(avatar)
        self._strip.set_images(avatar.frames if avatar else {})
        for part in (self._size, self._pad, self._back_row, self._picture_row, self._dots, self._strip, self._fill_row, self._play):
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
        name, changed, backdrops = self._avatar.name, dict(self._changed), dict(self._new_backdrops)

        def write() -> None:
            for changed_name, settings in changed.items():
                self._folder.save(changed_name, settings)
            for changed_name, picture in backdrops.items():
                self._folder.save_backdrop(changed_name, picture)
            self._folder.choose(name)

        self._background.do(write, on_error=lambda: self._save.set_text("Не сохранилось"))
        self._changed = {}
        self._new_backdrops = {}
        self._saved_name = name
        self._refresh_save("Сохранено")

    @property
    def _has_edits(self) -> bool:
        return bool(self._changed or self._new_backdrops)

    def _refresh_save(self, done: str = "Сохранить") -> None:
        """Сохранять нечего — кнопка серая."""
        has_news = self._avatar is not None and bool(self._has_edits or self._avatar.name != self._saved_name)
        self._save.setEnabled(has_news)
        self._save.set_text(done)
        self._is_warned = False
        self._close.set_text("Закрыть")

    def collapse(self) -> None:
        """Правки не сохранены — первое нажатие только предупреждает, второе закрывает."""
        if self._has_edits and not self._is_warned:
            self._is_warned = True
            self._close.set_text("Не сохранять?")
        else:
            self.close()

    # --- правки вида ---

    def _show_look(self) -> None:
        settings = self._avatar.settings if self._avatar else AvatarSettings()
        self._size.show_value(settings.size)
        self._back.set_text(settings.background)
        has_picture = self._avatar is not None and self._avatar.backdrop is not None
        self._back.setEnabled(not has_picture)    # картинка закрывает цвет
        self._pick.set_text("Картинка...")
        self._unpick.setEnabled(has_picture)
        self._dots.set_checked(settings.has_dots)

    def _change(self, what: str, **values: object) -> None:
        """what — что меняют. Несколько правок подряд с одним what отменяются разом: удержанная стрелка, набор числа.

        Поле могли заполнить мы сами, тогда ничего не изменилось и запоминать нечего.
        """
        if self._avatar is None:
            return
        settings = replace(self._avatar.settings, **values)
        if settings != self._avatar.settings:
            if not what or what != self._last_edit:
                self._past.append(self._avatar)
            self._last_edit = what
            self._use(settings)

    def _move_avatar(self, right: int, down: int) -> None:
        settings, (low, high) = self._avatar.settings, LIMITS["shift_x"]
        self._change("shift", shift_x=min(high, max(low, settings.shift_x + right)),
                     shift_y=min(high, max(low, settings.shift_y + down)))

    def _change_background(self, text: str) -> None:
        """Пока цвет не допечатан, остаётся прежний."""
        if is_color(text):
            self._change("background", background=text)

    def _pick_backdrop(self) -> None:
        file, _ = QFileDialog.getOpenFileName(self, "Картинка для фона", "", PICTURES)
        if not file:
            return    # передумали
        picture = QImage(file)
        if picture.isNull():
            self._pick.set_text("Не открылась")
        else:
            self._change_backdrop(fitted_backdrop(picture))

    def _change_backdrop(self, picture: QImage | None) -> None:
        """В папку картинка попадёт вместе с остальными правками, по кнопке «Сохранить»."""
        self._past.append(self._avatar)
        self._last_edit = ""
        self._use_backdrop(picture)
        self._undo.setEnabled(True)

    def _use_backdrop(self, picture: QImage | None) -> None:
        self._avatar = replace(self._avatar, backdrop=picture)
        self._new_backdrops[self._avatar.name] = picture
        self._view.change_backdrop(picture)
        self._show_look()
        self._refresh_save()

    def _use(self, settings: AvatarSettings) -> None:
        self._avatar = replace(self._avatar, settings=settings)
        self._changed[self._avatar.name] = settings
        self._view.change_settings(settings)
        self._show_strip(self._strip.current)
        self._refresh_save()

    def _go_back(self) -> None:
        if self._past:
            self._last_edit = ""
            past = self._past.pop()
            if past.backdrop is not self._avatar.backdrop:
                self._use_backdrop(past.backdrop)
            if past.settings != self._avatar.settings:
                self._use(past.settings)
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
        repeated = dict(settings.replacements)    # без таких кадров на ленте повторять нечего
        self._repeats_row.setEnabled(any(step.frame in repeated for step in self._steps))
        for field, count in zip((self._repeats_from, self._repeats_to), settings.repeats_of(self._kind)):
            if field.value != count:
                field.show_value(count)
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
        elif self._kind == "idle":
            self._view.play_idle()
        else:
            self._view.play_action(self._kind.removesuffix("_start"))

    def _choose_step(self, index: int) -> None:
        """Аватар замирает на этом кадре."""
        self._show_strip(index)
        self._view.stop_on(self._steps[index].frame)

    def _change_step(self, **values: int) -> None:
        index = self._strip.current
        steps = list(self._steps)
        steps[index] = replace(steps[index], **values)
        self._change_steps(steps, index, f"{self._kind} {index} {list(values)}")

    def _change_repeats(self, side: int, count: int) -> None:
        """side: 0 — «от», 1 — «до». Число своё у каждой анимации."""
        if self._avatar is None:
            return
        settings, kind = self._avatar.settings, self._kind
        old = settings.repeats_of(kind)
        new = (count, old[1]) if side == 0 else (old[0], count)
        if new != old:    # поле могли заполнить мы сами
            self._change(f"{kind} repeats {side}", repeats={**settings.repeats, kind: new})

    def _change_steps(self, steps: list[Step], current: int, what: str = "") -> None:
        """Новая лента. current — какой кадр выбрать после этого, what — см. _change."""
        self._change(what, **{self._kind: tuple(steps)})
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

    def _asked_steps(self) -> list[Step]:
        """Кадры с такого-то по такой-то. Можно и задом наперёд: с 22 по 1."""
        first, last = round(self._first.value), round(self._last.value)
        frames = [frame for frame in sorted(self._avatar.frames) if min(first, last) <= frame <= max(first, last)]
        return [Step(frame) for frame in (frames if first <= last else reversed(frames))]

    def _add_frames(self) -> None:
        """Встают после выбранного кадра. Не выбран — в конец ленты."""
        new = self._asked_steps()
        if new:
            place = self._strip.current + 1 or len(self._steps)
            self._change_steps([*self._steps[:place], *new, *self._steps[place:]], place + len(new) - 1)
            self._view.stop_on(new[-1].frame)

    def _replace_all(self) -> None:
        new = self._asked_steps()
        if new:
            self._change_steps(new, -1)
            self._play_animation()

    # --- клавиши и возвращение в окно ---

    def changeEvent(self, event: QEvent) -> None:
        """Вернулись в окно, например из Pixelorama. Поменялись кадры — читаем их заново, правки остаются."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh_folder()

    def refresh_folder(self) -> None:
        if self._folder.pictures() != self._seen_pictures:
            names = self._folder.names()
            self._changed = {name: settings for name, settings in self._changed.items() if name in names}
            self._new_backdrops = {name: picture for name, picture in self._new_backdrops.items() if name in names}
            self._open_folder(self._avatar.name if self._avatar else "")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Z and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self._go_back()
        else:
            super().keyPressEvent(event)

    # --- расстановка ---

    def _side(self) -> list[tuple[PixelWidget, int]]:
        """Детали слева от креста, сверху вниз, и пустота под каждой."""
        gap = self.theme.sizes.gap
        return [(self._size, gap), (self._back_row, gap), (self._picture_row, gap), (self._dots, 0)]

    def _bottom(self) -> list[tuple[PixelWidget, int]]:
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        return [(self._strip_label, near), (self._strip, gap), (self._time_row, gap), (self._repeats_row, gap),
                (self._step_row, gap), (self._fill_row, 2 * gap), (self._end_row, 0)]

    def content_height(self) -> int:
        return (self.theme.sizes.avatar_height + self.theme.sizes.gap
                + sum(part.preferred_size().height + gap for part, gap in self._bottom()))

    def arrange_content(self, area: Area) -> None:
        top = area.cut_top(self.theme.sizes.avatar_height, self.theme.sizes.gap)
        self._view.place(top.cut_right(VIEW_WIDTH, 2 * self.theme.sizes.gap))
        near = self.theme.sizes.label_gap
        for label, box in ((self._names_label, self._names), (self._animations_label, self._animations)):
            cut = top.cut_top if box is self._names else top.cut_bottom
            height = label.preferred_size().height + near + box.preferred_size().height
            place = cut(height, 2 * self.theme.sizes.gap)
            label.place(place.cut_top(label.preferred_size().height, near))
            box.place(place)
        pad = self._pad.preferred_size()
        right = top.cut_right(pad.width, 2 * self.theme.sizes.gap)
        self._pad_label.place(right.cut_top(self._pad_label.preferred_size().height, near))
        self._pad.place(right.cut_top(pad.height))
        for place, parts in ((top, self._side()), (area, self._bottom())):
            for part, gap in parts:
                part.place(place.cut_top(part.preferred_size().height, gap))
