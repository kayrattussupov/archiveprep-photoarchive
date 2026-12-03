"""Точные дубликаты: файлы с одинаковым SHA-256 независимо от имени.

В группы попадают только читаемые файлы. Битые файлы с одинаковым содержимым
в группы не входят, но получают пометку `duplicate_note`.
Модуль ничего не удаляет: он только предлагает экземпляр и объясняет выбор.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from archiveprep.config import (
    DUP_NOTE_BROKEN,
    DUP_NOTE_COPY,
    DUP_NOTE_RECOMMENDED,
    DUP_REASON_IDENTICAL,
    DUP_REASON_RESOLUTION,
    DUP_REASON_SIZE,
)
from archiveprep.core.scan import PhotoRecord, format_size


@dataclass
class DuplicateGroup:
    """Группа одинаковых файлов. `records[0]` — рекомендованный экземпляр."""

    sha256: str
    records: list[PhotoRecord] = field(default_factory=list)
    reason: str = ""
    group_id: int = 0  # порядковый номер группы в результате, с нуля

    @property
    def recommended(self) -> PhotoRecord:
        return self.records[0]

    @recommended.setter
    def recommended(self, record: PhotoRecord) -> None:
        """Пользователь выбрал другой экземпляр: он становится первым в группе."""
        self.records.remove(record)
        self.records.insert(0, record)
        for member in self.records:
            member.is_dup_recommended = member is record

    @property
    def members(self) -> list[PhotoRecord]:
        """Все файлы группы (то же, что `records`), рекомендованный первым."""
        return self.records

    @property
    def others(self) -> list[PhotoRecord]:
        return self.records[1:]


def group_by_hash(records: list[PhotoRecord]) -> dict[str, list[PhotoRecord]]:
    """Словарь `hash → [record, ...]` только для читаемых файлов, у которых есть копии."""
    by_hash: dict[str, list[PhotoRecord]] = {}
    for record in records:
        if record.ok and record.sha256:
            by_hash.setdefault(record.sha256, []).append(record)
    return {digest: group for digest, group in by_hash.items() if len(group) > 1}


def _pixels(record: PhotoRecord) -> int:
    return (record.width or 0) * (record.height or 0)


def _rank(records: list[PhotoRecord]) -> list[PhotoRecord]:
    """Лучший первым: больше разрешение, при равенстве больше файл, затем по имени."""
    by_name = sorted(records, key=lambda record: record.name.lower())
    return sorted(by_name, key=lambda record: (_pixels(record), record.size_bytes), reverse=True)


def _reason(ranked: list[PhotoRecord]) -> str:
    best, runner_up = ranked[0], ranked[1]
    if _pixels(best) > _pixels(runner_up):
        return DUP_REASON_RESOLUTION.format(resolution=best.resolution)
    if best.size_bytes > runner_up.size_bytes:
        return DUP_REASON_SIZE.format(size=format_size(best.size_bytes))
    return DUP_REASON_IDENTICAL


def find_duplicates(source) -> list[DuplicateGroup]:
    """Найти группы точных дубликатов и проставить `duplicate_note` в записях описи.

    `source` — список записей или ScanResult; для ScanResult группы дополнительно
    кладутся в `result.duplicate_groups`. Группы упорядочены по имени рекомендованного
    файла. Записи не удаляются и не перемещаются; прежние пометки перезаписываются.
    """
    result = source if hasattr(source, "records") else None
    records: list[PhotoRecord] = result.records if result is not None else source
    for record in records:
        record.duplicate_note = None
        record.duplicate_group = None
        record.is_dup_recommended = False

    groups: list[DuplicateGroup] = []
    for digest, members in group_by_hash(records).items():
        ranked = _rank(members)
        group = DuplicateGroup(sha256=digest, records=ranked, reason=_reason(ranked))
        group.recommended.duplicate_note = DUP_NOTE_RECOMMENDED.format(
            names=", ".join(record.name for record in group.others)
        )
        for record in group.others:
            record.duplicate_note = DUP_NOTE_COPY.format(name=group.recommended.name)
        groups.append(group)

    broken_by_hash: dict[str, list[PhotoRecord]] = {}
    for record in records:
        if not record.ok and record.sha256 and record.size_bytes > 0:
            broken_by_hash.setdefault(record.sha256, []).append(record)
    for twins in broken_by_hash.values():
        if len(twins) < 2:
            continue
        for record in twins:
            names = ", ".join(other.name for other in twins if other is not record)
            record.duplicate_note = DUP_NOTE_BROKEN.format(names=names)

    groups.sort(key=lambda group: group.recommended.name.lower())
    for group_id, group in enumerate(groups):
        group.group_id = group_id
        for record in group.records:
            record.duplicate_group = group_id
            record.is_dup_recommended = record is group.recommended
    if result is not None:
        result.duplicate_groups = groups
    return groups
