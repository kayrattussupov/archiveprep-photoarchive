"""Тесты поиска визуально похожих фото (перцептивный хеш)."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from archiveprep.config import CATEGORY_DEFECT, CATEGORY_OK
from archiveprep.core.duplicates import find_duplicates
from archiveprep.core.scan import PhotoRecord, ScanResult, make_norm_gray, scan_folder
from archiveprep.core.similar import find_similar, hamming, perceptual_hash

DATASET_DIR = Path(__file__).parent / "data" / "archive_space_150"


def _scene(seed: int, size=(320, 240)) -> Image.Image:
    """Гладкая «сцена» из крупных пятен: у разных seed разное содержимое."""
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 256, size=(6, 8, 3), dtype=np.uint8)
    return Image.fromarray(small).resize(size, Image.Resampling.BICUBIC)


def _variant(image: Image.Image) -> Image.Image:
    """Тот же кадр: другое разрешение, пересжатие JPEG, чуть ярче."""
    small = image.resize((image.width // 2, image.height // 2), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, format="JPEG", quality=60)
    again = Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")
    array = np.clip(np.asarray(again, dtype=np.int16) + 12, 0, 255).astype(np.uint8)
    return Image.fromarray(array)


def _record(name: str, image: Image.Image, **kwargs) -> PhotoRecord:
    record = PhotoRecord(
        path=Path(name), name=name, extension=".jpg", ok=True,
        size_bytes=kwargs.pop("size_bytes", 1000), sha256=kwargs.pop("sha256", name),
        width=image.width, height=image.height, category=kwargs.pop("category", CATEGORY_OK),
        norm_gray=make_norm_gray(image),
    )
    for key, value in kwargs.items():
        setattr(record, key, value)
    return record


def _result(*records: PhotoRecord) -> ScanResult:
    return ScanResult(folder=Path("."), records=list(records))


def test_hash_is_64_bit_and_stable_under_resize_and_recompression():
    scene = _scene(1)
    h1, h2 = perceptual_hash(make_norm_gray(scene)), perceptual_hash(make_norm_gray(_variant(scene)))
    assert 0 <= h1 < 2**64
    assert hamming(h1, h2) <= 8


def test_different_scenes_are_far_apart():
    a, b = _scene(1), _scene(2)
    assert hamming(perceptual_hash(make_norm_gray(a)), perceptual_hash(make_norm_gray(b))) > 12


def test_groups_variants_and_leaves_others():
    scene = _scene(1)
    result = _result(
        _record("a.jpg", scene), _record("b.jpg", _variant(scene)), _record("c.jpg", _scene(2)),
    )
    groups = find_similar(result)
    assert len(groups) == 1
    assert {r.name for r in groups[0].members} == {"a.jpg", "b.jpg"}
    assert result.similar_groups == groups
    by_name = {r.name: r for r in result.records}
    assert by_name["a.jpg"].similar_group == 0 and by_name["b.jpg"].similar_group == 0
    assert by_name["c.jpg"].similar_group is None and by_name["c.jpg"].similar_note is None
    assert by_name["b.jpg"].similar_note and "a.jpg" in by_name["b.jpg"].similar_note


def test_recommends_better_quality_then_resolution():
    scene = _scene(1)
    bad = _record("big_bad.jpg", scene, category=CATEGORY_DEFECT)
    good = _record("small_good.jpg", _variant(scene), category=CATEGORY_OK)
    group = find_similar(_result(bad, good))[0]
    assert group.recommended is good
    assert group.members[0] is good
    assert "без замечаний" in group.reason or "качество" in group.reason


def test_recommended_setter_moves_member_first():
    scene = _scene(1)
    a, b = _record("a.jpg", scene), _record("b.jpg", _variant(scene), category=CATEGORY_DEFECT)
    group = find_similar(_result(a, b))[0]
    group.recommended = b
    assert group.members[0] is b and b.is_similar_recommended and not a.is_similar_recommended


def test_exact_duplicates_do_not_form_similar_group_on_their_own():
    scene = _scene(1)
    a = _record("a.jpg", scene, sha256="same")
    b = _record("b.jpg", scene, sha256="same")
    result = _result(a, b)
    find_duplicates(result)
    assert len(result.duplicate_groups) == 1
    assert find_similar(result) == []


def test_exact_duplicate_group_counts_once_in_similar_group():
    scene = _scene(1)
    a = _record("a.jpg", scene, sha256="same", size_bytes=2000)
    b = _record("b.jpg", scene, sha256="same", size_bytes=2000)
    c = _record("c.jpg", _variant(scene))
    result = _result(a, b, c)
    find_duplicates(result)
    groups = find_similar(result)
    assert len(groups) == 1
    assert len(groups[0].members) == 2  # один представитель точной группы + c


def test_uniform_images_are_not_matched():
    flat1 = Image.new("RGB", (100, 100), (128, 128, 128))
    flat2 = Image.new("RGB", (100, 100), (30, 30, 30))
    assert find_similar(_result(_record("u1.jpg", flat1), _record("u2.jpg", flat2))) == []


def test_broken_and_missing_gray_are_skipped():
    scene = _scene(1)
    broken = _record("x.jpg", scene)
    broken.ok = False
    nogray = _record("y.jpg", scene)
    nogray.norm_gray = None
    assert find_similar(_result(broken, nogray, _record("z.jpg", scene))) == []


def test_threshold_zero_requires_identical_hash_and_rerun_resets_marks():
    scene = _scene(1)
    result = _result(_record("a.jpg", scene), _record("b.jpg", _variant(scene)))
    assert len(find_similar(result, max_distance=64)) == 1
    assert find_similar(result, max_distance=-1) == []
    assert all(r.similar_group is None and r.similar_note is None for r in result.records)
    assert result.similar_groups == []


@pytest.mark.skipif(not DATASET_DIR.exists(), reason="нет датасета")
def test_dataset_similar_groups_are_found_without_touching_exact_duplicates():
    result = scan_folder(DATASET_DIR)
    find_duplicates(result)
    groups = find_similar(result)
    assert groups, "в датасете по ТЗ есть визуально похожие"
    exact = {r.name for g in result.duplicate_groups for r in g.members}
    for group in groups:
        assert len(group.members) >= 2
        # внутри одной группы нет двух копий одной точной группы
        assert len({r.duplicate_group for r in group.members if r.duplicate_group is not None}) == \
            len([r for r in group.members if r.duplicate_group is not None])


def test_registry_row_mentions_similar_and_statistics_count_groups():
    from archiveprep.core.registry import _record_to_row, compute_statistics

    scene = _scene(1)
    a, b = _record("a.jpg", scene), _record("b.jpg", _variant(scene), category=CATEGORY_DEFECT)
    result = _result(a, b)
    find_similar(result)
    row = _record_to_row(2, b)
    assert "похож на a.jpg" in row["Наличие дубликатов"]
    assert compute_statistics(result).similar_groups == 1


def test_apply_similar_choice_selects_one_excludes_rest_and_can_be_undone():
    from archiveprep.core.decisions import DecisionStore

    scene = _scene(1)
    a, b = _record("a.jpg", scene), _record("b.jpg", _variant(scene))
    result = _result(a, b)
    group = find_similar(result)[0]
    store = DecisionStore.from_result(result)
    group.recommended = b
    store.apply_similar_choice(group)
    assert (a.decision, b.decision) == ("excluded", "selected")
    store.undo()
    assert (a.decision, b.decision) == ("undecided", "undecided")


@pytest.mark.skipif(not DATASET_DIR.exists(), reason="нет датасета")
def test_ui_similar_section_on_dataset():
    from streamlit.testing.v1 import AppTest

    from conftest import EVERYDAY_DIR

    app = AppTest.from_file(str(EVERYDAY_DIR / "app.py"), default_timeout=120)
    app.run()
    app.text_input(key="folder_input").set_value(str(DATASET_DIR))
    app.button(key="scan_button").click().run()
    assert not app.exception
    assert any("Похожие 1:" in e.label for e in app.expander)
    app.button(key="sim_apply_0_8").click().run()
    assert not app.exception
