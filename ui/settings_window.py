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
MODES = list(PersonaMode)


class SettingsWindow(Win98Window):
    """Показывает списки, которые ему дали, и помнит выбор. Откуда вкладки и модели, не знает."""
    start_clicked = Signal(StartChoice)
    remembered_changed = Signal()    # сменили решателя, модель, образ или аватара: их программа запоминает до следующего раза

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
        self._start = Win98Button(self, "Старт")
        self._start.clicked.connect(lambda: self.start_clicked.emit(self.choice))
        self._avatar = CheckBox(self, "Аватар", is_checked=has_avatar)
        self._avatar.toggled.connect(self.remembered_changed)
        self._refresh_buttons()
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
        self._persona_label = Label(self, "Режим «в образе»")
        self._persona_list = ListBox(self, [mode.value for mode in MODES], rows=len(MODES))
        self._persona_list.select(MODES.index(persona.mode))
        self._persona_list.selected.connect(self._change_persona)
        self._character = TextField(self, persona.character, hint="Пусто — обычная личность ИИ")
        self._character.edited.connect(self._change_persona)

    # --- что выбрано ---

    @property
    def solver(self) -> SolverChoice:
        return self._solver

    @property
    def model(self) -> str:
        return self._model

    @property
    def persona(self) -> Persona:
        return Persona(MODES[self._persona_list.current], self._character.text)

    @property
    def has_avatar(self) -> bool:
        """Показывать во время теста аватара вместо окна с ответами."""
        return self._avatar.is_checked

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

    def _change_persona(self) -> None:
        """Образ описывают в поле, поэтому без образа оно неактивно."""
        self._refresh_buttons()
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
        self._character.setEnabled(self.persona.mode is PersonaMode.ON)
        is_solver_ready = self._solver is SolverChoice.GOOGLE or self._model in self._models
        self._start.setEnabled(bool(self._test_id) and is_solver_ready)

    # --- расстановка ---

    def _rows(self) -> list[tuple[PixelWidget, int]]:
        """Детали сверху вниз и пустота под каждой. Надпись стоит ближе к своему списку."""
        gap, near = self.theme.sizes.gap, self.theme.sizes.label_gap
        return [(self._test_label, near), (self._test_list, gap),
                (self._notes_label, near), (self._notes_list, gap),
                (self._model_label, near), (self._model_list, gap),
                (self._persona_label, near), (self._persona_list, near), (self._character, gap),
                (self._avatar, gap), (self._start, 0)]

    def content_height(self) -> int:
        return sum(part.preferred_size().height + gap for part, gap in self._rows())

    def arrange_content(self, area: Area) -> None:
        for part, gap in self._rows():
            part.place(area.cut_top(part.preferred_size().height, gap))
