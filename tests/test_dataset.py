"""Распределение категорий на датасете организаторов (маркер `dataset`).

Числа — тестовая ассерта из spec/SPEC-core-quality.md. Если кто-то поменяет
нормализацию (фильтр BICUBIC) или пороги, этот тест упадёт — в этом его смысл.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest

from archiveprep.config import CATEGORY_DEFECT, CATEGORY_OK, CATEGORY_REVIEW, DEFAULT_THRESHOLDS
from archiveprep.core.quality import assess_quality
from archiveprep.core.scan import scan_folder
from conftest import DATASET_DIR

pytestmark = [
    pytest.mark.dataset,
    pytest.mark.skipif(not DATASET_DIR.is_dir(), reason="датасет организаторов не найден"),
]


@pytest.fixture(scope="module")
def scanned():
    return scan_folder(DATASET_DIR, thumbnails=False)


def _distribution(result, thresholds) -> tuple[int, int, int]:
    assess_quality(result, thresholds)
    counts = Counter(r.category for r in result.readable)
    return counts[CATEGORY_OK], counts[CATEGORY_REVIEW], counts[CATEGORY_DEFECT]


def test_spec_distribution_without_partial_loss(scanned) -> None:
    """Калибровка из спеки: 77 / 26 / 36 по шести метрикам (без детектора утраты кадра)."""
    off = replace(DEFAULT_THRESHOLDS, partial_loss_share=2.0)
    assert _distribution(scanned, off) == (77, 26, 36)


def test_default_distribution(scanned) -> None:
    """По умолчанию детектор утраты части кадра добавляет обрезанные файлы в DEFECT."""
    assert _distribution(scanned, DEFAULT_THRESHOLDS) == (73, 21, 45)


def test_strong_blur_is_exactly_26(scanned) -> None:
    assess_quality(scanned, DEFAULT_THRESHOLDS)
    blurred = [r for r in scanned.readable if any("сильное размытие" in d for d in r.defects)]
    assert len(blurred) == 26
