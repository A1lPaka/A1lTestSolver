"""Окно настроек: какой тест решать, по каким конспектам, какой моделью и в каком образе."""
from PySide6.QtCore import Signal

from ui.area import Area
from ui.choices import Persona, PersonaMode, SolverChoice, StartChoice, TabRow
from ui.pixel_widget import PixelWidget
from ui.theme import Win98Theme
from ui.widgets import CheckBox, CheckList, Label, ListBox, TextField, Win98Button
from ui.widgets.list_box import NOTHING_SELECTED
from ui.window import Win98Window

TAB_ROWS = 4
MODEL_ROWS = 3
AVATAR_ROWS = 3


class SettingsWindow(Win98Window):
    """Показывает списки, которые ему дали, и помнит выбор. Откуда вкладки и модели, не знает."""
    start_clicked = Signal(StartChoice)
    remembered_changed = Signal()    # сменили решателя, модель, образ или галочку аватара: их программа запоминает
    avatar_chosen = Signal(str)      # выбрали другого аватара: его имя

    def __init__(self, theme: Win98Theme, model: str, persona: Persona,
                 solver: SolverChoice = SolverChoice.MODEL, has_avatar: bool = False) -> None:
        super().__init__(theme, "A1lTestSolver")
        self._tabs: list[TabRow] = []
        self._test_id = ""
        self._note_ids: set[str] = set()
        self._models: list[str] = []
        self._model = model          # какую модель хочет человек, даже если сейчас Ollama не отвечает
        self._solver = solver
        self._create_tab_lists()
        self._create_model_list()
        self._create_persona(persona)
        self._create_avatars(has_avatar)
        self._start = Win98Button(self, "Старт")
        self._start.clicked.connect(lambda: self.start_clicked.emit(self.choice))
        self._refresh_buttons()
        self._show_needed()
        self.fit_to_content()

    def _create_tab_lists(self) -> None:
        self._test_label = Label(self, "Вкладка с тестом")
        self._test_list = ListBox(self, rows=TAB_ROWS, can_clear=True)
        self._test_list.selected.connect(self._choose_test)
        self._notes_label = Label(self, "Вкладки с конспектами")
        self._notes_list = CheckList(self, rows=TAB_ROWS)
        self._notes_list.checks_changed.connect(self._choose_notes)

    def _create_model_list(self) -> None:
        self._model_label = Label(self, "Модель")
        self._model_list = ListBox(self, rows=MODEL_ROWS)
        self._show_models()
        self._model_list.selected.connect(self._choose_model)

    def _create_persona(self, persona: Persona) -> None:
        self._persona = CheckBox(self, "Режим «в образе»", is_checked=persona.mode is PersonaMode.ON)
        self._persona.toggled.connect(self._toggle_persona)
        self._character = TextField(self, persona.character, hint="Пусто — обычная личность ИИ")
        self._character.edited.connect(self.remembered_changed)

    def _create_avatars(self, has_avatar: bool) -> None:
        self._avatar = CheckBox(self, "Аватар", is_checked=has_avatar)
        self._avatar.toggled.connect(self._toggle_avatar)
        self._avatar_list = ListBox(self, rows=AVATAR_ROWS)
        self._avatar_list.selected.connect(lambda _: self.avatar_chosen.emit(self.avatar))

    # --- что выбрано ---

    @property
    def solver(self) -> SolverChoice:
        return self._solver

    @property
    def model(self) -> str:
        return self._model

    @property
    def persona(self) -> Persona:
        return Persona(PersonaMode.ON if self._persona.is_checked else PersonaMode.OFF, self._character.text)

    @property
    def has_avatar(self) -> bool:
        """Показывать во время теста аватара вместо окна с ответами."""
        return self._avatar.is_checked

    @property
    def avatar(self) -> str:
        """Имя выбранного аватара. Пусто — список ещё не пришёл или аватаров нет."""
        index = self._avatar_list.current
        return "" if index == NOTHING_SELECTED else self._avatar_list.items[index]

    @property
    def choice(self) -> StartChoice:
        notes = tuple(tab.id for tab in self._tabs if tab.id in self._note_ids and tab.id != self._test_id)
        return StartChoice(self._test_id, notes, self._model, self.persona, self._solver)

    # --- новые списки ---

    def set_tabs(self, tabs: list[TabRow]) -> None:
        """Вкладки открылись, закрылись или сменили название. Выбор остаётся на тех же вкладках."""
        self._tabs = list(tabs)
        ids = [tab.id for tab in tabs]
        self._note_ids &= set(ids)
        if self._test_id not in ids:
            self._test_id = ""
        self._test_list.set_items([tab.name for tab in tabs],
                                  ids.index(self._test_id) if self._test_id else NOTHING_SELECTED)
        self._show_notes()
        self._refresh_buttons()

    def set_models(self, models: list[str] | None) -> None:
        """None — Ollama не отвечает."""
        self._models = list(models or [])
        self._model_label.set_text(self._model_title(models))
        self._show_models()
        self._refresh_buttons()

    def set_avatars(self, names: list[str], chosen: str) -> None:
        self._avatar_list.set_items(names, names.index(chosen) if chosen in names else NOTHING_SELECTED)
        self._refresh_height()

    def _show_models(self) -> None:
        """Google всегда первый: ему Ollama не нужна."""
        chosen = NOTHING_SELECTED
        if self._solver is SolverChoice.GOOGLE:
            chosen = 0
        elif self._model in self._models:
            chosen = self._models.index(self._model) + 1
        self._model_list.set_items([SolverChoice.GOOGLE.value, *self._models], chosen)

    @staticmethod
    def _model_title(models: list[str] | None) -> str:
        if models is None:
            return "Модель: Ollama не отвечает"
        return "Модель" if models else "Модель: в Ollama пока ни одной"

    # --- выбор человека ---

    def _choose_test(self, index: int) -> None:
        self._test_id = "" if index == NOTHING_SELECTED else self._tabs[index].id
        self._show_notes()
        self._refresh_buttons()

    def _choose_notes(self) -> None:
        tabs = self._note_tabs()
        self._note_ids = {tabs[index].id for index in self._notes_list.checked}

    def _choose_model(self, index: int) -> None:
        if index == 0:
            self._solver = SolverChoice.GOOGLE
        else:
            self._solver, self._model = SolverChoice.MODEL, self._models[index - 1]
        self._refresh_buttons()
        self.remembered_changed.emit()

    def _toggle_persona(self, is_on: bool) -> None:
        self._refresh_height()
        if is_on:
            self._character.setFocus()    # сразу можно печатать
        self.remembered_changed.emit()

    def _toggle_avatar(self) -> None:
        self._refresh_height()
        self.remembered_changed.emit()

    def _note_tabs(self) -> list[TabRow]:
        """Сам тест конспектом быть не может, поэтому во втором списке его нет."""
        return [tab for tab in self._tabs if tab.id != self._test_id]

    def _show_notes(self) -> None:
        tabs = self._note_tabs()
        self._notes_list.set_checks([tab.name for tab in tabs],
                                    {index for index, tab in enumerate(tabs) if tab.id in self._note_ids})
        self._choose_notes()    # вкладку выбрали тестом — галочка с неё снимается

    def _refresh_buttons(self) -> None:
        is_solver_ready = self._solver is SolverChoice.GOOGLE or self._model in self._models
        self._start.setEnabled(bool(self._test_id) and is_solver_ready)

    # --- расстановка ---

    def _show_needed(self) -> None:
        """Образ описывают, только когда он включён. Выбирать аватара нужно, только когда их несколько."""
        self._character.setVisible(self._persona.is_checked)
        self._avatar_list.setVisible(self._avatar.is_checked and len(self._avatar_list.items) > 1)

    def _refresh_height(self) -> None:
        """Под галочкой что-то появилось или спряталось."""
        self._show_needed()
        self.change_height()

    def _rows(self) -> list[tuple[PixelWidget, int]]:
        """Детали сверху вниз и пустота под каждой, без спрятанных. Надпись и галочка стоят ближе к своему списку."""
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        rows = [(self._test_label, near), (self._test_list, gap),
                (self._notes_label, near), (self._notes_list, gap),
                (self._model_label, near), (self._model_list, gap),
                (self._persona, near if self._persona.is_checked else gap), (self._character, gap),
                (self._avatar, gap if self._avatar_list.isHidden() else near), (self._avatar_list, gap), (self._start, 0)]
        return [(part, space) for part, space in rows if not part.isHidden()]

    def content_height(self) -> int:
        return sum(part.preferred_size().height + gap for part, gap in self._rows())

    def arrange_content(self, area: Area) -> None:
        for part, gap in self._rows():
            part.place(area.cut_top(part.preferred_size().height, gap))
