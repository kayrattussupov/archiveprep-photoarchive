"""Экспорт: новая папка, копии в режиме 'xb', сверка SHA-256, оригиналы не тронуты."""

from __future__ import annotations

import hashlib
import os
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

from archiveprep import config
from archiveprep.core import export
from archiveprep.core.export import (
    ExportError,
    clear_copy_results,
    copy_selected,
    create_output_dir,
    existing_names,
)
from archiveprep.core.rename import build_preview
from archiveprep.core.scan import PhotoRecord

NOW = datetime(2026, 12, 2, 17, 40, 12)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(folder: Path) -> dict[str, tuple[str, int]]:
    return {p.name: (sha(p), p.stat().st_mtime_ns) for p in sorted(folder.iterdir())}


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "source"
    folder.mkdir()
    for i, payload in enumerate([b"alpha" * 100, b"beta" * 200, b"gamma" * 300], start=1):
        f = folder / f"IMG_{i}.jpg"
        f.write_bytes(payload)
        os.utime(f, (1_600_000_000, 1_600_000_000 + i))
    return folder


def records(folder: Path, decision: str = "selected") -> list[PhotoRecord]:
    result = []
    for path in sorted(folder.iterdir()):
        result.append(
            PhotoRecord(
                path=path,
                name=path.name,
                extension=path.suffix,
                ok=True,
                decision=decision,
                size_bytes=path.stat().st_size,
                sha256=sha(path),
            )
        )
    return result


# --- create_output_dir -------------------------------------------------------


def test_output_dir_name_has_timestamp(tmp_path: Path, source: Path):
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    assert out.name == "ArchivePrep_2026-12-02_17-40-12"
    assert out.is_dir() and not any(out.iterdir())


def test_output_dir_never_reused(tmp_path: Path, source: Path):
    first = create_output_dir(tmp_path / "out", source, now=NOW)
    (first / "keep.txt").write_text("x")
    second = create_output_dir(tmp_path / "out", source, now=NOW)
    third = create_output_dir(tmp_path / "out", source, now=NOW)
    assert second.name.endswith("_2") and third.name.endswith("_3")
    assert (first / "keep.txt").read_text() == "x"


@pytest.mark.parametrize("inner", [".", "sub", "sub/../sub2"])
def test_output_dir_inside_source_rejected(source: Path, inner: str):
    with pytest.raises(ExportError, match="внутри исходной"):
        create_output_dir(source / inner, source, now=NOW)
    assert sorted(p.name for p in source.iterdir()) == ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"]


def test_output_dir_not_writable_is_user_message(tmp_path: Path, source: Path, monkeypatch):
    def deny(_directory):
        raise PermissionError("доступ запрещён")

    monkeypatch.setattr(export, "_probe_writable", deny)
    with pytest.raises(ExportError, match="Нет прав на запись"):
        create_output_dir(tmp_path / "out", source, now=NOW)


def test_existing_names_casefolded_and_missing_dir(tmp_path: Path):
    assert existing_names(tmp_path / "nope") == frozenset()
    (tmp_path / "F_001.JPG").write_bytes(b"x")
    assert existing_names(tmp_path) == frozenset({"f_001.jpg"})


# --- copy_selected -----------------------------------------------------------


def test_copies_verified_and_originals_untouched(tmp_path: Path, source: Path):
    before = snapshot(source)
    recs = records(source)
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    plan = build_preview(recs, "F708_{###}", 1, existing_names(out))

    calls = []
    result = copy_selected(plan, out, progress=lambda d, t, n: calls.append((d, t, n)))

    assert (result.copied, result.verified, result.failed_copies) == (3, 3, ())
    assert result.all_verified
    assert sorted(p.name for p in out.iterdir()) == ["F708_001.jpg", "F708_002.jpg", "F708_003.jpg"]
    for rec in recs:
        copy = out / rec.new_name
        assert rec.copy_ok is True and rec.copy_sha256 == rec.sha256 == sha(copy)
        assert copy.stat().st_mtime_ns == rec.path.stat().st_mtime_ns  # дата файла сохранена
    assert calls[-1] == (3, 3, "F708_003.jpg")
    assert snapshot(source) == before


def test_only_selected_are_copied(tmp_path: Path, source: Path):
    recs = records(source)
    recs[1].decision = "excluded"
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    result = copy_selected(build_preview(recs, "F_{n}", 1), out)
    assert result.copied == 2
    assert recs[1].copy_ok is None and recs[1].new_name in (None, "")


def test_refuses_plan_with_conflicts(tmp_path: Path, source: Path):
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    (out / "F_001.jpg").write_bytes(b"old")
    plan = build_preview(records(source), "F_{###}", 1, existing_names(out))
    assert plan.has_conflicts
    with pytest.raises(ExportError):
        copy_selected(plan, out)
    assert (out / "F_001.jpg").read_bytes() == b"old"
    assert sorted(p.name for p in out.iterdir()) == ["F_001.jpg"]


def test_name_taken_after_preview_is_not_overwritten(tmp_path: Path, source: Path):
    recs = records(source)
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    plan = build_preview(recs, "F_{###}", 1, existing_names(out))
    (out / "F_002.jpg").write_bytes(b"appeared meanwhile")  # появился между предпросмотром и копией

    result = copy_selected(plan, out)

    assert (out / "F_002.jpg").read_bytes() == b"appeared meanwhile"
    assert result.copied == 2 and result.verified == 2
    assert result.failed_copies == (("IMG_2.jpg", config.MSG_EXPORT_NAME_TAKEN),)
    assert recs[1].copy_ok is False


def test_hash_mismatch_marks_copy_unverified(tmp_path: Path, source: Path, monkeypatch):
    recs = records(source)
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    plan = build_preview(recs, "F_{###}", 1)
    monkeypatch.setattr(export, "sha256_of_file", lambda _p: "0" * 64)

    result = copy_selected(plan, out)

    assert result.copied == 3 and result.verified == 0
    assert all(reason == config.MSG_EXPORT_HASH_MISMATCH for _, reason in result.failed_copies)
    assert all(r.copy_ok is False for r in recs)


def test_one_unreadable_file_does_not_stop_export(tmp_path: Path, source: Path):
    recs = records(source)
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    plan = build_preview(recs, "F_{###}", 1)
    recs[0].path.rename(source / "gone.jpg")  # оригинал исчез после описи

    result = copy_selected(plan, out)

    assert result.copied == 2 and result.verified == 2
    assert len(result.failed_copies) == 1 and result.failed_copies[0][0] == "IMG_1.jpg"
    assert not (out / "F_001.jpg").exists()


def test_not_enough_space_stops_before_copying(tmp_path: Path, source: Path, monkeypatch):
    out = create_output_dir(tmp_path / "out", source, now=NOW)
    plan = build_preview(records(source), "F_{###}", 1)
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(export.shutil, "disk_usage", lambda _p: Usage(10, 10, 0))

    with pytest.raises(ExportError, match="Недостаточно места"):
        copy_selected(plan, out)
    assert not any(out.iterdir())


def test_core_has_no_streamlit_import():
    text = Path(export.__file__).read_text(encoding="utf-8")
    assert "streamlit" not in text


def test_second_export_drops_copy_fields_of_now_excluded(tmp_path: Path, source: Path):
    """Повторный экспорт: исключённый после первого экспорта снимок не числится скопированным."""
    recs = records(source)
    first = create_output_dir(tmp_path / "out", source, now=NOW)
    copy_selected(build_preview(recs, "A_{###}", 1, existing_names(first)), first)
    assert recs[0].new_name == "A_001.jpg" and recs[0].copy_ok is True

    recs[0].decision = "excluded"
    second = create_output_dir(tmp_path / "out", source, now=NOW)
    clear_copy_results(recs)
    copy_selected(build_preview(recs, "B_{###}", 1, existing_names(second)), second)

    assert (recs[0].new_name, recs[0].copy_sha256, recs[0].copy_ok) == (None, None, None)
    assert [r.new_name for r in recs[1:]] == ["B_001.jpg", "B_002.jpg"]


def test_failed_copy_has_no_stale_new_name(tmp_path: Path, source: Path, monkeypatch):
    recs = records(source)
    first = create_output_dir(tmp_path / "out", source, now=NOW)
    copy_selected(build_preview(recs, "A_{###}", 1, existing_names(first)), first)

    def broken(_src, _dst):
        raise OSError("диск отвалился")

    monkeypatch.setattr(export, "_copy_exclusive", broken)
    second = create_output_dir(tmp_path / "out", source, now=NOW)
    copy_selected(build_preview(recs, "B_{###}", 1, existing_names(second)), second)
    assert all(r.copy_ok is False and r.new_name is None and r.copy_sha256 is None for r in recs)
