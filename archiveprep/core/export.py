"""Экспорт отобранных снимков: выходная папка, копии, сверка по SHA-256. ТЗ 4.5, 7.

Единственное место в проекте, где создаются копии фотографий. Гарантии:

- оригиналы открываются только на чтение, ничего не удаляется и не перемещается;
- выходная папка каждый раз новая и не лежит внутри исходной;
- копия пишется в режиме ``'xb'``: существующий файл — ошибка, а не перезапись;
- каждая копия сверяется с оригиналом по SHA-256;
- ошибка на одном файле не останавливает экспорт, а попадает в ``failed_copies``.

Реестр (``registry.py``) пишет вызывающий код — так ``--dry-run`` получает реестр
без единой копии. Порядок вызовов в CLI и UI одинаковый:

1. ``out_dir = create_output_dir(out_root, source_dir)``
2. ``taken = existing_names(out_dir)``
3. ``plan = build_preview(records, template, start, existing_names=taken)``
4. при ``plan.has_conflicts`` — стоп, копирование не начинается
5. ``copy_selected(plan, out_dir)``
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from archiveprep.config import (
    MSG_EXPORT_COPY_FAILED,
    MSG_EXPORT_HAS_CONFLICTS,
    MSG_EXPORT_HASH_MISMATCH,
    MSG_EXPORT_NAME_TAKEN,
    MSG_EXPORT_NO_SPACE,
    MSG_EXPORT_NOT_WRITABLE,
    MSG_EXPORT_OUT_INSIDE,
    OUTPUT_DIR_PREFIX,
    OUTPUT_DIR_TIME_FORMAT,
)
from archiveprep.core.osutil import is_inside
from archiveprep.core.rename import RenamePlan
from archiveprep.core.scan import format_size, sha256_of_file

ProgressCallback = Callable[[int, int, str], None]

#: Запас свободного места сверх суммарного размера копий (15 %).
FREE_SPACE_MARGIN = 1.15
_COPY_CHUNK = 1024 * 1024
_PROBE_NAME = ".archiveprep_write_probe"


class ExportError(Exception):
    """Ошибка экспорта. Текст показывается пользователю как есть, без трейсбека."""


@dataclass(frozen=True)
class ExportResult:
    out_dir: Path
    copied: int
    verified: int
    failed_copies: tuple[tuple[str, str], ...]  # (исходное имя, причина)
    elapsed_sec: float

    @property
    def all_verified(self) -> bool:
        return not self.failed_copies and self.verified == self.copied


# --- выходная папка ----------------------------------------------------------


def create_output_dir(base: Path, source_dir: Path, now: datetime | None = None) -> Path:
    """Создать новую папку ``base/ArchivePrep_ГГГГ-ММ-ДД_ЧЧ-ММ-СС``.

    Никогда не переиспользует существующую: при совпадении метки времени
    добавляет суффикс ``_2``, ``_3``. Бросает ExportError, если папка
    внутри исходной или в базовую папку нельзя писать.
    """
    base = Path(base)
    if is_inside(base, Path(source_dir)):
        raise ExportError(MSG_EXPORT_OUT_INSIDE)

    try:
        base.mkdir(parents=True, exist_ok=True)
        _probe_writable(base)
    except OSError as exc:
        raise ExportError(MSG_EXPORT_NOT_WRITABLE.format(path=base, error=exc)) from exc

    stamp = (now or datetime.now()).strftime(OUTPUT_DIR_TIME_FORMAT)
    stem = OUTPUT_DIR_PREFIX + stamp
    suffix = 1
    while True:
        candidate = base / (stem if suffix == 1 else f"{stem}_{suffix}")
        try:
            candidate.mkdir(exist_ok=False)
        except FileExistsError:
            suffix += 1
            continue
        except OSError as exc:
            raise ExportError(MSG_EXPORT_NOT_WRITABLE.format(path=base, error=exc)) from exc
        return candidate


def _probe_writable(directory: Path) -> None:
    probe = directory / _PROBE_NAME
    with probe.open("xb"):
        pass
    probe.unlink()


def existing_names(out_dir: Path) -> frozenset[str]:
    """Занятые имена в папке, приведённые через casefold(). Нет папки — пустое множество."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        return frozenset()
    return frozenset(item.name.casefold() for item in out_dir.iterdir())


# --- копирование -------------------------------------------------------------


def clear_copy_results(records) -> None:
    """Забыть результаты прошлого экспорта (``new_name``, ``copy_sha256``, ``copy_ok``).

    Вызывается перед каждым экспортом по всем записям описи: иначе снимок,
    исключённый после прошлого экспорта, попадёт в новый реестр со старым
    именем и пометкой «Копия сверена: да», хотя в новой папке его нет.
    """
    for record in records:
        record.new_name = None
        record.copy_sha256 = None
        record.copy_ok = None


def copy_selected(
    plan: RenamePlan,
    out_dir: Path,
    progress: ProgressCallback | None = None,
) -> ExportResult:
    """Скопировать файлы плана под новыми именами и сверить каждую копию по SHA-256.

    Заполняет у записей ``new_name``, ``copy_sha256``, ``copy_ok``.
    """
    started = time.perf_counter()
    out_dir = Path(out_dir)

    # Защита от потери данных не должна зависеть от дисциплины вызывающего кода.
    if plan.has_conflicts:
        raise ExportError(MSG_EXPORT_HAS_CONFLICTS)

    items = list(plan.items)
    _check_free_space(out_dir, sum(item.record.size_bytes for item in items))

    copied = 0
    verified = 0
    failed: list[tuple[str, str]] = []

    for done, item in enumerate(items, start=1):
        record = item.record
        clear_copy_results([record])  # без следов прошлого экспорта, даже если копия не удастся
        dst = out_dir / item.new_name
        if dst.exists():
            record.copy_ok = False
            failed.append((record.name, MSG_EXPORT_NAME_TAKEN))
        else:
            try:
                _copy_exclusive(Path(record.path), dst)
                copied += 1
                record.copy_sha256 = sha256_of_file(dst)
                if record.copy_sha256 == record.sha256:
                    record.copy_ok = True
                    record.new_name = item.new_name
                    verified += 1
                else:
                    record.copy_ok = False
                    failed.append((record.name, MSG_EXPORT_HASH_MISMATCH))
            except FileExistsError:
                record.copy_ok = False
                failed.append((record.name, MSG_EXPORT_NAME_TAKEN))
            except OSError as exc:
                record.copy_ok = False
                failed.append((record.name, MSG_EXPORT_COPY_FAILED.format(error=exc)))

        if progress:
            progress(done, len(items), item.new_name)

    return ExportResult(
        out_dir=out_dir,
        copied=copied,
        verified=verified,
        failed_copies=tuple(failed),
        elapsed_sec=time.perf_counter() - started,
    )


def _copy_exclusive(src: Path, dst: Path) -> None:
    """Копия в режиме 'xb' (не перезаписывает) с сохранением времени изменения."""
    with src.open("rb") as fin, dst.open("xb") as fout:
        shutil.copyfileobj(fin, fout, _COPY_CHUNK)
    shutil.copystat(src, dst)


def _check_free_space(out_dir: Path, total_bytes: int) -> None:
    need = int(total_bytes * FREE_SPACE_MARGIN)
    free = shutil.disk_usage(out_dir).free
    if free < need:
        raise ExportError(MSG_EXPORT_NO_SPACE.format(need=format_size(need), free=format_size(free)))
