"""Точные дубликаты: файлы с одинаковым SHA-256 независимо от имени.

В группы попадают только читаемые файлы. Битые файлы с одинаковым содержимым
в группы не входят, но получают пометку `duplicate_note`. Для битого файла ищется
и его целая копия: читаемый файл, в котором целиком встречаются уцелевшие байты.
Модуль ничего не удаляет: он только предлагает экземпляр и объясняет выбор.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from archiveprep.config import (
    DUP_NOTE_BROKEN,
    DUP_NOTE_BROKEN_BASE,
    DUP_NOTE_INTACT,
    DUP_NOTE_COPY,
    DUP_NOTE_RECOMMENDED,
    DUP_REASON_IDENTICAL,
    DUP_REASON_RESOLUTION,
    DUP_REASON_SIZE,
    INTACT_COPY_MIN_BYTES,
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


def _surviving_bytes(data: bytes) -> bytes:
    """Содержимое битого файла без нулевых байтов в начале и в конце."""
    return data.strip(b"\x00")


def _find_intact_copies(records: list[PhotoRecord]) -> None:
    """Для битых файлов найти читаемые файлы, в которых целиком лежат их уцелевшие байты.

    Типичная порча архива: начало файла обнулено, хвост обрезан, а середина совпадает
    с оригиналом байт в байт. Читаемые файлы читаются по одному и только если есть
    что искать. Короткие остатки (меньше INTACT_COPY_MIN_BYTES) не сравниваются:
    пара байтов вроде маркера конца JPEG есть в любом снимке.
    """
    broken: list[tuple[PhotoRecord, bytes]] = []
    for record in records:
        if record.ok or record.size_bytes < INTACT_COPY_MIN_BYTES:
            continue
        try:
            rest = _surviving_bytes(record.path.read_bytes())
        except OSError:
            continue
        if len(rest) >= INTACT_COPY_MIN_BYTES:
            broken.append((record, rest))
    if not broken:
        return

    readable = sorted((r for r in records if r.ok), key=lambda record: record.name.lower())
    shortest = min(len(rest) for _, rest in broken)
    for candidate in readable:
        if candidate.size_bytes < shortest:
            continue
        try:
            data = candidate.path.read_bytes()
        except OSError:
            continue
        for record, rest in broken:
            if len(rest) <= len(data) and rest in data:
                record.intact_copies.append(candidate.name)

    for record, _ in broken:
        if record.intact_copies:
            part = DUP_NOTE_INTACT.format(names=", ".join(record.intact_copies))
            record.duplicate_note = f"{record.duplicate_note or DUP_NOTE_BROKEN_BASE}; {part}"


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
        record.intact_copies = []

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

    _find_intact_copies(records)

    groups.sort(key=lambda group: group.recommended.name.lower())
    for group_id, group in enumerate(groups):
        group.group_id = group_id
        for record in group.records:
            record.duplicate_group = group_id
            record.is_dup_recommended = record is group.recommended
    if result is not None:
        result.duplicate_groups = groups
    return groups
