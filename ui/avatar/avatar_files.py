"""Аватары на диске: у каждого своя папка с кадрами и файлом настроек. Как их добавлять, написано в avatars/README.md."""
import json
import logging
import random
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage

AVATARS_DIR = Path(__file__).parents[2] / "avatars"
SETTINGS_FILE = "settings.json"
BACKDROP_FILE = "background.png"    # картинка фона, если одного цвета мало; кадром не считается
BACKDROP_SHAPE = 193, 170            # окошко аватара без рамки, в точках рисунка
BACKDROP_ZOOM = 4                    # крупнее точка окна не бывает, и картинка подробнее не нужна
CHOSEN_FILE = "chosen.txt"    # имя аватара, которого показывать; личный выбор, в git не попадает
USUAL_MS = 83                 # 12 кадров в секунду, как в Pixelorama

# Наименьшее и наибольшее значение каждого числа.
LIMITS = {"size": (0.25, 6.0), "shift_x": (-200, 200), "shift_y": (-200, 200)}
REPEAT_LIMITS = (0, 6)
MS_LIMITS = (10, 60_000)
USUAL_REPEATS = (3, 5)

ACTIONS = ("error", "done", "call", "think", "search")    # чем аватар бывает занят: если сразу несколькими делами, показывается первое
# ленты кадров в настройках
ANIMATIONS = ("wake", "idle", "search_start", "search", "think_start", "think", "call_start", "call",
              "error_start", "error", "done_start")


@dataclass(frozen=True)
class Step:
    """Одно место на ленте: какой кадр и сколько миллисекунд он виден. Один кадр может стоять в нескольких местах."""
    frame: int
    ms: int = USUAL_MS
    ms_to: int = 0    # больше ms — каждый раз случайно, от ms до ms_to

    @property
    def is_random(self) -> bool:
        return self.ms_to > self.ms

    def duration(self) -> int:
        return random.randint(self.ms, self.ms_to) if self.is_random else self.ms


Steps = tuple[Step, ...]


@dataclass(frozen=True)
class AvatarSettings:
    """Как показывать аватара. Чего нет в файле, берётся отсюда."""
    size: float = 1.5                   # сколько пикселей экрана занимает точка рисунка при масштабе Windows 100 %
    background: str = "#707070"
    has_dots: bool = True               # сеточка из точек, как в Windows 98
    wakes_rising: bool = False          # просыпается, пока выезжает; иначе сначала выезжает, потом просыпается
    shift_x: int = 0                    # на сколько точек окна сдвинуть вправо; меньше нуля — влево
    shift_y: int = 0                    # то же вниз; меньше нуля — вверх
    wake: Steps = ()                    # пробуждение: один раз в начале
    idle: Steps = ()                    # покой: по кругу
    search_start: Steps = ()            # начинает искать в интернете: один раз, а в конце то же самое задом наперёд
    search: Steps = ()                  # ищет: по кругу
    think_start: Steps = ()             # задумывается: тоже один раз, а в конце задом наперёд
    think: Steps = ()                   # думает: по кругу
    call_start: Steps = ()              # поднимает руку, чтобы позвать человека; в конце задом наперёд
    call: Steps = ()                    # ждёт с поднятой рукой и иногда машет: по кругу
    error_start: Steps = ()             # ломается: один раз
    error: Steps = ()                   # тест прервался ошибкой: по кругу, пока окно не закроют
    done_start: Steps = ()              # тест завершён: один раз, и остаётся на последнем кадре
    # Сколько повторов сыграть за круг: каждый раз случайно, от и до. У каждого занятия из ACTIONS своё.
    repeats: dict[str, tuple[int, int]] = field(default_factory=dict)
    # Кадр, который может повторяться, например моргание, и чем его заменить. Лишний повтор показывается заменой,
    # поэтому длина круга та же и всё остальное движется без рывков.
    replacements: tuple[tuple[int, int], ...] = ()

    def start_of(self, action: str) -> Steps:
        """action — одно из ACTIONS."""
        return getattr(self, f"{action}_start")

    def loop_of(self, action: str) -> Steps:
        """По кругу нечего — стоит на последнем кадре начала. Пусто — этого действия у аватара нет."""
        return getattr(self, action, ()) or self.start_of(action)[-1:]

    def repeats_of(self, action: str) -> tuple[int, int]:
        return self.repeats.get(action, USUAL_REPEATS)

    def skipped_repeats(self, action: str) -> dict[int, int]:
        """Решает, сколько повторов будет на этом круге. Лишние: место на ленте — кадр, который показать вместо."""
        instead = dict(self.replacements)
        repeats = [(place, instead[step.frame]) for place, step in enumerate(self.loop_of(action))
                   if step.frame in instead]
        low, high = self.repeats_of(action)
        count = random.randint(low, max(low, high))
        return dict(repeats[count:])


@dataclass(frozen=True)
class Avatar:
    name: str
    settings: AvatarSettings
    frames: dict[int, QImage] = field(repr=False)    # номер из имени файла — рисунок
    backdrop: QImage | None = field(default=None, repr=False)    # фон картинкой: растягивается на всё окошко


class AvatarFolder:
    """Папка avatars: что в ней есть, прочитать, сохранить настройки."""

    def __init__(self, path: Path = AVATARS_DIR) -> None:
        self._path = path

    def names(self) -> list[str]:
        """Аватаром считается папка, где лежит хотя бы один PNG."""
        return sorted({file.parent.name for file in self._path.glob("*/*.png") if file.name != BACKDROP_FILE})

    def pictures(self) -> set[tuple[Path, float]]:
        """Все кадры всех аватаров и когда их сохранили: так видно, что в папке что-то поменялось."""
        return {(file, file.stat().st_mtime) for file in self._path.glob("*/*.png")}

    def chosen(self) -> str:
        """Пусто — ещё не выбирали."""
        try:
            return (self._path / CHOSEN_FILE).read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return ""

    def choose(self, name: str) -> None:
        (self._path / CHOSEN_FILE).write_text(name, encoding="utf-8")

    def choices(self) -> tuple[list[str], str]:
        """Имена всех аватаров и кого показывать: выбранного, а если его нет, то первого."""
        names, chosen = self.names(), self.chosen()
        return names, chosen if chosen in names else next(iter(names), "")

    def load(self, name: str) -> Avatar | None:
        """Нет такого аватара — берётся первый. None — аватаров нет совсем."""
        names = self.names()
        if not names:
            return None
        name = name if name in names else names[0]
        files = find_frames(self._path / name)
        with ThreadPoolExecutor() as threads:    # PNG распаковываются одновременно
            frames = dict(zip(files, threads.map(_read_picture, files.values())))
        backdrop = self._path / name / BACKDROP_FILE
        return Avatar(name, self._read_settings(self._path / name / SETTINGS_FILE, list(frames)), frames,
                      _read_picture(backdrop) if backdrop.exists() else None)

    def save(self, name: str, settings: AvatarSettings) -> None:
        saved = asdict(settings)
        for animation in ANIMATIONS:
            saved[animation] = [[step.frame, step.ms, step.ms_to] if step.is_random else [step.frame, step.ms]
                                for step in getattr(settings, animation)]
        text = json.dumps(saved, ensure_ascii=False, indent=2)
        text = re.sub(r"\[[^\[\]]*\]", lambda found: re.sub(r"\s+", " ", found[0]), text)    # один кадр — одна строка
        (self._path / name / SETTINGS_FILE).write_text(text + "\n", encoding="utf-8")

    def save_backdrop(self, name: str, picture: QImage | None) -> None:
        """Фон картинкой. None — убрать картинку, останется цвет."""
        file = self._path / name / BACKDROP_FILE
        if picture is None:
            file.unlink(missing_ok=True)
            return
        unfinished = file.with_suffix(".tmp")    # пока картинка пишется, прежняя цела
        if not picture.save(str(unfinished), "PNG"):
            raise OSError(f"Не записалась картинка фона: {file}")
        unfinished.replace(file)

    @staticmethod
    def _read_settings(file: Path, frames: list[int]) -> AvatarSettings:
        saved = {}
        try:
            saved = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass    # новый аватар
        except (OSError, ValueError):
            logging.exception("Не прочитались настройки аватара: %s", file)
        return _checked(saved if isinstance(saved, dict) else {}, frames)


def find_frames(folder: Path) -> dict[int, Path]:
    """Кадры по порядку. Номер — цифры в конце имени, как их ставит Pixelorama: «Кот_0001.png», «Кот_0002.png».

    Номера не у всех или повторяются у разных рисунков («встал_1», «сел_1») — тогда просто по порядку имён.
    """
    newest: dict[tuple[str, int], Path] = {}
    for file in folder.glob("*.png"):
        if file.name == BACKDROP_FILE:
            continue
        found = re.fullmatch(r"(.*?)(\d+)", file.stem)
        key = (found[1], int(found[2])) if found else (file.stem, -1)
        # «Кот_1» и «Кот_0001» — один и тот же кадр, сохранённый дважды. Нужен новый.
        if key not in newest or file.stat().st_mtime > newest[key].stat().st_mtime:
            newest[key] = file
    keys = sorted(newest)
    numbers = [number for _, number in keys]
    if -1 in numbers or len(set(numbers)) < len(numbers):
        return {place: newest[key] for place, key in enumerate(keys, start=1)}
    return {key[1]: newest[key] for key in sorted(keys, key=lambda key: key[1])}


def fitted_backdrop(picture: QImage) -> QImage:
    """Вырезает середину по форме окошка, чтобы картинку не сплющило, а большую ещё и уменьшает."""
    width, height = BACKDROP_SHAPE
    scale = min(picture.width() / width, picture.height() / height)
    size = QSize(max(1, round(width * scale)), max(1, round(height * scale)))
    corner = QPoint((picture.width() - size.width()) // 2, (picture.height() - size.height()) // 2)
    cut = picture.copy(QRect(corner, size))
    largest = QSize(width, height) * BACKDROP_ZOOM
    if size.width() <= largest.width():
        return cut
    return cut.scaled(largest, mode=Qt.TransformationMode.SmoothTransformation)


def is_color(text: str) -> bool:
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}", text)) and QColor(text).isValid()


def _checked(saved: dict, frames: list[int]) -> AvatarSettings:
    """Файл могли править руками: неподходящее значение ничего не ломает, вместо него берётся обычное."""
    good = {}
    for one in fields(AvatarSettings):
        value = saved.get(one.name)
        if one.name in LIMITS:
            low, high = LIMITS[one.name]
            if type(value) in (int, float) and low <= value <= high:
                good[one.name] = type(one.default)(value)
        elif one.name in ANIMATIONS:
            good[one.name] = _checked_steps(value, frames)
        elif one.name == "repeats":
            low, high = REPEAT_LIMITS
            good[one.name] = {action: tuple(pair) for action, pair in (value if isinstance(value, dict) else {}).items()
                              if action in ACTIONS and isinstance(pair, list) and len(pair) == 2
                              and all(type(count) is int and low <= count <= high for count in pair)}
        elif one.name == "replacements":
            good[one.name] = tuple(tuple(pair) for pair in (value if isinstance(value, list) else [])
                                   if isinstance(pair, list) and len(pair) == 2 and all(frame in frames for frame in pair))
        elif one.name == "background":
            if isinstance(value, str) and is_color(value):
                good[one.name] = value
        elif isinstance(value, bool):
            good[one.name] = value
    if not good["wake"] and not good["idle"]:    # новый аватар: пусть сразу шевелится
        good["idle"] = tuple(Step(frame) for frame in frames)
    return AvatarSettings(**good)


def _checked_steps(value: object, frames: list[int]) -> Steps:
    """Пропускает места, где время неправильное или такого кадра в папке больше нет."""
    low, high = MS_LIMITS
    return tuple(Step(*step) for step in (value if isinstance(value, list) else [])
                 if isinstance(step, list) and len(step) in (2, 3) and all(type(number) is int for number in step)
                 and step[0] in frames and all(low <= ms <= high for ms in step[1:]))


def _read_picture(file: Path) -> QImage:
    image = QImage(str(file))
    if image.isNull():
        logging.error("Не открылся кадр аватара: %s", file)
        image = QImage(1, 1, QImage.Format.Format_RGBA8888)
        image.fill(0)
    return image
