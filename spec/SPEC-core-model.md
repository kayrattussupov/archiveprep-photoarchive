# Spec: core-model — V1

Модуль `archiveprep/model.py` + `archiveprep/config.py`. Зависимостей нет. Наследует стек, команды, стиль, тесты и границы из `SPEC.md`.

## Objective

Единый контракт данных, на который опираются все остальные модули. Пишется **первым и вдвоём**, потом не меняется: после 17:00 изменение полей `PhotoRecord` или колонок реестра требует согласования — иначе параллельная работа над ядром и UI разъедется.

Модуль чистый: ни ввода-вывода, ни Pillow, ни numpy, ни Streamlit. Только типы, перечисления, пороги и тексты.

## Contract: model.py

Целевой Python 3.10, поэтому перечисления объявляем как `(str, Enum)`, а не `StrEnum` (появился в 3.11). Строковые значения стабильны — они уходят в CSV и в `session.json`.

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

SCHEMA_VERSION = "1.0"


class DefectCode(str, Enum):
    """Признаки технических недостатков. ТЗ 4.2."""

    TOO_DARK = "too_dark"              # недостаточная яркость
    TOO_BRIGHT = "too_bright"          # чрезмерная яркость
    OVEREXPOSED = "overexposed"        # засветка: доля выбитых пикселей
    LOW_SHARPNESS = "low_sharpness"    # недостаточная резкость
    HEAVY_BLUR = "heavy_blur"          # сильное размытие
    LOW_DETAIL = "low_detail"          # отсутствие деталей (энтропия)
    NEAR_UNIFORM = "near_uniform"      # почти однотонное


class Category(str, Enum):
    """Три категории ТЗ 4.2. Порядок = возрастание серьёзности."""

    OK = "ok"            # 🟢 без замечаний
    REVIEW = "review"    # 🟡 требует проверки
    DEFECT = "defect"    # 🔴 есть признаки недостатков


class Decision(str, Enum):
    """ТЗ 4.4. Финальное решение всегда за пользователем."""

    UNDECIDED = "undecided"
    SELECTED = "selected"
    EXCLUDED = "excluded"


class DecisionSource(str, Enum):
    """Откуда взялось решение — нужно для decisions_log.csv и для объяснимости."""

    MANUAL = "manual"            # пользователь нажал на конкретном снимке
    BULK = "bulk"                # массовая кнопка по категории
    DUPLICATE = "duplicate"      # следствие выбора экземпляра в группе дублей
    NONE = "none"                # решения не было


class ErrorCode(str, Enum):
    """Причины, по которым файл не удалось обработать. ТЗ 4.1."""

    EMPTY_FILE = "empty_file"                    # 0 байт
    NO_IMAGE_HEADER = "no_image_header"          # UnidentifiedImageError
    TRUNCATED = "truncated"                      # OSError при полном декодировании
    UNSUPPORTED_FORMAT = "unsupported_format"    # Pillow открыл, но формат вне списка
    READ_ERROR = "read_error"                    # PermissionError, OSError при чтении
    DECODE_ERROR = "decode_error"                # всё остальное при декодировании


@dataclass(frozen=True, slots=True)
class Defect:
    """Один признак недостатка с числом и порогом — основа объяснимости."""

    code: DefectCode
    value: float
    threshold: float


@dataclass(frozen=True, slots=True)
class QualityMetrics:
    """Метрики, посчитанные на нормализованной копии (см. SPEC-core-quality)."""

    brightness_mean: float       # 0..255, среднее по яркостному каналу
    brightness_std: float        # 0..~128, СКО яркости
    overexposed_pct: float       # % пикселей со значением >= 250
    underexposed_pct: float      # % пикселей <= 5. V1: только для реестра, порога нет
    laplacian_var: float         # дисперсия отклика лапласиана
    entropy: float               # 0..8 бит, энтропия гистограммы яркости
    norm_max_side: int = 1024    # по какой длинной стороне нормализовали


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    """Группа точных дублей по SHA-256. ТЗ 4.3."""

    group_id: int
    sha256: str
    member_indices: tuple[int, ...]    # индексы PhotoRecord.index
    recommended_index: int
    reason: str                        # «больше разрешение 3323×2680»


@dataclass(slots=True)
class PhotoRecord:
    """Единица работы. Изменяемая: решения и имена дописываются по ходу."""

    index: int                   # № п/п, 1-based, стабильный порядок по имени файла
    path: Path
    original_name: str
    size_bytes: int
    sha256: str

    # 4.1 — первичная обработка
    image_format: str | None = None     # "JPEG" | "PNG" | "TIFF"
    width: int | None = None
    height: int | None = None

    # 6 — метаданные EXIF
    exif_datetime: str | None = None    # ISO 8601, "2019-05-14T10:32:07"
    date_source: str = "none"           # "exif" | "filename" | "none"
    exif_camera: str | None = None
    exif_author: str | None = None      # на наборе организаторов пуст у всех 150

    # 4.2 — качество
    metrics: QualityMetrics | None = None
    defects: tuple[Defect, ...] = ()
    category: Category = Category.OK

    # 4.3 — дубликаты
    duplicate_group_id: int | None = None
    is_duplicate_recommended: bool = False
    duplicate_note: str = ""            # «идентичен IMG_E2209358480D.jpg»

    # 4.4 — отбор
    decision: Decision = Decision.UNDECIDED
    decision_source: DecisionSource = DecisionSource.NONE

    # 4.5 / 7 — переименование и копирование
    new_name: str | None = None
    copy_sha256: str | None = None
    copy_verified: bool | None = None

    @property
    def resolution(self) -> str:
        return f"{self.width}×{self.height}" if self.width else ""

    @property
    def megapixels(self) -> float:
        return (self.width * self.height) / 1e6 if self.width and self.height else 0.0

    @property
    def extension(self) -> str:
        """Фактическое расширение с точкой, в нижнем регистре: '.jpeg' остаётся '.jpeg'."""
        return self.path.suffix.lower()
```

**Превью в `PhotoRecord` не хранится.** На 5000 файлов это гигабайты в памяти. Миниатюры выдаёт `inventory.make_thumbnail(path)` лениво, с `functools.lru_cache(maxsize=256)`; UI просит их только для видимых строк.

```python
@dataclass(frozen=True, slots=True)
class ErrorRecord:
    """Файл, который не удалось обработать. Обработка коллекции продолжается."""

    path: Path
    original_name: str
    size_bytes: int
    sha256: str | None          # считается даже для битых — нужен для пометки о дубле
    code: ErrorCode
    message: str                # человеческий текст с числами, без трейсбека
    duplicate_note: str = ""


@dataclass(slots=True)
class Collection:
    """Результат анализа папки — то, что передаётся между модулями и живёт в session_state."""

    source_dir: Path
    records: list[PhotoRecord] = field(default_factory=list)
    errors: list[ErrorRecord] = field(default_factory=list)
    duplicate_groups: list[DuplicateGroup] = field(default_factory=list)
    files_seen: int = 0       # всего файлов в папке, включая пропущенные не-кандидаты
    elapsed_sec: float = 0.0

    def by_index(self, index: int) -> PhotoRecord: ...
    def selected(self) -> list[PhotoRecord]: ...   # в порядке index


@dataclass(frozen=True, slots=True)
class Statistics:
    """ТЗ 4.7. Считается одной функцией из Collection, нигде не дублируется."""

    total: int                # файлов-кандидатов (с поддерживаемым расширением), включая битые
    processed: int            # успешно обработано
    with_defects: int         # категория DEFECT
    needs_review: int         # категория REVIEW
    duplicate_groups: int
    duplicate_files: int      # файлов состоит в группах дублей
    selected: int
    excluded: int
    undecided: int
    failed: int               # len(errors)
```

Инварианты, проверяемые тестом: `total == processed + failed`, `processed == selected + excluded + undecided` и `collection.files_seen >= total`.

**`total` — это число файлов-кандидатов, а не число файлов в папке.** `scan_folder` молча пропускает скрытые файлы, `Thumbs.db`, файлы без расширения и с неподдерживаемым расширением: записывать `readme.txt` в «ошибки обработки» было бы враньём, он и не должен был обрабатываться. Чтобы пользователь при этом не гадал, куда делись файлы, `Collection.files_seen` хранит общее число, и UI с `summary.txt` печатают обе величины: «в папке 152 файла, из них изображений 150». На наборе организаторов обе равны 150, и это проверяется тестом.

### Колонки реестра

Порядок и формулировки фиксированы здесь, а не в `registry.py` — так модуль экспорта и UI не разойдутся. Первые двенадцать — ровно пункт 4.6 ТЗ, остальные пять — бонус из пункта 6 и требования пункта 7.

```python
REGISTRY_COLUMNS: tuple[str, ...] = (
    "№ п/п",                  # 4.6
    "Исходное имя",
    "Новое имя",
    "Авторы",
    "Дата съёмки",
    "Формат",
    "Размер файла, байт",
    "Разрешение",
    "Результат проверки",
    "Выявленные недостатки",
    "Наличие дубликатов",
    "Результат отбора",
    "SHA-256 оригинала",      # 6 — контроль целостности
    "SHA-256 копии",
    "Копия сверена",
    "Источник даты",
    "Относительный путь",
)
```

## Contract: config.py

```python
@dataclass(frozen=True, slots=True)
class Thresholds:
    """Пороги качества. Калибруются; значения по умолчанию — в SPEC-core-quality."""

    brightness_dark: float = 60.0
    brightness_dark_soft: float = 85.0
    brightness_bright: float = 200.0
    overexposed_pct: float = 25.0
    overexposed_pct_soft: float = 10.0
    laplacian_blur: float = 40.0
    laplacian_soft: float = 100.0
    brightness_std_uniform: float = 20.0
    brightness_std_soft: float = 30.0
    entropy_low: float = 4.0
    entropy_low_soft: float = 5.5
    norm_max_side: int = 1024


SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".jpe", ".png", ".tif", ".tiff"}
)

ADVISORY_NOTICE = (
    "Результат проверки носит рекомендательный характер и не определяет "
    "историческую, культурную или архивную ценность фотодокумента."
)
```

Все тексты для пользователя — здесь, в двух словарях `DEFECT_LABELS: dict[DefectCode, str]` и `ERROR_LABELS: dict[ErrorCode, str]`, плюс функции сборки:

```python
def describe_defect(defect: Defect) -> str:
    """«яркость 48,6 < 60 → недостаточная яркость»"""


def describe_defects(defects: Sequence[Defect]) -> str:
    """Через «; » — то, что попадёт в колонку «Выявленные недостатки»."""


def category_label(category: Category) -> str:
    """«🟢 без замечаний» / «🟡 требует проверки» / «🔴 есть признаки недостатков»"""
```

Словари с самого начала — задел под kk/ru: добавить второй словарь дешевле, чем выковыривать строки из логики в 18:40. Сам перевод остаётся в Deferred.

## Testing

`tests/test_model.py` проверяет, что значения всех перечислений — строки и не менялись (защита от молчаливой поломки CSV и сессии), что `REGISTRY_COLUMNS` содержит ровно двенадцать колонок ТЗ 4.6 в правильном порядке, что `extension` сохраняет `.jpeg` и приводит `.JPG` к `.jpg`, что `resolution` пуст при неизвестном размере, и что инварианты `Statistics` выполняются на собранном вручную `Collection`.

## Boundaries

**Always:** добавлять поле — только с безопасным значением по умолчанию, иначе сломаются уже написанные конструкторы в других модулях.
**Ask first:** любое изменение `REGISTRY_COLUMNS` и состава полей `PhotoRecord` после 17:00.
**Never:** импортировать сюда Pillow, numpy, openpyxl или streamlit; складывать в модель вычисления; хранить в `PhotoRecord` байты изображения.

## Success Criteria

`archiveprep.model` и `archiveprep.config` импортируются за миллисекунды и без единой сторонней зависимости — проверяется тестом, который поднимает их в подпроцессе с пустым `sys.path` сверх stdlib. Все остальные модули используют только типы отсюда и нигде не заводят собственных словарей-записей.

## Out of Scope (Deferred)

Казахские строки во втором словаре. Сериализация `Collection` в `session.json`. Поле ручного ввода автора.
