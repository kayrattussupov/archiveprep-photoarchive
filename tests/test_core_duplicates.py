"""Тесты точных дубликатов: группы по SHA-256, выбор экземпляра, битые файлы."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

from archiveprep.core.duplicates import find_duplicates, group_by_hash
from archiveprep.core.scan import PhotoRecord, scan_folder

DATASET_DIR = Path(__file__).parent / "data" / "archive_space_150"


def _record(name: str, digest: str, width: int, height: int, size: int, ok: bool = True) -> PhotoRecord:
    return PhotoRecord(
        path=Path(name), name=name, extension=Path(name).suffix, size_bytes=size,
        sha256=digest, ok=ok, width=width if ok else None, height=height if ok else None,
        error=None if ok else "Файл повреждён.",
    )


def test_group_by_hash_keeps_only_readable_repeats():
    records = [
        _record("a.jpg", "h1", 10, 10, 100),
        _record("b.jpg", "h1", 10, 10, 100),
        _record("c.jpg", "h2", 10, 10, 100),
        _record("d.jpg", "h3", 0, 0, 50, ok=False),
        _record("e.jpg", "h3", 0, 0, 50, ok=False),
    ]
    groups = group_by_hash(records)
    assert list(groups) == ["h1"]
    assert [r.name for r in groups["h1"]] == ["a.jpg", "b.jpg"]


def test_recommended_has_largest_resolution_with_reason():
    records = [
        _record("small.jpg", "h", 800, 600, 900_000),
        _record("big.jpg", "h", 3547, 2758, 500_000),
    ]
    (group,) = find_duplicates(records)
    assert group.recommended.name == "big.jpg"
    assert group.reason == "больше разрешение 3547×2758"


def test_equal_resolution_prefers_bigger_file():
    records = [
        _record("a.jpg", "h", 100, 100, 1000),
        _record("b.jpg", "h", 100, 100, 5000),
    ]
    (group,) = find_duplicates(records)
    assert group.recommended.name == "b.jpg"
    assert group.reason.startswith("при том же разрешении больше файл")


def test_identical_copies_pick_first_by_name_and_mark_both():
    records = [_record("z.jpg", "h", 50, 50, 10), _record("A.jpg", "h", 50, 50, 10)]
    (group,) = find_duplicates(records)
    assert group.recommended.name == "A.jpg"
    assert "z.jpg" in records[1].duplicate_note
    assert records[0].duplicate_note == "дубликат файла A.jpg"


def test_broken_twins_get_note_but_no_group():
    records = [
        _record("x.jpg", "hb", 0, 0, 10, ok=False),
        _record("y.jpg", "hb", 0, 0, 10, ok=False),
        _record("ok.jpg", "hok", 10, 10, 10),
    ]
    assert find_duplicates(records) == []
    assert "y.jpg" in records[0].duplicate_note and records[0].duplicate_note.startswith("повреждён")
    assert "x.jpg" in records[1].duplicate_note
    assert records[2].duplicate_note is None


def test_nothing_is_deleted_and_notes_reset(tmp_path: Path):
    Image.new("RGB", (40, 30), (10, 200, 30)).save(tmp_path / "one.jpg")
    shutil.copyfile(tmp_path / "one.jpg", tmp_path / "Копия фото.jpg")
    result = scan_folder(tmp_path)
    (group,) = find_duplicates(result.records)
    assert len(group.records) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["one.jpg", "Копия фото.jpg"]
    # повторный вызов не копит старые пометки
    result.records[0].sha256 = "другой"
    assert find_duplicates(result.records) == []
    assert all(r.duplicate_note is None for r in result.records)


def test_photo_dir_duplicate_across_extensions(photo_dir: Path):
    (group,) = find_duplicates(scan_folder(photo_dir).records)
    assert sorted(r.name for r in group.records) == ["normal.jpg", "normal_copy.JPEG"]


@pytest.fixture(scope="module")
def dataset_records():
    return scan_folder(DATASET_DIR, thumbnails=False, analysis=False).records


def test_dataset_has_one_group_of_two(dataset_records):
    expected = json.loads((DATASET_DIR / "expected.json").read_text(encoding="utf-8"))
    groups = find_duplicates(dataset_records)
    assert len(groups) == 1
    assert sorted(r.name for r in groups[0].records) == expected["exact_duplicate_groups"]["readable"][0]
    broken_pair = expected["exact_duplicate_groups"]["broken"][0]
    notes = {r.name: r.duplicate_note for r in dataset_records}
    for name in broken_pair:
        assert notes[name] and notes[name].startswith("повреждён")


# --- целые копии битых файлов ------------------------------------------------


def _noise_jpeg(path: Path, seed: int) -> None:
    import numpy as np

    pixels = np.random.default_rng(seed).integers(0, 256, (160, 160, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(path, quality=90)


def _damage(path: Path, source: Path, keep: float = 0.6) -> None:
    """Как в датасете: начало обнулено, файл обрезан, в конце два нулевых байта."""
    data = source.read_bytes()
    cut = int(len(data) * keep)
    path.write_bytes(b"\x00" * 4096 + data[4096:cut] + b"\x00\x00")


def test_broken_file_points_to_intact_copy(tmp_path: Path):
    _noise_jpeg(tmp_path / "original.jpg", seed=1)
    _noise_jpeg(tmp_path / "other.jpg", seed=2)
    _damage(tmp_path / "damaged.jpg", tmp_path / "original.jpg")
    result = scan_folder(tmp_path, thumbnails=False, analysis=False)
    find_duplicates(result)
    damaged = next(r for r in result.records if r.name == "damaged.jpg")
    assert not damaged.ok
    assert damaged.intact_copies == ["original.jpg"]
    assert damaged.duplicate_note == "повреждён; целая копия: original.jpg"
    assert all(r.intact_copies == [] for r in result.records if r.ok)


def test_tiny_or_unrelated_broken_files_get_no_intact_copy(tmp_path: Path):
    _noise_jpeg(tmp_path / "original.jpg", seed=1)
    _noise_jpeg(tmp_path / "foreign.jpg", seed=3)
    _damage(tmp_path / "damaged.jpg", tmp_path / "foreign.jpg")
    (tmp_path / "foreign.jpg").unlink()
    (tmp_path / "tiny.jpg").write_bytes(b"\xff\xd9")
    result = scan_folder(tmp_path, thumbnails=False, analysis=False)
    find_duplicates(result)
    for record in result.records:
        assert record.intact_copies == []
        assert record.duplicate_note is None


def test_intact_copy_notes_reset_on_repeat(tmp_path: Path):
    _noise_jpeg(tmp_path / "original.jpg", seed=1)
    _damage(tmp_path / "damaged.jpg", tmp_path / "original.jpg")
    result = scan_folder(tmp_path, thumbnails=False, analysis=False)
    find_duplicates(result)
    (tmp_path / "original.jpg").unlink()
    result.records = [r for r in result.records if r.name == "damaged.jpg"]
    find_duplicates(result)
    assert result.records[0].intact_copies == []
    assert result.records[0].duplicate_note is None


DATASET_INTACT_COPIES = {
    "IMG_1F22A63E2AA5.jpg": ["IMG_59A9A785FDF0.jpg"],
    "IMG_2B2C264C4AF9.jpg": ["IMG_09A2DE5150A5.jpg"],
    "IMG_4554A3686C4B.jpg": ["IMG_D36403D7DA48.jpg"],
    "IMG_50DC8578E59A.jpg": ["IMG_E818E0E7FDCE.jpg"],
    "IMG_756A326D522C.jpg": ["IMG_D60ADD1E0D1F.jpg"],
    "IMG_8E30A84BBC15.jpg": ["IMG_42708A5DD0DA.jpg"],
    "IMG_ADDB866E1D95.jpg": ["IMG_C48D944106F2.jpg"],
    "IMG_B43FF762BE17.jpg": [],
    "IMG_BB165BF62936.jpg": ["IMG_B5F450800AF0.jpg"],
    "IMG_D72B9C63EFE4.jpg": ["IMG_769BA013251B.jpg"],
    "IMG_E2209358480D.jpg": ["IMG_B5F450800AF0.jpg"],
}


def test_dataset_broken_files_find_their_intact_copies(dataset_records):
    find_duplicates(dataset_records)
    found = {r.name: r.intact_copies for r in dataset_records if not r.ok}
    assert found == DATASET_INTACT_COPIES
    twin = next(r for r in dataset_records if r.name == "IMG_BB165BF62936.jpg")
    assert twin.duplicate_note == (
        "повреждён; содержимое идентично: IMG_E2209358480D.jpg; целая копия: IMG_B5F450800AF0.jpg"
    )
