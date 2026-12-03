"""Визуально похожие фото: перцептивный хеш (pHash) и расстояние Хэмминга.

Ловит кадры, которые не совпадают побайтно, но выглядят одинаково: другое
разрешение, пересжатие, небольшая правка яркости. Точные дубликаты (SHA-256)
остаются за `duplicates.py`: из каждой точной группы в сравнении участвует один
представитель, поэтому копии не порождают «похожих».
Модуль ничего не удаляет и не отбирает: он только предлагает лучший кадр группы.
Результат рекомендательный. Внешних библиотек нет: хватает Pillow и numpy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from PIL import Image

from archiveprep.config import (
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    SIMILAR_MAX_DISTANCE,
    SIMILAR_MIN_STD,
    SIMILAR_NOTE_OTHER,
    SIMILAR_NOTE_RECOMMENDED,
    SIMILAR_REASON_FIRST,
    SIMILAR_REASON_QUALITY,
    SIMILAR_REASON_RESOLUTION,
    SIMILAR_REASON_SIZE,
)
from archiveprep.core.scan import PhotoRecord, format_size

HASH_SIDE = 8        # из DCT берём блок 8×8 низких частот: 64 бита
DCT_SIDE = 32        # картинка сжимается до 32×32

_CATEGORY_ORDER = {CATEGORY_OK: 0, CATEGORY_REVIEW: 1, CATEGORY_DEFECT: 2}


@lru_cache(maxsize=1)
def _dct_matrix() -> np.ndarray:
    n = DCT_SIDE
    k = np.arange(n)[:, None]
    i = np.arange(n)[None, :]
    matrix = np.cos(np.pi * (2 * i + 1) * k / (2 * n)) * np.sqrt(2.0 / n)
    matrix[0] /= np.sqrt(2.0)
    return matrix


def perceptual_hash(gray: np.ndarray) -> int:
    """64-битный pHash по снимку в градациях серого (uint8)."""
    small = Image.fromarray(gray).resize((DCT_SIDE, DCT_SIDE), Image.Resampling.LANCZOS)
    pixels = np.asarray(small, dtype=np.float64)
    dct = _dct_matrix()
    low = (dct @ pixels @ dct.T)[:HASH_SIDE, :HASH_SIDE]
    median = np.median(low.flatten()[1:])  # DC-составляющую в медиану не берём
    bits = (low > median).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


@dataclass
class SimilarGroup:
    """Группа визуально похожих кадров. `records[0]` — рекомендованный."""

    records: list[PhotoRecord] = field(default_factory=list)
    reason: str = ""
    max_distance: int = 0  # наибольшее расстояние между соседями по группе
    group_id: int = 0

    @property
    def recommended(self) -> PhotoRecord:
        return self.records[0]

    @recommended.setter
    def recommended(self, record: PhotoRecord) -> None:
        self.records.remove(record)
        self.records.insert(0, record)
        for member in self.records:
            member.is_similar_recommended = member is record

    @property
    def members(self) -> list[PhotoRecord]:
        return self.records

    @property
    def others(self) -> list[PhotoRecord]:
        return self.records[1:]


def _pixels(record: PhotoRecord) -> int:
    return (record.width or 0) * (record.height or 0)


def _rank_key(record: PhotoRecord):
    return (
        _CATEGORY_ORDER.get(record.category, len(_CATEGORY_ORDER)),
        -_pixels(record),
        -record.size_bytes,
        record.name.lower(),
    )


def _reason(ranked: list[PhotoRecord]) -> str:
    best, other = ranked[0], ranked[1]
    if _CATEGORY_ORDER.get(best.category, 9) < _CATEGORY_ORDER.get(other.category, 9):
        return SIMILAR_REASON_QUALITY.format(category=best.category)
    if _pixels(best) > _pixels(other):
        return SIMILAR_REASON_RESOLUTION.format(resolution=best.resolution)
    if best.size_bytes > other.size_bytes:
        return SIMILAR_REASON_SIZE.format(size=format_size(best.size_bytes))
    return SIMILAR_REASON_FIRST


def _clear(records: list[PhotoRecord]) -> None:
    for record in records:
        record.similar_group = None
        record.similar_note = None
        record.is_similar_recommended = False


def find_similar(source, max_distance: int = SIMILAR_MAX_DISTANCE) -> list[SimilarGroup]:
    """Найти группы визуально похожих кадров и проставить `similar_*` в записях.

    `source` — список записей или ScanResult (тогда группы кладутся в `similar_groups`).
    Нужен `norm_gray`; без него и для битых файлов запись пропускается. Прежние
    пометки сбрасываются при каждом вызове, поэтому порог можно менять на лету.
    """
    result = source if hasattr(source, "records") else None
    records: list[PhotoRecord] = result.records if result is not None else source
    _clear(records)

    # Один представитель на точную группу, однотонные кадры не сравниваем.
    candidates: list[PhotoRecord] = []
    for record in records:
        if not record.ok or record.norm_gray is None:
            continue
        if record.duplicate_group is not None and not record.is_dup_recommended:
            continue
        if float(record.norm_gray.std()) < SIMILAR_MIN_STD:
            continue
        candidates.append(record)

    hashes = [perceptual_hash(r.norm_gray) for r in candidates]
    parent = list(range(len(candidates)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edges: list[tuple[int, int, int]] = []
    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            distance = hamming(hashes[i], hashes[j])
            if distance <= max_distance:
                edges.append((i, j, distance))
                parent[root(i)] = root(j)

    components: dict[int, list[int]] = {}
    for i in range(len(candidates)):
        components.setdefault(root(i), []).append(i)

    groups: list[SimilarGroup] = []
    for indices in components.values():
        if len(indices) < 2:
            continue
        members = sorted((candidates[i] for i in indices), key=_rank_key)
        member_set = set(indices)
        distance = max((d for i, j, d in edges if i in member_set), default=0)
        groups.append(SimilarGroup(records=members, reason=_reason(members), max_distance=distance))

    groups.sort(key=lambda group: group.recommended.name.lower())
    for group_id, group in enumerate(groups):
        group.group_id = group_id
        best = group.recommended
        best.similar_note = SIMILAR_NOTE_RECOMMENDED.format(
            names=", ".join(r.name for r in group.others)
        )
        for record in group.others:
            record.similar_note = SIMILAR_NOTE_OTHER.format(name=best.name)
        for record in group.records:
            record.similar_group = group_id
            record.is_similar_recommended = record is best
    if result is not None:
        result.similar_groups = groups
    return groups
