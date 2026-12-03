"""Оценка технического качества изображений.

Метрики считаются на уменьшенной RGB-копии (не более ANALYSIS_MAX_SIDE по длинной стороне),
чтобы результат не зависел от разрешения снимка. Алгоритм и калибровка порогов —
spec/SPEC-core-quality.md: жёсткий порог пробит → DEFECT, иначе мягкий → REVIEW, иначе OK.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
from PIL import Image

from archiveprep.config import (
    ADVISORY_NOTE,
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    DEFAULT_THRESHOLDS,
    PARTIAL_LOSS_MAX_SHARE,
    PARTIAL_LOSS_ROW_TOLERANCE,
    QualityThresholds,
)
from archiveprep.core.scan import PhotoRecord, ScanResult, make_norm_gray


def assess_quality(
    result: ScanResult,
    thresholds: QualityThresholds = DEFAULT_THRESHOLDS,
) -> None:
    """Заполнить `category` и `defects` у каждого читаемого PhotoRecord в ScanResult.

    Операция выполняется на месте. Нечитаемые записи (`ok=False`) не затрагиваются.
    """
    for record in result.readable:
        _assess_one(record, thresholds)


def assess_one(
    record: PhotoRecord,
    thresholds: QualityThresholds = DEFAULT_THRESHOLDS,
) -> None:
    """Оценить один PhotoRecord (публичный вариант для тестов)."""
    _assess_one(record, thresholds)


def _analysis_gray(record: PhotoRecord) -> np.ndarray | None:
    """Яркость для метрик: norm_gray из описи, иначе файл открывается заново."""
    if record.norm_gray is not None:
        return record.norm_gray.astype(np.float64)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(record.path) as image:
                image.load()
                gray = make_norm_gray(image)
    except Exception:
        return None  # битый файл — не оцениваем качество
    return gray.astype(np.float64)


def _assess_one(record: PhotoRecord, t: QualityThresholds) -> None:
    gray = _analysis_gray(record)
    if gray is None:
        return

    brightness_mean = float(gray.mean())
    brightness_std = float(gray.std())
    overexposed_pct = float((gray >= t.overexposed_pixel).mean())
    laplacian_var = _laplacian_var(gray)
    entropy = _entropy(gray)

    defects: list[str] = []
    severity = 0  # 0=ok, 1=review, 2=defect

    # Яркость
    if brightness_mean < t.dark_mean:
        defects.append(f"яркость {brightness_mean:.1f} < {t.dark_mean:g} → недостаточная яркость")
        severity = max(severity, 2)
    elif brightness_mean < t.dark_mean_soft:
        defects.append(f"яркость {brightness_mean:.1f} < {t.dark_mean_soft:g} → снимок темноват")
        severity = max(severity, 1)
    elif brightness_mean > t.bright_mean:
        defects.append(f"яркость {brightness_mean:.1f} > {t.bright_mean:g} → чрезмерная яркость")
        severity = max(severity, 2)

    # Засветка
    pct_display = overexposed_pct * 100
    if overexposed_pct > t.overexposed_share:
        defects.append(
            f"засвеченных пикселей {pct_display:.1f}% > {t.overexposed_share * 100:.0f}% → засветка"
        )
        severity = max(severity, 2)
    elif overexposed_pct > t.overexposed_share_soft:
        defects.append(
            f"засвеченных пикселей {pct_display:.1f}% > {t.overexposed_share_soft * 100:.0f}% "
            "→ заметные пересветы"
        )
        severity = max(severity, 1)

    # Размытие (резкость)
    if laplacian_var < t.blur_strong:
        defects.append(f"резкость {laplacian_var:.1f} < {t.blur_strong:g} → сильное размытие")
        severity = max(severity, 2)
    elif laplacian_var < t.blur_soft:
        defects.append(f"резкость {laplacian_var:.1f} < {t.blur_soft:g} → недостаточная резкость")
        severity = max(severity, 1)

    # Однотонность
    if brightness_std < t.flat_std:
        defects.append(
            f"стандартное отклонение яркости {brightness_std:.1f} < {t.flat_std:g} → почти однотонное"
        )
        severity = max(severity, 2)
    elif brightness_std < t.flat_std_soft:
        defects.append(
            f"стандартное отклонение яркости {brightness_std:.1f} < {t.flat_std_soft:g} "
            "→ низкий контраст"
        )
        severity = max(severity, 1)

    # Детали (энтропия)
    if entropy < t.low_detail_entropy:
        defects.append(f"энтропия {entropy:.2f} < {t.low_detail_entropy:g} → отсутствие деталей")
        severity = max(severity, 2)
    elif entropy < t.low_detail_entropy_soft:
        defects.append(f"энтропия {entropy:.2f} < {t.low_detail_entropy_soft:g} → мало деталей")
        severity = max(severity, 1)

    # Частичная утрата: нижняя часть кадра залита одним цветом (обрезанный файл)
    loss_share = _flat_bottom_share(gray)
    if t.partial_loss_share <= loss_share < PARTIAL_LOSS_MAX_SHARE:
        defects.append(
            f"нижние {loss_share * 100:.0f}% кадра однотонные ≥ {t.partial_loss_share * 100:.0f}% "
            "→ возможна утрата части изображения"
        )
        severity = max(severity, 2)

    record.defects = defects
    record.category = (CATEGORY_DEFECT, CATEGORY_REVIEW, CATEGORY_OK)[2 - min(severity, 2)]


# --- вспомогательные функции -------------------------------------------------


def _laplacian_var(gray: np.ndarray) -> float:
    """Дисперсия свёртки с ядром Лапласиана [[0,1,0],[1,-4,1],[0,1,0]]."""
    h, w = gray.shape
    if h < 3 or w < 3:
        return 0.0
    lap = (
        gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]
        - 4.0 * gray[1:-1, 1:-1]
    )
    return float(np.var(lap))


def _flat_bottom_share(gray: np.ndarray) -> float:
    """Доля высоты кадра снизу, залитая одним цветом (0..1)."""
    height = gray.shape[0]
    if height == 0:
        return 0.0
    row_std = gray.std(axis=1)
    row_mean = gray.mean(axis=1)
    fill = row_mean[-1]
    flat_rows = 0
    for std, mean in zip(row_std[::-1], row_mean[::-1]):
        if std >= PARTIAL_LOSS_ROW_TOLERANCE or abs(mean - fill) >= PARTIAL_LOSS_ROW_TOLERANCE:
            break
        flat_rows += 1
    return flat_rows / height


def _entropy(gray: np.ndarray) -> float:
    """Энтропия гистограммы яркости в битах (0..8)."""
    hist, _ = np.histogram(gray.ravel(), bins=256, range=(0, 256))
    total = hist.sum()
    if total == 0:
        return 0.0
    probs = hist[hist > 0] / total
    return float(-np.sum(probs * np.log2(probs)))
