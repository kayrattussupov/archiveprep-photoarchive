"""Общие фикстуры: синтетические фото для тестов логики.

Тесты не зависят от датасета организаторов: каждый тип снимка генерируется здесь.
Генерация детерминированная (фиксированное зерно), чтобы метрики не плавали.
Коллекция организаторов в `tests/data/` только на чтение.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

EVERYDAY_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = Path(__file__).resolve().parent / "data" / "archive_space_150"

SIZE = (640, 480)  # ширина, высота


def _detailed_array(seed: int = 7) -> np.ndarray:
    """Резкая картинка средней яркости с деталями: градиент, клетка и шум."""
    rng = np.random.default_rng(seed)
    width, height = SIZE
    xs = np.linspace(0, 1, width)[None, :]
    ys = np.linspace(0, 1, height)[:, None]
    gradient = 90 + 70 * xs + 30 * ys
    checker = (((np.arange(width)[None, :] // 16) + (np.arange(height)[:, None] // 16)) % 2) * 50
    noise = rng.normal(0, 12, size=(height, width))
    gray = np.clip(gradient + checker - 25 + noise, 0, 255)
    rgb = np.stack([gray, gray * 0.95, gray * 0.9], axis=-1)
    return rgb.astype(np.uint8)


def normal_image() -> Image.Image:
    return Image.fromarray(_detailed_array())


def dark_image() -> Image.Image:
    """Средняя яркость около 25: недостаточная яркость."""
    return Image.fromarray((_detailed_array() * 0.18).astype(np.uint8))


def overexposed_image() -> Image.Image:
    """Почти все пиксели у верхней границы: засветка."""
    array = np.clip(_detailed_array().astype(np.float32) * 0.15 + 235, 0, 255)
    return Image.fromarray(array.astype(np.uint8))


def blurred_image() -> Image.Image:
    """Тот же сюжет после сильного размытия: резкости нет."""
    return normal_image().filter(ImageFilter.GaussianBlur(radius=10))


def flat_image() -> Image.Image:
    """Один цвет: почти однотонное изображение без деталей."""
    return Image.new("RGB", SIZE, (128, 128, 128))


def save_with_exif(
    path: Path,
    *,
    original: str | None = None,
    digitized: str | None = None,
    modified: str | None = None,
    make: str | None = None,
    model: str | None = None,
    artist: str | bytes | None = None,
    copyright_: str | None = None,
) -> Path:
    """Сохранить обычный снимок с заданными тегами EXIF. Формат берётся из расширения.

    Строки вне ASCII Pillow при записи заменяет на «?», поэтому кириллицу
    передаём уже закодированными байтами, как её пишут камеры и редакторы.
    """
    exif = Image.Exif()
    for tag, value in (
        (0x0132, modified),
        (0x010F, make),
        (0x0110, model),
        (0x013B, artist),
        (0x8298, copyright_),
    ):
        if value is not None:
            exif[tag] = value
    if original is not None or digitized is not None:
        exif_ifd = exif.get_ifd(0x8769)
        if original is not None:
            exif_ifd[0x9003] = original
        if digitized is not None:
            exif_ifd[0x9004] = digitized
    normal_image().save(path, exif=exif)
    return path


def write_broken_header(path: Path, source: Path) -> None:
    """Как битые файлы датасета: первые 4096 байт обнулены, остальное на месте."""
    data = source.read_bytes()
    path.write_bytes(b"\x00" * 4096 + data[4096:])


@pytest.fixture
def photo_dir(tmp_path: Path) -> Path:
    """Папка с синтетическими фото всех типов. Имена говорят, что внутри.

    normal.jpg, dark.jpg, overexposed.jpg, blurred.jpg, flat.jpg   по одному признаку
    normal_copy.JPEG   точный дубль normal.jpg с другим именем и расширением
    picture.png, scan.tiff   другие форматы
    broken_header.jpg, tiny.jpg   повреждённые файлы (обнулён заголовок, 2 байта)
    desktop.ini, notes.txt   не изображения, в опись попадать не должны
    """
    folder = tmp_path / "photos"
    folder.mkdir()

    normal_image().save(folder / "normal.jpg", quality=92)
    dark_image().save(folder / "dark.jpg", quality=92)
    overexposed_image().save(folder / "overexposed.jpg", quality=92)
    blurred_image().save(folder / "blurred.jpg", quality=92)
    flat_image().save(folder / "flat.jpg", quality=92)

    shutil.copyfile(folder / "normal.jpg", folder / "normal_copy.JPEG")

    normal_image().save(folder / "picture.png")
    normal_image().save(folder / "scan.tiff")

    write_broken_header(folder / "broken_header.jpg", folder / "normal.jpg")
    (folder / "tiny.jpg").write_bytes(b"\xff\xd8")

    (folder / "desktop.ini").write_text("[.ShellClassInfo]\n", encoding="utf-8")
    (folder / "notes.txt").write_text("не изображение\n", encoding="utf-8")
    return folder


IMAGE_NAMES = (
    "blurred.jpg",
    "broken_header.jpg",
    "dark.jpg",
    "flat.jpg",
    "normal.jpg",
    "normal_copy.JPEG",
    "overexposed.jpg",
    "picture.png",
    "scan.tiff",
    "tiny.jpg",
)
READABLE_NAMES = tuple(name for name in IMAGE_NAMES if name not in ("broken_header.jpg", "tiny.jpg"))
BROKEN_NAMES = ("broken_header.jpg", "tiny.jpg")
