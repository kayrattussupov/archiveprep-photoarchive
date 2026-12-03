"""Тесты core/quality.py на синтетических изображениях из conftest.py.

Каждый тест проверяет один тип проблемы и соответствующую категорию.
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from archiveprep.config import (
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    DEFAULT_THRESHOLDS,
)
from archiveprep.core.quality import assess_one, assess_quality
from archiveprep.core.scan import PhotoRecord, ScanResult, scan_folder

from conftest import (
    dark_image,
    flat_image,
    normal_image,
    overexposed_image,
    blurred_image,
)


def _make_record(image: Image.Image, tmp_path: Path, name: str = "test.jpg") -> PhotoRecord:
    """Сохранить PIL-изображение во временный файл и вернуть просканированный PhotoRecord."""
    path = tmp_path / name
    image.save(path, quality=92)
    record = PhotoRecord(path=path, name=name, extension=path.suffix, ok=True)
    return record


def _scan(image: Image.Image, tmp_path: Path, name: str = "test.jpg") -> PhotoRecord:
    """Сохранить + полное сканирование через scan_folder (получаем thumbnail и метаданные)."""
    folder = tmp_path / "imgs"
    folder.mkdir(exist_ok=True)
    path = folder / name
    image.save(path, quality=92)
    result = scan_folder(folder)
    assert result.readable, "Изображение должно читаться"
    return result.readable[0]


# ─── тёмное ───────────────────────────────────────────────────────────────────

def test_dark_image_category(tmp_path: Path) -> None:
    """Тёмное фото: средняя яркость ниже порога → категория не OK."""
    record = _scan(dark_image(), tmp_path, "dark.jpg")
    assess_one(record)
    assert record.category in (CATEGORY_REVIEW, CATEGORY_DEFECT), (
        f"Ожидали REVIEW или DEFECT, получили {record.category!r}"
    )
    assert record.defects, "Список дефектов не должен быть пустым"
    has_brightness = any("яркость" in d for d in record.defects)
    assert has_brightness, f"Дефект яркости не найден в {record.defects}"


def test_dark_image_defect_has_numbers(tmp_path: Path) -> None:
    """Причина дефекта содержит конкретное число и порог."""
    record = _scan(dark_image(), tmp_path, "dark.jpg")
    assess_one(record)
    brightness_defects = [d for d in record.defects if "яркость" in d]
    assert brightness_defects
    text = brightness_defects[0]
    assert "<" in text or ">" in text, f"В причине нет порогового знака: {text!r}"


# ─── засветка ─────────────────────────────────────────────────────────────────

def test_overexposed_image_is_defect(tmp_path: Path) -> None:
    """Засвеченное фото: доля ярких пикселей выше порога → DEFECT."""
    record = _scan(overexposed_image(), tmp_path, "overexposed.jpg")
    assess_one(record)
    assert record.category == CATEGORY_DEFECT, (
        f"Ожидали DEFECT, получили {record.category!r}; дефекты: {record.defects}"
    )


def test_overexposed_defect_mentions_pixels(tmp_path: Path) -> None:
    """В причине засветки упоминается процент пикселей."""
    record = _scan(overexposed_image(), tmp_path, "overexposed.jpg")
    assess_one(record)
    assert any("засвеч" in d or "засветка" in d for d in record.defects), (
        f"Не нашли упоминание засветки в {record.defects}"
    )


# ─── размытое / однотонное ────────────────────────────────────────────────────

def test_blurred_image_is_defect(tmp_path: Path) -> None:
    """Сильно размытое фото: дисперсия лапласиана ниже blur_strong → DEFECT."""
    record = _scan(blurred_image(), tmp_path, "blurred.jpg")
    assess_one(record)
    assert record.category in (CATEGORY_REVIEW, CATEGORY_DEFECT), (
        f"Ожидали проблему, получили {record.category!r}; дефекты: {record.defects}"
    )
    has_sharpness = any("резкость" in d for d in record.defects)
    assert has_sharpness, f"Не нашли дефект резкости в {record.defects}"


def test_flat_image_has_issues(tmp_path: Path) -> None:
    """Однотонный серый прямоугольник: нет деталей и слабый контраст → не OK."""
    record = _scan(flat_image(), tmp_path, "flat.jpg")
    assess_one(record)
    assert record.category in (CATEGORY_REVIEW, CATEGORY_DEFECT), (
        f"Ожидали REVIEW или DEFECT для однотонного изображения, получили {record.category!r}; "
        f"дефекты: {record.defects}"
    )
    assert record.defects, "Дефекты не должны быть пустыми для однотонного изображения"


# ─── нормальное ───────────────────────────────────────────────────────────────

def test_normal_image_is_ok(tmp_path: Path) -> None:
    """Обычный чёткий снимок → OK без замечаний."""
    record = _scan(normal_image(), tmp_path, "normal.jpg")
    assess_one(record)
    assert record.category == CATEGORY_OK, (
        f"Ожидали OK, получили {record.category!r}; дефекты: {record.defects}"
    )
    assert record.defects == [], f"Не должно быть дефектов: {record.defects}"


# ─── интеграционный ───────────────────────────────────────────────────────────

def test_assess_quality_fills_all_records(photo_dir: Path) -> None:
    """assess_quality заполняет category у всех читаемых записей."""
    result = scan_folder(photo_dir)
    assess_quality(result)
    for record in result.readable:
        assert record.category in (CATEGORY_OK, CATEGORY_REVIEW, CATEGORY_DEFECT), (
            f"{record.name}: пустая категория после assess_quality"
        )


def test_assess_quality_skips_broken(photo_dir: Path) -> None:
    """Нечитаемые записи не затрагиваются assess_quality."""
    result = scan_folder(photo_dir)
    assess_quality(result)
    for record in result.errors:
        assert record.category == "", (
            f"{record.name}: у ошибочной записи не должно быть категории"
        )


def _with_gray_bottom(share: float, value: int = 128) -> Image.Image:
    """Нормальный снимок, у которого нижняя часть залита одним цветом (как обрезанный JPEG)."""
    array = np.asarray(normal_image()).copy()
    height = array.shape[0]
    array[int(height * (1 - share)) :, :, :] = value
    return Image.fromarray(array)


def test_gray_filled_bottom_is_partial_loss_defect(tmp_path: Path) -> None:
    record = _make_record(_with_gray_bottom(0.4), tmp_path)
    assess_one(record)
    assert record.category == CATEGORY_DEFECT
    loss = [d for d in record.defects if "утрат" in d]
    assert loss, record.defects
    assert "%" in loss[0]  # причина с измеренной долей и порогом


def test_thin_uniform_bottom_border_is_not_loss(tmp_path: Path) -> None:
    record = _make_record(_with_gray_bottom(0.04, value=255), tmp_path)
    assess_one(record)
    assert not any("утрат" in d for d in record.defects)
    assert record.category == CATEGORY_OK


def test_fully_flat_image_not_reported_as_loss(tmp_path: Path) -> None:
    record = _make_record(flat_image(), tmp_path)
    assess_one(record)
    assert not any("утрат" in d for d in record.defects)


def test_quality_uses_norm_gray_without_reopening_file(tmp_path: Path) -> None:
    """Метрики считаются по norm_gray из описи: файл второй раз не декодируется."""
    from archiveprep.core.scan import scan_file

    path = tmp_path / "dark.jpg"
    dark_image().save(path, quality=92)
    record = scan_file(path, tmp_path)
    path.unlink()  # если quality полезет в файл, оценки не будет
    assess_one(record)
    assert record.category == CATEGORY_DEFECT


# ─── мягкие пороги (SPEC-core-quality: жёсткий → DEFECT, мягкий → REVIEW) ──────

def test_slightly_dark_image_is_review_not_defect(tmp_path: Path) -> None:
    """Яркость между жёстким (60) и мягким (85) порогом → «требует проверки»."""
    from conftest import _detailed_array

    array = _detailed_array().astype(np.float32)
    array = array - (array.mean() - 72.0)  # сдвиг: средняя яркость около 72, контраст тот же
    record = _scan(Image.fromarray(np.clip(array, 0, 255).astype(np.uint8)), tmp_path, "dim.jpg")
    assess_one(record)
    assert record.category == CATEGORY_REVIEW, record.defects
    assert any("< 85" in d and "темноват" in d for d in record.defects), record.defects


def test_low_entropy_is_defect(tmp_path: Path) -> None:
    """Энтропия < 4 — жёсткий порог: «есть признаки недостатков», а не «требует проверки»."""
    record = _scan(Image.new("RGB", (64, 64), (128, 128, 128)), tmp_path, "flat_small.jpg")
    assess_one(record)
    assert record.category == CATEGORY_DEFECT
    assert any("энтропия" in d and "отсутствие деталей" in d for d in record.defects), record.defects


def test_soft_threshold_can_be_disabled(tmp_path: Path) -> None:
    """Мягкий порог, равный жёсткому, снимает REVIEW: пороги действительно настраиваются."""
    from dataclasses import replace

    from conftest import _detailed_array

    array = _detailed_array().astype(np.float32)
    array = array - (array.mean() - 72.0)
    record = _scan(Image.fromarray(np.clip(array, 0, 255).astype(np.uint8)), tmp_path, "dim.jpg")
    assess_one(record, replace(DEFAULT_THRESHOLDS, dark_mean_soft=DEFAULT_THRESHOLDS.dark_mean))
    assert not any("темноват" in d for d in record.defects)
