"""Реестр: содержимое registry.csv и registry.xlsx, errors.csv, статистика, сводка.

Колонки и их порядок зафиксированы ТЗ 4.6 — тесты держат этот контракт.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import pytest

from archiveprep.config import (
    ADVISORY_NOTE,
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    ERRORS_DUPLICATE_COLUMN,
    ERRORS_INTACT_COLUMN,
)
from archiveprep.core.registry import (
    ERRORS_COLUMNS,
    REGISTRY_COLUMNS,
    compute_statistics,
    write_registry,
    write_summary,
)
from archiveprep.core.scan import PhotoRecord, ScanResult

openpyxl = pytest.importorskip("openpyxl")


def make_record(name: str, **kwargs) -> PhotoRecord:
    defaults = dict(
        path=Path(name),
        name=name,
        extension=".jpg",
        ok=True,
        size_bytes=1024,
        sha256="a" * 64,
    )
    defaults.update(kwargs)
    return PhotoRecord(**defaults)


@pytest.fixture
def result() -> ScanResult:
    """Опись из трёх читаемых снимков и одного битого файла."""
    selected = make_record(
        "IMG_1.jpg",
        size_bytes=2048,
        sha256="1" * 64,
        image_format="JPEG",
        width=4000,
        height=3000,
        taken_at=datetime(2026, 5, 17, 9, 30),
        date_source="EXIF DateTimeOriginal",
        author="Иванов И. И.",
        category=CATEGORY_OK,
        decision="selected",
        new_name="F708_001.jpg",
        copy_sha256="1" * 64,
        copy_ok=True,
    )
    excluded = make_record(
        "IMG_2.jpg",
        sha256="2" * 64,
        image_format="PNG",
        width=800,
        height=600,
        category=CATEGORY_DEFECT,
        defects=["яркость 45.2 < 60.0 → недостаточная яркость"],
        decision="excluded",
        duplicate_group=1,
        duplicate_note="идентичен IMG_3.jpg",
    )
    undecided = make_record(
        "sub/IMG_3.jpg",
        sha256="2" * 64,
        image_format="PNG",
        width=800,
        height=600,
        category=CATEGORY_REVIEW,
        decision="undecided",
        duplicate_group=1,
        is_dup_recommended=True,
    )
    broken = make_record(
        "broken.jpg",
        ok=False,
        sha256="2" * 64,
        size_bytes=0,
        error="файл пустой",
    )
    return ScanResult(folder=Path("source"), records=[selected, excluded, undecided, broken])


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        return list(reader.fieldnames or []), list(reader)


def read_xlsx(path: Path) -> list[list]:
    wb = openpyxl.load_workbook(path)
    try:
        return [list(row) for row in wb["Реестр"].iter_rows(values_only=True)]
    finally:
        wb.close()


# --- registry.csv ------------------------------------------------------------


def test_write_registry_creates_all_files(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path / "out")
    assert set(paths) == {"xlsx", "csv", "errors_csv"}
    assert all(p.exists() and p.stat().st_size > 0 for p in paths.values())
    assert paths["xlsx"].name == "registry.xlsx" and paths["csv"].name == "registry.csv"


def test_csv_columns_match_spec_order(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    header, rows = read_csv(paths["csv"])
    assert header == list(REGISTRY_COLUMNS)
    assert len(rows) == 3  # битый файл в реестр не попадает


def test_csv_row_content(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    _, rows = read_csv(paths["csv"])
    first = rows[0]
    assert first["№ п/п"] == "1"
    assert first["Исходное имя"] == "IMG_1.jpg"
    assert first["Новое имя"] == "F708_001.jpg"
    assert first["Авторы"] == "Иванов И. И."
    assert first["Дата съёмки"] == "2026-05-17 09:30"
    assert first["Формат"] == "JPEG"
    assert first["Размер файла, байт"] == "2048"
    assert first["Разрешение"] == "4000×3000"
    assert first["Результат проверки"] == CATEGORY_OK
    assert first["Результат отбора"] == "отобран"
    assert first["SHA-256 оригинала"] == first["SHA-256 копии"] == "1" * 64
    assert first["Копия сверена"] == "да"
    assert first["Источник даты"] == "EXIF DateTimeOriginal"


def test_csv_decisions_defects_and_duplicates(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    _, rows = read_csv(paths["csv"])
    assert [r["Результат отбора"] for r in rows] == ["отобран", "исключён", "не решено"]
    assert rows[1]["Выявленные недостатки"] == "яркость 45.2 < 60.0 → недостаточная яркость"
    assert rows[0]["Выявленные недостатки"] == ""
    assert rows[1]["Наличие дубликатов"] == "идентичен IMG_3.jpg"
    assert rows[2]["Наличие дубликатов"] == "группа 1"  # без пояснения — номер группы
    assert rows[0]["Наличие дубликатов"] == ""
    # не скопированные файлы: пустые поля копии, а не «нет»
    assert rows[1]["Копия сверена"] == "" and rows[1]["SHA-256 копии"] == ""


def test_csv_is_excel_friendly_utf8_bom(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    raw = paths["csv"].read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM: Excel не ломает кириллицу
    assert "№ п/п" in raw.decode("utf-8-sig")


def test_subfolder_path_kept_in_row(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    _, rows = read_csv(paths["csv"])
    assert rows[2]["Исходное имя"] == rows[2]["Относительный путь"] == "sub/IMG_3.jpg"


# --- registry.xlsx -----------------------------------------------------------


def test_xlsx_header_and_rows_match_csv(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    sheet = read_xlsx(paths["xlsx"])
    assert sheet[0] == list(REGISTRY_COLUMNS)
    assert len(sheet) == 4  # заголовок + 3 читаемых снимка

    _, csv_rows = read_csv(paths["csv"])
    for xlsx_row, csv_row in zip(sheet[1:], csv_rows):
        assert [("" if v is None else str(v)) for v in xlsx_row] == [
            csv_row[col] for col in REGISTRY_COLUMNS
        ]


def test_xlsx_header_is_highlighted(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    wb = openpyxl.load_workbook(paths["xlsx"])
    try:
        cell = wb["Реестр"].cell(row=1, column=1)
        assert cell.font.bold
        assert "4F81BD" in str(cell.fill.start_color.rgb)
    finally:
        wb.close()


def test_empty_registry_still_has_header(tmp_path: Path):
    paths = write_registry(ScanResult(folder=Path("source"), records=[]), tmp_path)
    # errors.csv пишется всегда: без битых файлов — одна шапка
    assert read_csv(paths["errors_csv"]) == (list(ERRORS_COLUMNS), [])
    assert read_csv(paths["csv"]) == (list(REGISTRY_COLUMNS), [])
    assert read_xlsx(paths["xlsx"]) == [list(REGISTRY_COLUMNS)]


# --- errors.csv --------------------------------------------------------------


def test_errors_csv_has_reason_and_sha_match(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path)
    header, rows = read_csv(paths["errors_csv"])
    assert header == [
        "Исходное имя",
        "Размер файла, байт",
        "SHA-256",
        "Причина ошибки",
        ERRORS_DUPLICATE_COLUMN,
        ERRORS_INTACT_COLUMN,
    ]
    assert len(rows) == 1
    assert rows[0][ERRORS_INTACT_COLUMN] == ""
    assert rows[0]["Исходное имя"] == "broken.jpg"
    assert rows[0]["Причина ошибки"] == "файл пустой"
    # битый файл в группы дублей не входит, но совпадение по SHA-256 показываем
    assert "IMG_2.jpg" in rows[0][ERRORS_DUPLICATE_COLUMN]
    assert "sub/IMG_3.jpg" in rows[0][ERRORS_DUPLICATE_COLUMN]


def test_errors_csv_can_be_skipped(result: ScanResult, tmp_path: Path):
    paths = write_registry(result, tmp_path, include_errors=False)
    assert "errors_csv" not in paths
    assert not (tmp_path / "errors.csv").exists()


# --- статистика и сводка -----------------------------------------------------


def test_compute_statistics(result: ScanResult):
    stats = compute_statistics(result)
    assert (stats.total, stats.readable, stats.errors) == (4, 3, 1)
    assert (stats.ok, stats.needs_review, stats.with_defects) == (1, 1, 1)
    assert (stats.selected, stats.excluded, stats.undecided) == (1, 1, 1)
    assert (stats.duplicate_groups, stats.duplicate_files) == (0, 0)


def test_summary_text_has_numbers_and_advisory_note(result: ScanResult, tmp_path: Path):
    stats = compute_statistics(result)
    path = write_summary(result, stats, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert path.name == "summary.txt"
    assert "В папке файлов-кандидатов: 4" in text
    assert "успешно обработано: 3" in text
    assert "с ошибками: 1" in text
    assert "отобрано: 1" in text
    assert ADVISORY_NOTE in text  # результат рекомендательный


def test_registry_core_has_no_streamlit_import():
    from archiveprep.core import registry

    assert "streamlit" not in Path(registry.__file__).read_text(encoding="utf-8")
