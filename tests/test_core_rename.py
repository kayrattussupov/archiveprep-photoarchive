"""Переименование по шаблону: только логика имён, без файловой системы."""

from __future__ import annotations

from pathlib import Path

import pytest

from archiveprep import config
from archiveprep.core.rename import (
    FORBIDDEN_CHARS,
    TemplateError,
    build_preview,
    find_conflicts,
    parse_template,
)
from archiveprep.core.scan import PhotoRecord


def rec(name: str, decision: str = "selected", ok: bool = True) -> PhotoRecord:
    path = Path(name)
    return PhotoRecord(path=path, name=name, extension=path.suffix, ok=ok, decision=decision)


def names(plan) -> list[str]:
    return [item.new_name for item in plan.items]


def test_example_from_tz():
    plan = build_preview([rec("IMG_1.jpg")], "F708_OP1_D25_{###}", 1)
    assert names(plan) == ["F708_OP1_D25_001.jpg"]
    assert plan.pairs() == [("IMG_1.jpg", "F708_OP1_D25_001.jpg")]


def test_extension_is_kept_and_lowercased():
    records = [rec("a.jpeg"), rec("b.JPG"), rec("c.TIFF"), rec("d.png")]
    assert names(build_preview(records, "X_{###}")) == [
        "X_001.jpeg",
        "X_002.jpg",
        "X_003.tiff",
        "X_004.png",
    ]


def test_n_placeholder_has_no_padding():
    records = [rec(f"{i}.jpg") for i in range(10)]
    result = names(build_preview(records, "P_{n}"))
    assert result[0] == "P_1.jpg" and result[1] == "P_2.jpg" and result[9] == "P_10.jpg"


def test_width_from_hashes():
    assert names(build_preview([rec("a.jpg")], "{#####}")) == ["00001.jpg"]


def test_start_number():
    assert names(build_preview([rec("a.jpg"), rec("b.jpg")], "N{###}", 100)) == [
        "N100.jpg",
        "N101.jpg",
    ]


def test_only_selected_records_take_part_and_numbering_is_continuous():
    records = [
        rec("a.jpg"),
        rec("b.jpg", "excluded"),
        rec("c.jpg", "undecided"),
        rec("d.jpg"),
        rec("broken.jpg", ok=False),
    ]
    plan = build_preview(records, "F_{###}")
    assert plan.pairs() == [("a.jpg", "F_001.jpg"), ("d.jpg", "F_002.jpg")]


def test_preview_does_not_touch_records():
    record = rec("a.jpg")
    build_preview([record], "F_{###}")
    assert record.new_name is None


@pytest.mark.parametrize("template", ["F708", "", "   ", "F_{#}_{n}", "{##}{###}"])
def test_bad_placeholder_count(template: str):
    with pytest.raises(TemplateError):
        parse_template(template)


def test_messages_are_human():
    with pytest.raises(TemplateError, match="место для порядкового номера"):
        parse_template("F708")
    with pytest.raises(TemplateError, match="больше одного места"):
        parse_template("{###}_{n}")


@pytest.mark.parametrize("char", sorted(FORBIDDEN_CHARS))
def test_forbidden_char_is_named(char: str):
    with pytest.raises(TemplateError) as info:
        parse_template(f"A{char}B_{{###}}")
    assert f"«{char}»" in str(info.value)


def test_control_char_rejected():
    with pytest.raises(TemplateError, match="управляющий"):
        parse_template("A\tB_{###}")


@pytest.mark.parametrize("template", ["COM{n}", "com{n}", "LPT{#}"])
def test_reserved_names_rejected(template: str):
    with pytest.raises(TemplateError, match="зарезервировано"):
        build_preview([rec("a.jpg")], template, 1)


@pytest.mark.parametrize("template", ["CON_{###}", "NUL{###}"])
def test_names_starting_with_reserved_words_are_fine(template: str):
    assert build_preview([rec("a.jpg")], template).items


@pytest.mark.parametrize("template", ["F_{###}.", "F_{###} "])
def test_trailing_dot_or_space_rejected(template: str):
    with pytest.raises(TemplateError, match="точкой или пробелом"):
        parse_template(template)


def test_too_long_name_rejected():
    with pytest.raises(TemplateError, match="длиннее"):
        build_preview([rec("a.jpg")], "A" * config.MAX_NAME_LENGTH + "{###}")


def test_negative_start_rejected():
    with pytest.raises(TemplateError):
        build_preview([rec("a.jpg")], "F_{###}", -1)


def test_width_expands_on_overflow():
    records = [rec(f"{i}.jpg") for i in range(1500)]
    plan = build_preview(records, "F_{###}")
    assert plan.width_expanded
    assert plan.effective_width == 4
    assert plan.items[0].new_name == "F_0001.jpg"
    assert plan.items[-1].new_name == "F_1500.jpg"


def test_width_not_expanded_when_fits():
    plan = build_preview([rec(f"{i}.jpg") for i in range(150)], "F_{###}")
    assert not plan.width_expanded and plan.effective_width == 3


def test_conflict_with_existing_names_ignores_case():
    plan = build_preview([rec("a.jpg"), rec("b.jpg")], "F_{###}", existing_names=frozenset({"f_002.JPG"}))
    assert plan.has_conflicts
    assert [item.conflict for item in plan.items] == [False, True]
    assert "уже занято" in plan.items[1].conflict_reason
    assert len(plan.conflicts) == 1 and len(plan.selected_items) == 1


def test_internal_conflict_marks_both_rows():
    reasons = find_conflicts(["A.jpg", "b.jpg", "a.JPG"])
    assert reasons[0] and reasons[2] and not reasons[1]


def test_empty_records_give_empty_plan():
    plan = build_preview([], "F_{###}")
    assert plan.items == [] and not plan.has_conflicts


def test_preview_is_fast_for_5000_records():
    import time

    records = [rec(f"{i}.jpg") for i in range(5000)]
    started = time.perf_counter()
    plan = build_preview(records, "F_{###}")
    assert len(plan.items) == 5000
    assert len(set(names(plan))) == 5000
    assert time.perf_counter() - started < 2
