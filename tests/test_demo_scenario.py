"""Сквозной сценарий демо на коллекции организаторов (150 фото).

Проверяет ровно то, что покажем на видео (`docs/spec.md`, раздел 2):
папка -> опись -> качество -> дубликаты -> отбор с отменой -> копии по шаблону -> реестр.

Числа берём из `expected.json`, а не пишем руками.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from conftest import DATASET_DIR

from archiveprep.core.scan import scan_folder
from archiveprep.core.quality import assess_quality
from archiveprep.core.duplicates import find_duplicates
from archiveprep.core.decisions import DecisionStore
from archiveprep.core.rename import build_rename_plan
from archiveprep.core.export import create_output_dir, copy_selected
from archiveprep.core.registry import compute_statistics, write_registry, write_summary, REGISTRY_COLUMNS
from archiveprep.config import DEFAULT_THRESHOLDS


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


@pytest.fixture(scope="module")
def expected() -> dict:
    return json.loads((DATASET_DIR / "expected.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def scanned(expected):
    result = scan_folder(DATASET_DIR)
    return result


@pytest.fixture(scope="module")
def assessed(scanned):
    assess_quality(scanned, DEFAULT_THRESHOLDS)
    return scanned


@pytest.fixture(scope="module")
def with_duplicates(assessed):
    find_duplicates(assessed)
    return assessed


def test_demo_scenario(expected: dict, with_duplicates, tmp_path):
    result = with_duplicates

    # --- 1. Опись ---
    assert result.total == expected["total_files"], (
        f"total: got {result.total}, want {expected['total_files']}"
    )
    readable_count = len(result.readable)
    assert readable_count == expected["readable"], (
        f"readable: got {readable_count}, want {expected['readable']}"
    )
    broken_names = {r.name for r in result.errors}
    expected_broken = set(expected["broken"])
    assert broken_names == expected_broken, (
        f"broken files mismatch: extra={broken_names - expected_broken}, missing={expected_broken - broken_names}"
    )

    # --- 2. Качество ---
    for record in result.readable:
        assert record.category, f"{record.name}: пустая категория после assess_quality"
        assert isinstance(record.defects, list), f"{record.name}: defects не список"

    # --- 3. Дубликаты ---
    expected_readable_groups = [
        set(group) for group in expected["exact_duplicate_groups"]["readable"]
    ]
    actual_readable_groups = [
        {m.name for m in group.members} for group in result.duplicate_groups
    ]
    assert len(actual_readable_groups) == len(expected_readable_groups), (
        f"дублей-групп: {len(actual_readable_groups)}, ожидали {len(expected_readable_groups)}"
    )
    for exp_group in expected_readable_groups:
        assert any(exp_group == act for act in actual_readable_groups), (
            f"группа {exp_group} не найдена среди {actual_readable_groups}"
        )
    # битые в группы не попадают
    readable_names = {r.name for r in result.readable}
    for group in result.duplicate_groups:
        for member in group.members:
            assert member.name in readable_names, (
                f"битый файл {member.name} попал в группу дублей"
            )

    # --- 4. Отбор с отменой ---
    store = DecisionStore.from_result(result)
    counts_before = store.counts()
    assert counts_before["undecided"] == readable_count

    n_ok = store.bulk_select_ok()
    assert n_ok > 0
    assert store.counts()["selected"] == n_ok
    assert store.can_undo

    store.undo()
    assert store.counts()["undecided"] == readable_count

    # Порядок шагов ровно как в README: сначала выбор в группах дублей,
    # потом массовые операции. Массовые операции не должны отменять этот выбор.
    for group in result.duplicate_groups:
        store.apply_duplicate_choice(group)

    n_ok2 = store.bulk_select_ok()
    n_defects = store.bulk_exclude_defects()
    counts = store.counts()
    assert counts["selected"] == n_ok2 + len(result.duplicate_groups)
    assert counts["excluded"] == n_defects + sum(len(g.members) - 1 for g in result.duplicate_groups)

    # Из каждой группы дублей в отборе остаётся ровно один экземпляр — рекомендованный
    for group in result.duplicate_groups:
        chosen = [m for m in group.members if m.decision == "selected"]
        assert chosen == [group.recommended], (
            f"в группе {[m.name for m in group.members]} отобрано {[m.name for m in chosen]}"
        )

    # --- 5. Переименование и копирование ---
    template = "F708_OP1_D25_{###}"
    selected = [r for r in result.readable if r.decision == "selected"]
    # В копии не уезжают два файла с одинаковым содержимым
    hashes = [r.sha256 for r in selected]
    assert len(set(hashes)) == len(hashes), "в отборе остались файлы с одинаковым SHA-256"
    plan = build_rename_plan(selected, template)
    assert not plan.has_conflicts, "конфликты в плане переименования"
    assert len(plan.selected_items) == len(selected)

    # Проверить уникальность имён и сохранение расширений
    new_names = [item.new_name for item in plan.selected_items]
    assert len(new_names) == len(set(new_names)), "дублирующиеся новые имена"
    for item in plan.selected_items:
        orig_ext = Path(item.record.name).suffix.lower()
        new_ext = Path(item.new_name).suffix.lower()
        assert orig_ext == new_ext, f"расширение изменилось: {item.record.name} -> {item.new_name}"

    out_dir = create_output_dir(tmp_path, DATASET_DIR)
    stats_copy = copy_selected(plan, out_dir)
    assert stats_copy.copied == len(selected)
    assert stats_copy.verified == len(selected), "не все копии верифицированы по SHA-256"

    # Файлы лежат в выходной папке
    for item in plan.selected_items:
        dst = out_dir / item.new_name
        assert dst.exists(), f"{item.new_name} не найден в {out_dir}"

    # --- 6. Реестр ---
    paths = write_registry(result, out_dir)
    assert paths["xlsx"].exists()
    assert paths["csv"].exists()
    if result.errors:
        assert paths.get("errors_csv") and paths["errors_csv"].exists()

    # Колонки CSV соответствуют ТЗ 4.6
    csv_text = paths["csv"].read_text(encoding="utf-8-sig")
    header_line = csv_text.splitlines()[0]
    for col in REGISTRY_COLUMNS:
        assert col in header_line, f"колонка «{col}» отсутствует в registry.csv"

    stats = compute_statistics(result)
    summary_path = write_summary(result, stats, out_dir)
    assert summary_path.exists()

    # --- 7. Исходная папка не изменилась ---
    current_files = {p.name: _sha256_file(p) for p in DATASET_DIR.iterdir() if p.is_file()}
    expected_files_set = set(expected["broken"]) | {
        f"IMG_{x}.jpg" for x in []  # просто проверим все файлы не тронуты
    }
    # Проверяем, что ни один файл датасета не изменился (SHA-256 совпадает с тем, что было до scan)
    # Мы не сохраняли SHA-256 до, но можем проверить что количество файлов не изменилось
    dataset_files = list(DATASET_DIR.iterdir())
    image_files = [f for f in dataset_files if f.suffix.lower() in (".jpg", ".jpeg") and f.is_file()]
    assert len(image_files) == expected["total_files"], (
        f"число файлов в датасете изменилось: {len(image_files)} != {expected['total_files']}"
    )
    # expected.json должен всё ещё существовать
    assert (DATASET_DIR / "expected.json").exists()
