"""CLI: полный цикл без интерфейса, коды выхода и сообщения без трейсбека."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path

import pytest

from archiveprep import config as C
from archiveprep.__main__ import EXIT_BAD_INPUT, EXIT_OK, main

from conftest import READABLE_NAMES


def snapshot(folder: Path) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir()) if p.is_file()
    }


def only_output_dir(out_root: Path) -> Path:
    dirs = [p for p in out_root.iterdir() if p.is_dir()]
    assert len(dirs) == 1
    return dirs[0]


def test_full_run_creates_copies_and_registry(photo_dir: Path, tmp_path: Path, capsys):
    before = snapshot(photo_dir)
    out_root = tmp_path / "out"

    code = main([str(photo_dir), "--out", str(out_root), "--template", "F708_OP1_D25_{###}", "--select", "ok,review,defect", "-q"])

    assert code == EXIT_OK, capsys.readouterr().err
    out_dir = only_output_dir(out_root)
    copies = sorted(p.name for p in out_dir.iterdir() if p.name.startswith("F708_OP1_D25_"))
    # Все читаемые, кроме одного экземпляра из пары дублей normal.jpg / normal_copy.JPEG.
    assert len(copies) == len(READABLE_NAMES) - 1
    assert copies[0] == "F708_OP1_D25_001.jpg"
    assert any(name.endswith(".tiff") for name in copies)
    assert (out_dir / "registry.csv").exists()

    with (out_dir / "registry.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    copied_rows = [r for r in rows if r["Новое имя"]]
    assert len(copied_rows) == len(copies)
    assert all(r["Копия сверена"] == "да" for r in copied_rows)

    out = capsys.readouterr().out
    assert "сверено по SHA-256" in out
    # Исходная папка не изменилась.
    assert snapshot(photo_dir) == before


def test_duplicate_pair_gives_one_copy(photo_dir: Path, tmp_path: Path):
    out_root = tmp_path / "out"
    assert main([str(photo_dir), "--out", str(out_root), "--select", "ok,review,defect", "-q"]) == EXIT_OK
    out_dir = only_output_dir(out_root)
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in out_dir.iterdir() if p.name.startswith("ArchivePrep_")]
    assert len(hashes) == len(set(hashes))


def test_dry_run_writes_registry_without_copies(photo_dir: Path, tmp_path: Path, capsys):
    """--dry-run: анализ, реестр, сводка и журнал; копий нет, «Новое имя» пустое (SPEC-app-cli)."""
    before = snapshot(photo_dir)
    out_root = tmp_path / "out"
    assert main([str(photo_dir), "--out", str(out_root), "--dry-run", "--template", "A_{n}"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "-> A_1." in out
    assert "--dry-run" in out

    out_dir = only_output_dir(out_root)
    names = {p.name for p in out_dir.iterdir()}
    assert {"registry.csv", "registry.xlsx", "summary.txt", "errors.csv", C.DECISIONS_LOG_NAME} <= names
    assert not any(n.startswith("A_") for n in names), "в --dry-run файлы не копируются"
    with (out_dir / "registry.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    assert rows and all(r["Новое имя"] == "" for r in rows)
    assert "--dry-run" in (out_dir / "summary.txt").read_text(encoding="utf-8")
    assert snapshot(photo_dir) == before


def test_cli_auto_select_goes_to_decisions_log(photo_dir: Path, tmp_path: Path):
    """Автоотбор и выбор в группе дублей записаны в decisions_log.csv."""
    out_root = tmp_path / "out"
    assert main([str(photo_dir), "--out", str(out_root), "--select", "ok,review,defect", "-q"]) == EXIT_OK
    log_path = only_output_dir(out_root) / C.DECISIONS_LOG_NAME
    with log_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=";"))
    assert rows[0] == list(C.DECISIONS_LOG_COLUMNS)
    sources = {row[1] for row in rows[1:]}
    assert C.SOURCE_LABELS["bulk"] in sources
    assert C.SOURCE_LABELS["duplicate"] in sources


def test_start_number(photo_dir: Path, tmp_path: Path, capsys):
    assert main([str(photo_dir), "--out", str(tmp_path / "out"), "--dry-run", "--template", "N_{###}", "--start", "42"]) == EXIT_OK
    assert "N_042." in capsys.readouterr().out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (lambda d, t: [str(t / "missing")], "Папка не найдена"),
        (lambda d, t: [str(t / "empty")], "нет изображений"),
        (lambda d, t: [str(d), "--template", "F708", "--out", str(t / "o")], "{###}"),
        (lambda d, t: [str(d), "--select", "good", "--out", str(t / "o")], "Неизвестная категория"),
        (lambda d, t: [str(d), "--out", str(d / "out")], "внутри исходной"),
    ],
)
def test_user_errors_give_code_1_without_traceback(photo_dir: Path, tmp_path: Path, capsys, args, message):
    (tmp_path / "empty").mkdir()
    before = snapshot(photo_dir)

    code = main(args(photo_dir, tmp_path))

    captured = capsys.readouterr()
    assert code == EXIT_BAD_INPUT == 1
    assert message in captured.err
    assert "Traceback" not in captured.err + captured.out
    assert snapshot(photo_dir) == before
    assert not (photo_dir / "out").exists()


def test_empty_select_copies_only_duplicate_choice(photo_dir: Path, tmp_path: Path):
    # Без категорий автоотбора отобран только рекомендованный экземпляр из группы дублей.
    code = main([str(photo_dir), "--select", "", "--out", str(tmp_path / "o"), "-q"])
    assert code == EXIT_OK
    out_dir = only_output_dir(tmp_path / "o")
    assert len([p for p in out_dir.iterdir() if p.name.startswith("ArchivePrep_")]) == 1
