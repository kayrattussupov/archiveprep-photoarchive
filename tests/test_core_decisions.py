"""Решения об отборе: состояния, отмена целой операции, массовые действия, журнал."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from archiveprep.config import (
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    DECISIONS_LOG_COLUMNS,
    DECISIONS_LOG_NAME,
    UNDO_DEPTH,
)
from archiveprep.core.decisions import (
    DECISION_EXCLUDED,
    DECISION_SELECTED,
    DECISION_UNDECIDED,
    SOURCE_BULK,
    SOURCE_DUPLICATE,
    SOURCE_MANUAL,
    SOURCE_UNDO,
    DecisionStore,
    write_decisions_log,
)
from archiveprep.core.scan import PhotoRecord


def make_record(name: str, category: str = CATEGORY_OK) -> PhotoRecord:
    return PhotoRecord(path=Path(name), name=name, extension=".jpg", ok=True, category=category)


@pytest.fixture
def records() -> list[PhotoRecord]:
    return [
        make_record("ok_1.jpg", CATEGORY_OK),
        make_record("ok_2.jpg", CATEGORY_OK),
        make_record("review.jpg", CATEGORY_REVIEW),
        make_record("defect_1.jpg", CATEGORY_DEFECT),
        make_record("defect_2.jpg", CATEGORY_DEFECT),
    ]


def decisions(records: list[PhotoRecord]) -> list[str]:
    return [r.decision for r in records]


def test_new_store_everything_undecided(records):
    store = DecisionStore(records)
    assert store.counts() == {DECISION_SELECTED: 0, DECISION_EXCLUDED: 0, DECISION_UNDECIDED: 5}
    assert not store.can_undo
    assert store.undo() == ""  # отменять нечего — не падаем


def test_empty_store_bulk_operations_do_nothing():
    store = DecisionStore([])
    assert store.bulk_select_ok() == 0
    assert store.bulk_exclude_defects() == 0
    assert not store.can_undo
    assert store.log == []


def test_single_decisions_and_counts(records):
    store = DecisionStore(records)
    store.select(records[0])
    store.exclude(records[1])
    store.select(records[2])
    store.undecide(records[2])
    assert decisions(records)[:3] == [DECISION_SELECTED, DECISION_EXCLUDED, DECISION_UNDECIDED]
    assert store.counts() == {DECISION_SELECTED: 1, DECISION_EXCLUDED: 1, DECISION_UNDECIDED: 3}


def test_decision_addresses_record_not_position(records):
    """После пересортировки списка решение остаётся у той же записи."""
    store = DecisionStore(records)
    target = records[3]
    records.reverse()
    store.select(target)
    assert target.decision == DECISION_SELECTED
    assert sum(r.decision == DECISION_SELECTED for r in records) == 1


def test_set_decision_rejects_unknown_value(records):
    store = DecisionStore(records)
    with pytest.raises(ValueError):
        store.set_decision(records[0], "удалить")
    assert records[0].decision == DECISION_UNDECIDED
    assert not store.can_undo


def test_bulk_select_ok_touches_only_ok(records):
    store = DecisionStore(records)
    assert store.bulk_select_ok() == 2
    assert decisions(records) == [
        DECISION_SELECTED,
        DECISION_SELECTED,
        DECISION_UNDECIDED,
        DECISION_UNDECIDED,
        DECISION_UNDECIDED,
    ]


def test_bulk_exclude_defects_touches_only_defects(records):
    store = DecisionStore(records)
    assert store.bulk_exclude_defects() == 2
    assert decisions(records)[3:] == [DECISION_EXCLUDED, DECISION_EXCLUDED]
    assert decisions(records)[:3] == [DECISION_UNDECIDED] * 3


def test_bulk_select_ok_keeps_excluded_duplicate_copy(records):
    """Массовый отбор не возвращает экземпляр дубля, исключённый выбором в группе.

    Сценарий из README: сначала «Применить выбор» на вкладке «Дубликаты»,
    потом «Отобрать все без замечаний». Обе копии дубля — «без замечаний»,
    и раньше исключённая возвращалась в отбор и попадала в реестр.
    """
    group = SimpleNamespace(sha256="ab" * 32, members=records[:2], recommended=records[1])
    store = DecisionStore(records)
    store.apply_duplicate_choice(group)

    affected = store.bulk_select_ok()

    assert affected == 0  # по обеим копиям решение уже принято
    assert records[0].decision == DECISION_EXCLUDED  # исключённая копия осталась исключённой
    assert records[1].decision == DECISION_SELECTED
    assert store.counts()[DECISION_EXCLUDED] == 1


def test_bulk_exclude_defects_keeps_manual_selection(records):
    """Размытый, но ценный снимок, отобранный вручную, массовая операция не исключает."""
    store = DecisionStore(records)
    store.select(records[3])

    assert store.bulk_exclude_defects() == 1  # только второй дефект, он ещё без решения

    assert records[3].decision == DECISION_SELECTED
    assert records[4].decision == DECISION_EXCLUDED


def test_bulk_select_without_undecided_is_not_undoable(records):
    """Повторное нажатие массовой кнопки ничего не меняет и не засоряет стек отмены."""
    store = DecisionStore(records)
    assert store.bulk_select_ok() == 2
    log_len = len(store.log)

    assert store.bulk_select_ok() == 0

    assert len(store.log) == log_len
    assert store.undo_label.startswith("Отобрать все без замечаний")  # стек не вырос


def test_bulk_select_undecided_keeps_existing_decisions(records):
    """Автоотбор по категориям не трогает уже принятые решения.

    Иначе исключённый экземпляр дубля снова попал бы в копии.
    """
    store = DecisionStore(records)
    store.exclude(records[0])  # экземпляр дубля исключён вручную

    affected = store.bulk_select_undecided([CATEGORY_OK, CATEGORY_REVIEW])

    assert affected == 2  # ok_2 и review, но не исключённый ok_1
    assert records[0].decision == DECISION_EXCLUDED
    assert records[1].decision == records[2].decision == DECISION_SELECTED
    assert decisions(records)[3:] == [DECISION_UNDECIDED] * 2  # дефекты не отбираем


def test_bulk_select_undecided_without_matches_is_not_undoable(records):
    store = DecisionStore(records)
    assert store.bulk_select_undecided([]) == 0
    assert not store.can_undo and store.log == []


def test_undo_reverts_whole_bulk_operation(records):
    """Отмена массовой операции возвращает все её записи разом и не трогает чужие решения."""
    store = DecisionStore(records)
    store.exclude(records[0])  # вручную исключили снимок без замечаний
    assert store.bulk_exclude_defects() == 2  # операция из двух записей

    label = store.undo()
    assert "с недостатками" in label
    assert decisions(records)[3:] == [DECISION_UNDECIDED] * 2  # вернулись обе записи операции
    assert records[0].decision == DECISION_EXCLUDED  # ручное решение осталось нетронутым

    store.undo()
    assert decisions(records) == [DECISION_UNDECIDED] * 5
    assert not store.can_undo


def test_undo_stack_is_limited(records):
    store = DecisionStore(records)
    for step in range(UNDO_DEPTH + 10):
        if step % 2 == 0:
            store.select(records[0])
        else:
            store.exclude(records[0])
    undone = 0
    while store.can_undo:
        store.undo()
        undone += 1
    assert undone == UNDO_DEPTH


def test_duplicate_choice_is_one_operation(records):
    group = SimpleNamespace(sha256="ab" * 32, members=records[:2], recommended=records[1])
    store = DecisionStore(records)
    assert store.apply_duplicate_choice(group) == 2
    assert records[0].decision == DECISION_EXCLUDED
    assert records[1].decision == DECISION_SELECTED
    store.undo()
    assert decisions(records) == [DECISION_UNDECIDED] * 5


def test_write_decisions_log_has_columns_and_rows(records, tmp_path: Path):
    store = DecisionStore(records)
    store.select(records[0])
    store.bulk_exclude_defects()
    store.undo()

    path = write_decisions_log(store.log, tmp_path)

    assert path.name == DECISIONS_LOG_NAME
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM: Excel не ломает кириллицу
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=";"))
    assert rows[0] == list(DECISIONS_LOG_COLUMNS)
    assert len(rows) == 1 + len(store.log)
    assert rows[1][1:] == ["вручную", "Отобрать ok_1.jpg", "ok_1.jpg", "не решено", "отобран"]
    datetime.strptime(rows[1][0], "%Y-%m-%d %H:%M:%S")  # время в читаемом формате
    assert rows[-1][1] == "отмена"  # отмена тоже попадает в журнал


def test_write_decisions_log_without_decisions_keeps_header(tmp_path: Path):
    path = write_decisions_log([], tmp_path / "out")
    with path.open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f, delimiter=";")) == [list(DECISIONS_LOG_COLUMNS)]


def test_log_records_when_who_what(records):
    store = DecisionStore(records)
    store.select(records[2])
    store.bulk_exclude_defects()
    store.apply_duplicate_choice(
        SimpleNamespace(sha256="cd" * 32, members=records[:2], recommended=records[0])
    )
    store.undo()

    sources = [entry.source for entry in store.log]
    assert sources == (
        [SOURCE_MANUAL] + [SOURCE_BULK] * 2 + [SOURCE_DUPLICATE] * 2 + [SOURCE_UNDO] * 2
    )
    first = store.log[0]
    assert (first.name, first.before, first.after) == (
        "review.jpg",
        DECISION_UNDECIDED,
        DECISION_SELECTED,
    )
    assert first.timestamp is not None
    row = first.as_row()
    assert row[1] == "вручную" and row[3] == "review.jpg"
    assert row[4:] == ["не решено", "отобран"]

    last = store.log[-1]  # отмена пишется в журнал со своим «было → стало»
    assert last.after == DECISION_UNDECIDED
