"""Реестр фотодокументов: XLSX, CSV, статистика. ТЗ 4.6, 4.7.

Колонки и порядок фиксированы требованиями задания. Любое изменение
порядка требует согласования с командой.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from archiveprep.config import (
    ADVISORY_NOTE,
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    ERRORS_DUPLICATE_COLUMN,
    ERRORS_INTACT_COLUMN,
    MSG_DUPLICATE_OF,
)
from archiveprep.core.scan import PhotoRecord, ScanResult

# Колонки ТЗ 4.6 (первые 12) + дополнительные (пункт 6, 7)
REGISTRY_COLUMNS = (
    "№ п/п",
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
    "SHA-256 оригинала",
    "SHA-256 копии",
    "Копия сверена",
    "Источник даты",
    "Относительный путь",
)


@dataclass(frozen=True)
class Statistics:
    total: int           # кандидаты-изображения
    readable: int        # успешно обработаны
    errors: int          # не открылись
    with_defects: int    # категория DEFECT
    needs_review: int    # категория REVIEW
    ok: int              # категория OK
    duplicate_groups: int
    duplicate_files: int
    selected: int
    excluded: int
    undecided: int
    similar_groups: int = 0  # визуально похожие (пункт 6 ТЗ)


def compute_statistics(result: ScanResult) -> Statistics:
    readable = result.readable
    return Statistics(
        total=result.total,
        readable=len(readable),
        errors=len(result.errors),
        with_defects=sum(1 for r in readable if r.category == CATEGORY_DEFECT),
        needs_review=sum(1 for r in readable if r.category == CATEGORY_REVIEW),
        ok=sum(1 for r in readable if r.category == CATEGORY_OK),
        duplicate_groups=len(result.duplicate_groups),
        duplicate_files=sum(len(g.members) for g in result.duplicate_groups),
        selected=sum(1 for r in readable if r.decision == "selected"),
        excluded=sum(1 for r in readable if r.decision == "excluded"),
        undecided=sum(1 for r in readable if r.decision == "undecided"),
        similar_groups=len(result.similar_groups),
    )


def _record_to_row(index: int, record: PhotoRecord) -> dict[str, str]:
    taken = record.taken_at.strftime("%Y-%m-%d %H:%M") if record.taken_at else ""
    duplicate_note = ""
    if record.duplicate_group is not None:
        duplicate_note = record.duplicate_note or f"группа {record.duplicate_group}"
    if record.similar_group is not None and record.similar_note:
        duplicate_note = "; ".join(part for part in (duplicate_note, record.similar_note) if part)

    copy_verified = ""
    if record.copy_ok is True:
        copy_verified = "да"
    elif record.copy_ok is False:
        copy_verified = "нет"

    decision_labels = {
        "selected": "отобран",
        "excluded": "исключён",
        "undecided": "не решено",
    }

    return {
        "№ п/п": str(index),
        "Исходное имя": record.name,
        "Новое имя": record.new_name or "",
        "Авторы": record.author or "",
        "Дата съёмки": taken,
        "Формат": record.image_format or "",
        "Размер файла, байт": str(record.size_bytes),
        "Разрешение": record.resolution,
        "Результат проверки": record.category or "",
        "Выявленные недостатки": "; ".join(record.defects),
        "Наличие дубликатов": duplicate_note,
        "Результат отбора": decision_labels.get(record.decision, record.decision),
        "SHA-256 оригинала": record.sha256 or "",
        "SHA-256 копии": record.copy_sha256 or "",
        "Копия сверена": copy_verified,
        "Источник даты": record.date_source or "",
        "Относительный путь": record.name,
    }


def write_registry(
    result: ScanResult,
    out_dir: Path,
    include_errors: bool = True,
) -> dict[str, Path]:
    """Записать registry.xlsx, registry.csv и errors.csv в out_dir.

    Возвращает словарь {'xlsx': Path, 'csv': Path, 'errors_csv': Path}.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [_record_to_row(i, r) for i, r in enumerate(result.records, start=1) if r.ok]

    csv_path = out_dir / "registry.csv"
    _write_csv(rows, csv_path)

    xlsx_path = out_dir / "registry.xlsx"
    _write_xlsx(rows, xlsx_path)

    paths: dict[str, Path] = {"xlsx": xlsx_path, "csv": csv_path}

    if include_errors and result.errors:
        error_rows = [
            {
                "Исходное имя": r.name,
                "Размер файла, байт": str(r.size_bytes),
                "SHA-256": r.sha256 or "",
                "Причина ошибки": r.error or "",
                ERRORS_DUPLICATE_COLUMN: _error_duplicate_note(r, result.records),
                ERRORS_INTACT_COLUMN: ", ".join(r.intact_copies),
            }
            for r in result.errors
        ]
        errors_path = out_dir / "errors.csv"
        _write_csv(error_rows, errors_path, columns=list(error_rows[0]) if error_rows else [])
        paths["errors_csv"] = errors_path

    return paths


def _error_duplicate_note(record: PhotoRecord, records: list[PhotoRecord]) -> str:
    """Битый файл в группы дублей не входит, но совпадение по SHA-256 показываем."""
    if not record.sha256:
        return ""
    same = [r.name for r in records if r is not record and r.sha256 == record.sha256]
    return MSG_DUPLICATE_OF.format(names=", ".join(same)) if same else ""


def write_summary(result: ScanResult, stats: Statistics, out_dir: Path) -> Path:
    """Записать summary.txt с итоговой статистикой."""
    path = out_dir / "summary.txt"
    lines = [
        f"ArchivePrep — сводка",
        f"Исходная папка: {result.folder}",
        f"",
        f"В папке файлов-кандидатов: {stats.total}",
        f"  успешно обработано: {stats.readable}",
        f"  с ошибками: {stats.errors}",
        f"",
        f"Результат проверки качества:",
        f"  без замечаний: {stats.ok}",
        f"  требует проверки: {stats.needs_review}",
        f"  есть признаки недостатков: {stats.with_defects}",
        f"",
        f"Дубликаты:",
        f"  групп: {stats.duplicate_groups}",
        f"  файлов в группах: {stats.duplicate_files}",
        f"  групп визуально похожих: {stats.similar_groups}",
        f"",
        f"Результат отбора:",
        f"  отобрано: {stats.selected}",
        f"  исключено: {stats.excluded}",
        f"  не решено: {stats.undecided}",
        f"",
        ADVISORY_NOTE,
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _write_csv(rows: list[dict], path: Path, columns: list[str] | None = None) -> None:
    if columns is None:
        columns = list(REGISTRY_COLUMNS)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_xlsx(rows: list[dict], path: Path) -> None:
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        return  # openpyxl не установлен — пропустить XLSX

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Реестр"

    header_fill = PatternFill(start_color="4F81BD", end_color="4F81BD", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    for col_idx, col_name in enumerate(REGISTRY_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col_name)
        cell.fill = header_fill
        cell.font = header_font

    for row_idx, row in enumerate(rows, start=2):
        for col_idx, col_name in enumerate(REGISTRY_COLUMNS, start=1):
            ws.cell(row=row_idx, column=col_idx, value=row.get(col_name, ""))

    # Автоширина колонок
    for col_idx, col_name in enumerate(REGISTRY_COLUMNS, start=1):
        max_len = max(
            len(col_name),
            *(len(str(row.get(col_name, ""))) for row in rows),
        ) if rows else len(col_name)
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = min(max_len + 2, 50)

    wb.save(path)
