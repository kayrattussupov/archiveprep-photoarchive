"""Вкладки Дубликаты, Отбор, Переименование, Итог: сквозной прогон через AppTest."""

from __future__ import annotations

from pathlib import Path

import pytest

from archiveprep import config as C

from conftest import EVERYDAY_DIR


@pytest.fixture
def scanned_app(photo_dir: Path):
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(EVERYDAY_DIR / "app.py"), default_timeout=60)
    app.run()
    app.text_input(key="folder_input").set_value(str(photo_dir))
    app.button(key="scan_button").click().run()
    assert not app.exception
    return app


def test_duplicates_tab_shows_group_and_applies_choice(scanned_app):
    app = scanned_app
    assert any("Группа 1" in e.label for e in app.expander)
    app.button(key="dup_apply_0").click().run()
    assert not app.exception
    radio = app.radio(key="dup_radio_0")
    assert radio.value in radio.options


def test_selection_bulk_and_undo(scanned_app):
    app = scanned_app
    app.button(key="bulk_ok").click().run()
    assert not app.exception
    undo = app.button(key="undo")
    assert not undo.disabled and "Отменить:" in undo.label
    undo.click().run()
    assert app.button(key="undo").disabled


def test_bulk_select_does_not_revert_duplicate_choice(scanned_app):
    """Порядок шагов из README: сначала выбор в дублях, потом массовый отбор.

    Массовая кнопка не должна возвращать в отбор исключённый экземпляр дубля.
    """
    from archiveprep.core.decisions import DECISION_EXCLUDED, DECISION_SELECTED

    app = scanned_app
    app.button(key="dup_apply_0").click().run()
    readable = app.session_state["scan_result"].readable
    excluded_before = {r.name for r in readable if r.decision == DECISION_EXCLUDED}
    assert excluded_before, "выбор в группе дублей никого не исключил"

    app.button(key="bulk_ok").click().run()
    assert not app.exception

    readable = app.session_state["scan_result"].readable
    still_excluded = {r.name for r in readable if r.decision == DECISION_EXCLUDED}
    assert excluded_before <= still_excluded
    group = app.session_state["scan_result"].duplicate_groups[0]
    chosen = [m for m in group.members if m.decision == DECISION_SELECTED]
    assert chosen == [group.recommended]


def test_repeated_bulk_says_nothing_changed(scanned_app):
    """Повторное нажатие массовой кнопки сообщает, что ничего не изменилось."""
    app = scanned_app
    app.button(key="bulk_ok").click().run()

    app.button(key="bulk_ok").click().run()

    assert not app.exception
    assert any(C.UI_SEL_BULK_NOTHING in t.value for t in app.toast), [t.value for t in app.toast]


def test_rename_preview_blocks_bad_template(scanned_app):
    app = scanned_app
    app.button(key="bulk_ok").click().run()
    app.text_input(key="rename_template").set_value("F708").run()
    assert not app.exception
    assert any("{###}" in e.value for e in app.error)
    assert app.button(key="rename_confirm").disabled


def test_full_export_and_summary(scanned_app, tmp_path: Path):
    app = scanned_app
    app.button(key="bulk_ok").click().run()
    app.text_input(key="rename_out_root").set_value(str(tmp_path / "out")).run()
    confirm = app.button(key="rename_confirm")
    assert not confirm.disabled and confirm.label.startswith("Подтвердить: создать")
    confirm.click().run()
    assert not app.exception
    assert not app.error

    out_dirs = list((tmp_path / "out").iterdir())
    assert len(out_dirs) == 1
    copies = [p for p in out_dirs[0].iterdir() if p.name.startswith("F708_OP1_D25_")]
    assert copies
    assert (out_dirs[0] / "registry.csv").exists()
    assert any(C.UI_SUM_ALL_VERIFIED.format(count=len(copies)) in s.value for s in app.success)


def test_decisions_log_is_written_and_downloadable(scanned_app, tmp_path: Path):
    """Журнал решений попадает в выходную папку, во вкладке «Итог» его можно скачать."""
    app = scanned_app
    app.button(key="bulk_ok").click().run()  # массовая операция — строки в журнале
    app.text_input(key="rename_out_root").set_value(str(tmp_path / "out")).run()
    app.button(key="rename_confirm").click().run()
    assert not app.exception and not app.error

    out_dir = next((tmp_path / "out").iterdir())
    log_path = out_dir / C.DECISIONS_LOG_NAME
    assert log_path.exists()
    text = log_path.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0] == ";".join(C.DECISIONS_LOG_COLUMNS)
    assert C.SOURCE_LABELS["bulk"] in text  # источник операции записан

    button = next(b for b in app.download_button if b.proto.id.endswith("dl_log") or "Журнал" in b.label)
    assert button.label == C.UI_SUM_DOWNLOAD_LOG


def test_threshold_change_reassesses_without_rescan(scanned_app):
    """Ползунок в боковой панели пересчитывает категории сразу, решения не сбрасываются."""
    from archiveprep.config import CATEGORY_DEFECT

    app = scanned_app
    app.button(key="bulk_ok").click().run()
    decisions = {r.name: r.decision for r in app.session_state["scan_result"].readable}
    normal = next(r for r in app.session_state["scan_result"].readable if r.name == "normal.jpg")
    assert normal.category != CATEGORY_DEFECT

    app.slider(key="thr_flat_std").set_value(60.0).run()  # разброс яркости 34 < 60 → «однотонный»
    assert not app.exception
    readable = app.session_state["scan_result"].readable
    normal = next(r for r in readable if r.name == "normal.jpg")
    assert normal.category == CATEGORY_DEFECT
    assert {r.name: r.decision for r in readable} == decisions


def test_reset_thresholds_restores_sliders_and_categories(scanned_app):
    from archiveprep.config import DEFAULT_THRESHOLDS

    app = scanned_app
    before = {r.name: r.category for r in app.session_state["scan_result"].readable}
    app.slider(key="thr_flat_std").set_value(60.0).run()
    assert {r.name: r.category for r in app.session_state["scan_result"].readable} != before

    app.button(key="reset_thresholds").click().run()
    assert not app.exception
    assert app.slider(key="thr_flat_std").value == DEFAULT_THRESHOLDS.flat_std
    assert {r.name: r.category for r in app.session_state["scan_result"].readable} == before


def test_second_export_registry_has_no_stale_rows(scanned_app, tmp_path: Path):
    """Экспорт → исключить снимок → экспорт: во втором реестре у него нет нового имени."""
    import csv
    import time

    app = scanned_app
    app.button(key="bulk_ok").click().run()
    app.text_input(key="rename_out_root").set_value(str(tmp_path / "out")).run()
    app.button(key="rename_confirm").click().run()

    store = app.session_state["store"]
    victim = next(r for r in app.session_state["scan_result"].readable if r.decision == "selected")
    store.exclude(victim)
    time.sleep(1.1)  # другая метка времени у выходной папки
    app.run()
    app.button(key="rename_confirm").click().run()
    assert not app.exception and not app.error

    second = sorted((tmp_path / "out").iterdir())[-1]
    rows = list(csv.DictReader((second / "registry.csv").open(encoding="utf-8-sig"), delimiter=";"))
    row = next(r for r in rows if r["Исходное имя"] == victim.name)
    assert (row["Новое имя"], row["Копия сверена"]) == ("", "")
