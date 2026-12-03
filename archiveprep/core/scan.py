"""Опись исходной папки: что за файлы, целы ли они и что о них известно.

Для каждого файла: размер, SHA-256, фактический формат, разрешение, EXIF
(дата съёмки, камера, автор) и превью. Файл, который не читается или
не декодируется, не останавливает обработку: он попадает в ошибки с причиной.

Исходная папка только на чтение: файлы открываются в режиме 'rb',
модуль ничего в ней не создаёт и не меняет.
"""

from __future__ import annotations

import hashlib
import io
import re
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from archiveprep.config import (
    ANALYSIS_MAX_SIDE,
    HASH_CHUNK_BYTES,
    HEADER_CHECK_BYTES,
    SUPPORTED_EXTENSIONS,
    THUMBNAIL_JPEG_QUALITY,
    THUMBNAIL_MAX_SIDE,
)

# Теги EXIF, которые читаем. Числа из стандарта EXIF 2.3 / TIFF 6.0.
TAG_MAKE = 0x010F
TAG_MODEL = 0x0110
TAG_DATETIME = 0x0132
TAG_ARTIST = 0x013B
TAG_COPYRIGHT = 0x8298
TAG_EXIF_IFD = 0x8769
TAG_DATETIME_ORIGINAL = 0x9003
TAG_DATETIME_DIGITIZED = 0x9004

DATE_SOURCE_FILENAME = "имя файла"

# Дата в имени файла: 2025-03-14, 20250314, IMG_20250314_101500.
# Слева и справа не должно быть букв и цифр, иначе случайные имена
# вроде IMG_1F2220250314 дадут выдуманную дату.
_FILENAME_DATE = re.compile(
    r"(?<![0-9A-Za-z])"
    r"((?:19|20)\d{2})([-_.]?)(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])"
    r"(?:[-_T ]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?"
    r"(?![0-9A-Za-z])"
)

ProgressCallback = Callable[[int, int, str], None]


class FolderError(Exception):
    """Проблема с исходной папкой. Текст можно показывать пользователю как есть."""


@dataclass
class PhotoRecord:
    """Одна строка описи. Если `ok` ложно, причина лежит в `error`."""

    path: Path
    name: str  # путь относительно исходной папки, для подпапок с «/»
    extension: str  # фактическое расширение как в имени файла, с точкой
    size_bytes: int = 0
    sha256: str | None = None
    ok: bool = False
    error: str | None = None
    image_format: str | None = None  # что внутри по мнению декодера: JPEG, PNG, TIFF
    width: int | None = None
    height: int | None = None
    mode: str | None = None
    has_exif: bool = False
    taken_at: datetime | None = None
    date_source: str | None = None  # «EXIF DateTimeOriginal», «имя файла» или None
    camera: str | None = None
    author: str | None = None
    thumbnail_jpeg: bytes | None = field(default=None, repr=False)
    # Уменьшенная копия в градациях серого (длинная сторона ≤ ANALYSIS_MAX_SIDE),
    # uint8, ориентация как в файле. На ней считаются метрики качества.
    norm_gray: np.ndarray | None = field(default=None, repr=False, compare=False)
    # Поля качества (заполняет quality.py)
    category: str = ""          # CATEGORY_OK / REVIEW / DEFECT из config, "" = не оценено
    defects: list[str] = field(default_factory=list)  # «яркость 45.2 < 60.0 → …»

    # Поле отбора (заполняет decisions.py)
    decision: str = "undecided"  # "selected" | "excluded" | "undecided"

    # Поля дубликатов (заполняет duplicates.py, пояснение — в том числе для битых файлов)
    duplicate_group: int | None = None
    is_dup_recommended: bool = False
    duplicate_note: str | None = None
    intact_copies: list[str] = field(default_factory=list)  # для битого: имена его целых копий

    # Поля визуально похожих (заполняет similar.py)
    similar_group: int | None = None
    is_similar_recommended: bool = False
    similar_note: str | None = None

    # Поля визуально похожих (заполняет similar.py)
    similar_group: int | None = None
    is_similar_recommended: bool = False
    similar_note: str | None = None

    # Поля переименования и копирования (заполняет rename.py)
    new_name: str | None = None
    copy_sha256: str | None = None
    copy_ok: bool | None = None

    @property
    def resolution(self) -> str:
        return f"{self.width}×{self.height}" if self.width and self.height else ""


@dataclass
class ScanResult:
    folder: Path
    records: list[PhotoRecord]
    seconds: float = 0.0
    duplicate_groups: list = field(default_factory=list)  # list[DuplicateGroup] из duplicates.py
    similar_groups: list = field(default_factory=list)  # list[SimilarGroup] из similar.py
    similar_groups: list = field(default_factory=list)  # list[SimilarGroup] из similar.py

    @property
    def total(self) -> int:
        return len(self.records)

    @property
    def readable(self) -> list[PhotoRecord]:
        return [record for record in self.records if record.ok]

    @property
    def errors(self) -> list[PhotoRecord]:
        return [record for record in self.records if not record.ok]


# --- список файлов -----------------------------------------------------------


def resolve_folder(folder: str | Path) -> Path:
    """Проверить путь к исходной папке и вернуть его. Иначе FolderError с понятным текстом."""
    text = str(folder).strip().strip('"')
    if not text:
        raise FolderError("Укажите папку с фотографиями.")

    path = Path(text).expanduser()
    if not path.exists():
        raise FolderError(f"Папка не найдена: {path}")
    if not path.is_dir():
        raise FolderError(f"Это файл, а не папка: {path}")
    return path


def list_image_files(folder: str | Path, *, recursive: bool = False) -> list[Path]:
    """Вернуть файлы с расширениями фотодокументов, отсортированные по имени.

    Файл отбирается только по расширению. Пустые и повреждённые файлы тоже
    попадают в список: их выявляет опись и относит к ошибкам, а не пропускает молча.
    Служебные файлы (`desktop.ini`, `Thumbs.db`, `expected.json`) не попадают.

    Пустая папка не ошибка: возвращается пустой список, сообщение показывает вызывающий код.
    """
    path = resolve_folder(folder)

    try:
        entries = list(path.rglob("*") if recursive else path.iterdir())
    except PermissionError as exc:
        raise FolderError(f"Нет доступа к папке: {path}") from exc
    except OSError as exc:
        raise FolderError(f"Не удалось прочитать папку {path}: {exc.strerror or exc}") from exc

    files = [
        entry
        for entry in entries
        if entry.suffix.lower() in SUPPORTED_EXTENSIONS and entry.is_file()
    ]
    return sorted(files, key=lambda item: str(item.relative_to(path)).lower())


def count_by_extension(files: list[Path]) -> dict[str, int]:
    """Число файлов по расширению в нижнем регистре, например {'.jpg': 140, '.jpeg': 10}."""
    counts: dict[str, int] = {}
    for file in files:
        ext = file.suffix.lower()
        counts[ext] = counts.get(ext, 0) + 1
    return dict(sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])))


# --- мелкие помощники --------------------------------------------------------


def format_size(size_bytes: int) -> str:
    """Размер для человека: «2 байта», «381 КБ», «1,1 МБ»."""
    if size_bytes < 1024:
        return f"{size_bytes} {_plural(size_bytes, 'байт', 'байта', 'байт')}"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.0f} КБ"
    if size_bytes < 1024**3:
        return f"{size_bytes / 1024**2:.1f} МБ".replace(".", ",")
    return f"{size_bytes / 1024**3:.2f} ГБ".replace(".", ",")


def _plural(number: int, one: str, few: str, many: str) -> str:
    tail = number % 100
    if 11 <= tail <= 14:
        return many
    last = number % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many


def sha256_of_file(path: Path) -> str:
    """SHA-256 содержимого файла, потоково: большой TIFF не грузится в память целиком."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def to_rgb8(image: Image.Image) -> Image.Image:
    """Привести изображение к 8-битному RGB для превью и метрик.

    16-битные и вещественные снимки (сканы TIFF) Pillow при обычном `convert`
    обрезает до белого, поэтому их диапазон сначала растягиваем на 0-255.
    """
    if image.mode in ("I", "F") or image.mode.startswith("I;16"):
        data = np.asarray(image, dtype=np.float64)
        low, high = float(data.min()), float(data.max())
        scaled = np.zeros_like(data) if high <= low else (data - low) * (255.0 / (high - low))
        return Image.fromarray(scaled.astype(np.uint8)).convert("RGB")
    if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _make_thumbnail(image: Image.Image) -> bytes:
    preview = to_rgb8(image)
    preview = ImageOps.exif_transpose(preview) or preview
    preview.thumbnail((THUMBNAIL_MAX_SIDE, THUMBNAIL_MAX_SIDE), Image.Resampling.BILINEAR)
    buffer = io.BytesIO()
    preview.save(buffer, format="JPEG", quality=THUMBNAIL_JPEG_QUALITY)
    return buffer.getvalue()


def make_norm_gray(image: Image.Image) -> np.ndarray:
    """Копия для метрик: 8-битные градации серого, длинная сторона не больше ANALYSIS_MAX_SIDE.

    Маленькие снимки не увеличиваются. 16-битные TIFF сначала растягиваются на 0-255.
    Фильтр BICUBIC — часть контракта: на нём откалиброваны пороги резкости
    (spec/SPEC-core-quality.md). Менять только с повторной калибровкой порогов.
    """
    gray = to_rgb8(image).convert("L")
    gray.thumbnail((ANALYSIS_MAX_SIDE, ANALYSIS_MAX_SIDE), Image.Resampling.BICUBIC)
    return np.asarray(gray, dtype=np.uint8).copy()


# --- EXIF и дата -------------------------------------------------------------


def _decode_exif_bytes(raw: bytes) -> str:
    """Текст EXIF по стандарту ASCII, но на практике туда пишут UTF-8 или Windows-1251."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1251")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _clean_text(value: object) -> str | None:
    """Строка из EXIF без нулей и пробелов по краям, с восстановленной кириллицей."""
    if isinstance(value, bytes):
        value = _decode_exif_bytes(value)
    elif isinstance(value, str) and any("\x80" <= char <= "\xff" for char in value):
        # Pillow читает поле побайтно как latin-1. Если все символы помещаются
        # в один байт, возвращаем исходные байты и декодируем как положено.
        try:
            value = _decode_exif_bytes(value.encode("latin-1"))
        except UnicodeEncodeError:
            pass
    if not isinstance(value, str):
        return None
    text = value.replace("\x00", "").strip()
    return text or None


def _parse_exif_datetime(value: object) -> datetime | None:
    """EXIF хранит дату как «ГГГГ:ММ:ДД ЧЧ:ММ:СС». Нули и мусор считаем отсутствием даты."""
    text = _clean_text(value)
    if not text:
        return None
    for pattern in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
        try:
            return datetime.strptime(text[:19], pattern)
        except ValueError:
            continue
    return None


def date_from_filename(name: str) -> datetime | None:
    """Дата из имени файла, если она там записана однозначно."""
    match = _FILENAME_DATE.search(Path(name).stem)
    if not match:
        return None
    year, _, month, day, hour, minute, second = match.groups()
    try:
        return datetime(
            int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0)
        )
    except ValueError:  # например, 31 февраля
        return None


def _read_exif(image: Image.Image, record: PhotoRecord) -> None:
    """Заполнить поля из EXIF. Битый EXIF не повод считать битым весь снимок."""
    try:
        exif = image.getexif()
        if not exif:
            return
        try:
            exif_ifd = exif.get_ifd(TAG_EXIF_IFD)
        except Exception:
            exif_ifd = {}
    except Exception:
        return

    record.has_exif = True

    candidates = (
        ("EXIF DateTimeOriginal", exif_ifd.get(TAG_DATETIME_ORIGINAL)),
        ("EXIF DateTimeDigitized", exif_ifd.get(TAG_DATETIME_DIGITIZED)),
        ("EXIF DateTime", exif.get(TAG_DATETIME)),
    )
    for source, raw in candidates:
        parsed = _parse_exif_datetime(raw)
        if parsed is not None:
            record.taken_at = parsed
            record.date_source = source
            break

    make = _clean_text(exif.get(TAG_MAKE))
    model = _clean_text(exif.get(TAG_MODEL))
    if make and model and model.lower().startswith(make.lower()):
        record.camera = model
    else:
        record.camera = " ".join(part for part in (make, model) if part) or None

    record.author = _clean_text(exif.get(TAG_ARTIST)) or _clean_text(exif.get(TAG_COPYRIGHT))


# --- опись одного файла ------------------------------------------------------


def _describe_unreadable(path: Path, size_bytes: int) -> str:
    """Почему декодер не узнал файл. Смотрим на начало файла, чтобы назвать причину."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(HEADER_CHECK_BYTES)
    except OSError:
        head = b""

    if head and not any(head):
        if len(head) < HEADER_CHECK_BYTES:
            return f"Файл повреждён: состоит из нулей ({format_size(size_bytes)})."
        return (
            "Файл повреждён: нет заголовка изображения "
            f"(первые {len(head)} байт обнулены)."
        )
    if size_bytes < 64:
        return f"Файл повреждён: слишком мал для изображения ({format_size(size_bytes)})."
    return "Файл повреждён или не является изображением: формат не распознан."


def scan_file(
    path: Path,
    root: Path | None = None,
    *,
    thumbnails: bool = True,
    analysis: bool = True,
) -> PhotoRecord:
    """Описать один файл. Никогда не бросает исключение: проблема записывается в `error`."""
    try:
        name = path.relative_to(root).as_posix() if root else path.name
    except ValueError:
        name = path.name
    record = PhotoRecord(path=path, name=name, extension=path.suffix)

    try:
        record.size_bytes = path.stat().st_size
    except OSError as exc:
        record.error = f"Файл недоступен: {exc.strerror or exc}."
        return record

    if record.size_bytes == 0:
        record.error = "Файл пустой (0 байт)."
        record.sha256 = hashlib.sha256(b"").hexdigest()
        return record

    try:
        record.sha256 = sha256_of_file(path)
    except PermissionError:
        record.error = "Нет доступа к файлу: закройте его в других программах или проверьте права."
        return record
    except OSError as exc:
        record.error = f"Файл не читается: {exc.strerror or exc}."
        return record

    try:
        with warnings.catch_warnings():
            # Крупные сканы законны: предупреждение о размере не должно шуметь в консоли.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                record.image_format = image.format
                record.width, record.height = image.size
                record.mode = image.mode
                # Полное декодирование: verify() не ловит обрезанные файлы.
                image.load()
                _read_exif(image, record)
                if thumbnails:
                    try:
                        record.thumbnail_jpeg = _make_thumbnail(image)
                    except Exception:
                        record.thumbnail_jpeg = None  # без превью файл всё равно годен
                if analysis:
                    record.norm_gray = make_norm_gray(image)
    except UnidentifiedImageError:
        record.error = _describe_unreadable(path, record.size_bytes)
    except Image.DecompressionBombError:
        record.error = (
            "Изображение слишком большое для обработки "
            f"({record.width}×{record.height} пикселей)."
        )
    except MemoryError:
        record.error = "Не хватило памяти, чтобы открыть изображение."
    except Exception as exc:  # обрезанный файл, битые данные, неподдерживаемое сжатие
        record.error = f"Файл повреждён: изображение не декодируется ({_short(exc)})."
    else:
        record.ok = True

    if not record.ok:
        record.width = record.height = record.mode = None
        record.thumbnail_jpeg = None
        record.norm_gray = None
        return record

    if record.taken_at is None:
        from_name = date_from_filename(path.name)
        if from_name is not None:
            record.taken_at = from_name
            record.date_source = DATE_SOURCE_FILENAME
    return record


def _short(exc: Exception, limit: int = 120) -> str:
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --- опись папки -------------------------------------------------------------


def scan_folder(
    folder: str | Path,
    *,
    recursive: bool = False,
    thumbnails: bool = True,
    analysis: bool = True,
    progress: ProgressCallback | None = None,
) -> ScanResult:
    """Составить опись папки.

    `progress(готово, всего, имя)` вызывается после каждого файла.
    Ошибка в отдельном файле не прерывает обработку. FolderError бросается
    только если не читается сама папка.
    """
    root = resolve_folder(folder)
    files = list_image_files(root, recursive=recursive)
    started = time.perf_counter()

    records: list[PhotoRecord] = []
    for index, path in enumerate(files, start=1):
        records.append(scan_file(path, root, thumbnails=thumbnails, analysis=analysis))
        if progress is not None:
            progress(index, len(files), records[-1].name)

    return ScanResult(folder=root, records=records, seconds=time.perf_counter() - started)
