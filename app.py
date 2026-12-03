"""ArchivePrep: интерфейс Streamlit.

Здесь только отображение и состояние экрана. Вся логика в `archiveprep.core`.
Запуск: run.bat / run.sh или `streamlit run app.py` из папки Everyday.
"""

from __future__ import annotations

import base64
from dataclasses import replace
from pathlib import Path

import streamlit as st

from archiveprep import __version__
from archiveprep import config as C
from archiveprep.config import (
    ADVISORY_NOTE,
    CATEGORIES,
    CATEGORY_DEFECT,
    CATEGORY_OK,
    CATEGORY_REVIEW,
    DEFAULT_THRESHOLDS,
    SUPPORTED_EXTENSIONS,
    QualityThresholds,
)
from archiveprep.core.scan import FolderError, ScanResult, format_size, scan_folder
from archiveprep.core.quality import assess_quality
from archiveprep.core.duplicates import find_duplicates
from archiveprep.core.similar import find_similar
from archiveprep.core.decisions import (
    DecisionStore,
    DECISION_SELECTED,
    DECISION_EXCLUDED,
    DECISION_UNDECIDED,
    write_decisions_log,
)
from archiveprep.core.rename import RenamePlan, TemplateError, build_preview
from archiveprep.core.export import ExportError, clear_copy_results, copy_selected, create_output_dir, existing_names
from archiveprep.core.osutil import is_inside, open_folder
from archiveprep.core.registry import compute_statistics, write_registry, write_summary

TABS = ("Загрузка", "Анализ", "Дубликаты", "Отбор", "Переименование", "Итог")

# ── Категории: иконки ─────────────────────────────────────────────────────
_CAT_ICON = {
    CATEGORY_OK: "🟢",
    CATEGORY_REVIEW: "🟡",
    CATEGORY_DEFECT: "🔴",
    "": "⚪",
}


def _thumbnail_data_url(thumbnail_jpeg: bytes | None) -> str | None:
    if not thumbnail_jpeg:
        return None
    return "data:image/jpeg;base64," + base64.b64encode(thumbnail_jpeg).decode("ascii")


# ═══════════════════════════════════════════════════════════════════════════
# Вкладка 1: Загрузка
# ═══════════════════════════════════════════════════════════════════════════

def _run_scan(folder: str, thresholds: QualityThresholds) -> None:
    progress_bar = st.progress(0.0, text="Начинаю обработку…")

    def report(done: int, total: int, name: str) -> None:
        progress_bar.progress(done / total, text=f"Обработано {done} из {total}: {name}")

    def fail(message: str) -> None:
        st.session_state.pop("scan_result", None)
        st.session_state.pop("store", None)
        progress_bar.empty()
        st.error(message)

    try:
        result = scan_folder(folder, progress=report)
    except FolderError as exc:
        fail(str(exc))
        return
    except Exception as exc:  # непредвиденное — понятное сообщение вместо трейсбека
        fail(C.UI_ERR_UNEXPECTED.format(error=exc))
        return

    progress_bar.empty()

    try:
        # Оценка качества
        quality_bar = st.progress(0.0, text="Оцениваю качество…")
        assess_quality(result, thresholds)
        quality_bar.empty()

        # Дубликаты и похожие
        find_duplicates(result)
        find_similar(result)
    except Exception as exc:
        fail(C.UI_ERR_UNEXPECTED.format(error=exc))
        return
    st.session_state["assessed_thresholds"] = thresholds

    st.session_state["scan_result"] = result
    st.session_state["folder"] = folder
    st.session_state["store"] = DecisionStore.from_result(result)
    st.session_state.pop("plan", None)
    st.session_state.pop("export_result", None)


def render_upload_tab(thresholds: QualityThresholds) -> None:
    st.subheader("Папка с фотографиями")
    st.caption(
        "Папка открывается только на чтение: файлы в ней не удаляются, "
        "не перемещаются и не переименовываются. Фото не отправляются в интернет."
    )

    folder = st.text_input(
        "Путь к папке",
        key="folder_input",
        placeholder=r"Например: C:\Фото\2025 или tests\data\archive_space_150",
    )

    if st.button("Найти фотографии", type="primary", key="scan_button"):
        _run_scan(folder, thresholds)

    result: ScanResult | None = st.session_state.get("scan_result")
    if result is None:
        return

    if result.total == 0:
        formats = ", ".join(SUPPORTED_EXTENSIONS)
        st.warning(f"В папке нет изображений. Поддерживаются форматы: {formats}.")
        return

    total_col, ok_col, errors_col = st.columns(3)
    total_col.metric("Всего файлов", result.total)
    ok_col.metric("Обработано успешно", len(result.readable))
    errors_col.metric("С ошибками", len(result.errors))
    st.caption(
        f"Опись заняла {result.seconds:.1f} с. · "
        f"Групп дублей: {len(result.duplicate_groups)}"
    )

    with st.expander(f"Опись: {len(result.readable)} фотодокументов", expanded=True):
        if result.readable:
            _render_readable_table(result)
        else:
            st.info("Ни один файл не читается. Подробности — в разделе «Ошибки» ниже.")

    if result.errors:
        with st.expander(f"Ошибки: {len(result.errors)} файлов", expanded=not result.readable):
            st.caption("Файл с ошибкой не останавливает обработку остальных и не включается в реестр.")
            _render_errors_table(result)


def _render_readable_table(result: ScanResult) -> None:
    rows = [
        {
            "Превью": _thumbnail_data_url(record.thumbnail_jpeg),
            "Исходное имя": record.name,
            "Категория": f"{_CAT_ICON.get(record.category, '⚪')} {record.category}" if record.category else "не оценено",
            "Формат": record.image_format,
            "Разрешение": record.resolution,
            "Размер": format_size(record.size_bytes),
            "Дата съёмки": record.taken_at.strftime("%d.%m.%Y %H:%M") if record.taken_at else "—",
            "Дефекты": "; ".join(record.defects) if record.defects else "—",
        }
        for record in result.readable
    ]
    st.dataframe(
        rows,
        hide_index=True,
        use_container_width=True,
        column_config={"Превью": st.column_config.ImageColumn("Превью", width="small")},
    )


def _render_errors_table(result: ScanResult) -> None:
    rows = [
        {
            "Исходное имя": record.name,
            "Размер": format_size(record.size_bytes),
            "Причина": record.error,
            C.ERRORS_INTACT_COLUMN: ", ".join(record.intact_copies) or "—",
        }
        for record in result.errors
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)


# ═══════════════════════════════════════════════════════════════════════════
# Вкладка 2: Анализ
# ═══════════════════════════════════════════════════════════════════════════

def render_analysis_tab() -> None:
    result: ScanResult | None = st.session_state.get("scan_result")
    if result is None:
        st.warning("Сначала загрузите папку на вкладке «Загрузка».")
        return

    st.info(ADVISORY_NOTE)

    # Счётчики
    n_ok = sum(1 for r in result.readable if r.category == CATEGORY_OK)
    n_review = sum(1 for r in result.readable if r.category == CATEGORY_REVIEW)
    n_defect = sum(1 for r in result.readable if r.category == CATEGORY_DEFECT)

    st.markdown(
        f"🟢 **Без замечаний:** {n_ok} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"🟡 **Требует проверки:** {n_review} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"🔴 **Есть недостатки:** {n_defect}"
    )

    st.divider()

    # Фильтр по категории
    all_cats = {CATEGORY_OK: "🟢 Без замечаний", CATEGORY_REVIEW: "🟡 Требует проверки", CATEGORY_DEFECT: "🔴 Есть недостатки"}
    selected_cats = st.multiselect(
        "Фильтр по категории",
        options=list(all_cats.keys()),
        format_func=lambda c: all_cats[c],
        default=list(all_cats.keys()),
        key="analysis_filter",
    )

    filtered = [r for r in result.readable if r.category in selected_cats]
    st.caption(f"Показано {len(filtered)} из {len(result.readable)} записей")

    rows = [
        {
            "Превью": _thumbnail_data_url(r.thumbnail_jpeg),
            "Исходное имя": r.name,
            "Категория": f"{_CAT_ICON.get(r.category, '⚪')} {r.category}" if r.category else "не оценено",
            "Дефекты (причина с числом и порогом)": "; ".join(r.defects) if r.defects else "—",
            "Дубликат": r.duplicate_note if r.duplicate_group is not None else "—",
            "Дата съёмки": r.taken_at.strftime("%d.%m.%Y %H:%M") if r.taken_at else "—",
        }
        for r in filtered
    ]
    st.dataframe(
        rows,
        hide_index=True,
        use_container_width=True,
        column_config={"Превью": st.column_config.ImageColumn("Превью", width="small")},
    )


# ═══════════════════════════════════════════════════════════════════════════
# Вкладка 3: Дубликаты
# ═══════════════════════════════════════════════════════════════════════════

def render_duplicates_tab() -> None:
    result: ScanResult | None = st.session_state.get("scan_result")
    store: DecisionStore | None = st.session_state.get("store")

    if result is None:
        st.warning(C.UI_NEED_SCAN)
        return

    if not result.duplicate_groups:
        st.success(C.UI_DUP_NONE)
    else:
        st.info(C.UI_DUP_FOUND.format(count=len(result.duplicate_groups)))
        st.caption(C.UI_DUP_NO_DELETE)

    for group in result.duplicate_groups:
        with st.expander(
            C.UI_DUP_GROUP.format(number=group.group_id + 1, count=len(group.members), sha=group.sha256[:12]),
            expanded=True,
        ):
            cols = st.columns(len(group.members))
            for col, member in zip(cols, group.members):
                with col:
                    thumb = _thumbnail_data_url(member.thumbnail_jpeg)
                    if thumb:
                        st.image(thumb, use_container_width=True)
                    badge = C.UI_DUP_RECOMMENDED_BADGE if member is group.recommended else ""
                    st.markdown(f"**{member.name}** {badge}")
                    st.caption(
                        f"{member.resolution} · {format_size(member.size_bytes)} · {member.image_format or ''}"
                    )
                    state = C.UI_DECISION_LABELS.get(member.decision, member.decision)
                    st.caption(C.UI_DUP_STATE.format(state=state))

            st.caption(C.UI_DUP_REASON.format(reason=group.reason))
            names = [m.name for m in group.members]
            choice = st.radio(
                C.UI_DUP_RADIO,
                options=names,
                index=group.members.index(group.recommended),
                key=f"dup_radio_{group.group_id}",
                horizontal=True,
            )
            if st.button(C.UI_DUP_APPLY, key=f"dup_apply_{group.group_id}") and store:
                group.recommended = next(m for m in group.members if m.name == choice)
                store.apply_duplicate_choice(group)
                st.toast(C.UI_DUP_APPLIED.format(name=choice))
                st.rerun()

    _render_similar_section(result, store)


def _render_similar_section(result: ScanResult, store: DecisionStore | None) -> None:
    """Блок «Визуально похожие»: порог меняется на лету, решение принимает пользователь."""
    st.divider()
    st.subheader(C.UI_SIM_TITLE)
    st.caption(C.UI_SIM_HELP)
    distance = st.slider(
        C.UI_SIM_SLIDER, 0, C.SIMILAR_MAX_DISTANCE_LIMIT,
        C.SIMILAR_MAX_DISTANCE, key="similar_distance",
    )
    groups = find_similar(result, distance)
    if not groups:
        st.info(C.UI_SIM_NONE)
        return
    st.info(C.UI_SIM_FOUND.format(count=len(groups)))

    for group in groups:
        with st.expander(
            C.UI_SIM_GROUP.format(number=group.group_id + 1, count=len(group.members), distance=group.max_distance),
            expanded=False,
        ):
            cols = st.columns(len(group.members))
            for col, member in zip(cols, group.members):
                with col:
                    thumb = _thumbnail_data_url(member.thumbnail_jpeg)
                    if thumb:
                        st.image(thumb, use_container_width=True)
                    badge = C.UI_DUP_RECOMMENDED_BADGE if member is group.recommended else ""
                    st.markdown(f"**{member.name}** {badge}")
                    st.caption(
                        f"{member.resolution} · {format_size(member.size_bytes)} · {member.category}"
                    )
                    state = C.UI_DECISION_LABELS.get(member.decision, member.decision)
                    st.caption(C.UI_DUP_STATE.format(state=state))
            st.caption(C.UI_DUP_REASON.format(reason=group.reason))
            names = [m.name for m in group.members]
            choice = st.radio(
                C.UI_SIM_RADIO, options=names, index=0,
                key=f"sim_radio_{group.group_id}_{distance}", horizontal=True,
            )
            if st.button(C.UI_SIM_APPLY, key=f"sim_apply_{group.group_id}_{distance}") and store:
                group.recommended = next(m for m in group.members if m.name == choice)
                store.apply_similar_choice(group)
                st.toast(C.UI_SIM_APPLIED.format(name=choice))
                st.rerun()


# ═══════════════════════════════════════════════════════════════════════════
# Вкладка 4: Отбор
# ═══════════════════════════════════════════════════════════════════════════

def _bulk_toast(count: int) -> str:
    """Массовая операция ничего не затронула — говорим об этом, а не «затронуто 0»."""
    return C.UI_SEL_BULK_DONE.format(count=count) if count else C.UI_SEL_BULK_NOTHING


def render_selection_tab() -> None:
    result: ScanResult | None = st.session_state.get("scan_result")
    store: DecisionStore | None = st.session_state.get("store")

    if result is None or store is None:
        st.warning(C.UI_NEED_SCAN)
        return

    counts = store.counts()
    st.markdown(
        C.UI_SEL_COUNTERS.format(
            selected=counts[DECISION_SELECTED],
            excluded=counts[DECISION_EXCLUDED],
            undecided=counts[DECISION_UNDECIDED],
        )
    )

    btn_col1, btn_col2, btn_col3 = st.columns(3)
    with btn_col1:
        if st.button(
            C.UI_SEL_BULK_OK, use_container_width=True, key="bulk_ok", help=C.UI_SEL_BULK_HELP
        ):
            st.toast(_bulk_toast(store.bulk_select_ok()))
            st.rerun()
    with btn_col2:
        if st.button(
            C.UI_SEL_BULK_DEFECT,
            use_container_width=True,
            key="bulk_defect",
            help=C.UI_SEL_BULK_HELP,
        ):
            st.toast(_bulk_toast(store.bulk_exclude_defects()))
            st.rerun()
    with btn_col3:
        label = store.undo_label
        text = C.UI_SEL_UNDO_WITH_LABEL.format(label=label) if label else C.UI_SEL_UNDO
        if st.button(text, disabled=not store.can_undo, use_container_width=True, key="undo"):
            st.toast(C.UI_SEL_UNDONE.format(label=store.undo()))
            st.rerun()

    st.divider()
    st.subheader(C.UI_SEL_HEADER)

    filter_options = [C.UI_SEL_FILTER_ALL, *C.UI_DECISION_LABELS.values(), *CATEGORIES]
    shown = st.radio(C.UI_SEL_FILTER, filter_options, horizontal=True, key="sel_filter")
    by_label = {label: key for key, label in C.UI_DECISION_LABELS.items()}
    records = [
        r
        for r in result.readable
        if shown == C.UI_SEL_FILTER_ALL
        or (shown in by_label and r.decision == by_label[shown])
        or r.category == shown
    ]

    page_size = C.UI_SEL_PAGE_SIZE
    pages = max(1, (len(records) + page_size - 1) // page_size)
    page = 1
    if pages > 1:
        page = int(st.number_input(C.UI_SEL_PAGE, min_value=1, max_value=pages, value=1, key="sel_page"))

    for record in records[(page - 1) * page_size : page * page_size]:
        decision = C.UI_DECISION_LABELS.get(record.decision, record.decision)
        cat_icon = _CAT_ICON.get(record.category, "⚪")
        reason = " · " + "; ".join(record.defects[:1]) if record.defects else ""

        c0, c1, c2, c3, c4 = st.columns([1, 6, 1, 1, 1])
        thumb = _thumbnail_data_url(record.thumbnail_jpeg)
        if thumb:
            c0.image(thumb, width=60)
        c1.markdown(f"{decision} · {cat_icon} **{record.name}**{reason}")
        if c2.button("✅", key=f"sel_{record.name}", help=C.UI_SEL_SELECT):
            store.select(record)
            st.rerun()
        if c3.button("❌", key=f"excl_{record.name}", help=C.UI_SEL_EXCLUDE):
            store.exclude(record)
            st.rerun()
        if c4.button("↩️", key=f"und_{record.name}", help=C.UI_SEL_RESET):
            store.undecide(record)
            st.rerun()


# ═══════════════════════════════════════════════════════════════════════════
# Вкладка 5: Переименование
# ═══════════════════════════════════════════════════════════════════════════

def _preview_table(plan: RenamePlan):
    import pandas as pd  # идёт вместе со Streamlit

    frame = pd.DataFrame(
        [
            {
                C.UI_REN_COL_OLD: item.original_name,
                C.UI_REN_COL_NEW: item.new_name,
                C.UI_REN_COL_STATUS: ("⚠️ " + item.conflict_reason) if item.conflict else C.UI_REN_OK,
            }
            for item in plan.items
        ]
    )
    conflicts = [item.conflict for item in plan.items]

    def highlight(row):
        color = "background-color: rgba(255, 75, 75, 0.25)" if conflicts[row.name] else ""
        return [color] * len(row)

    return frame.style.apply(highlight, axis=1)


def render_rename_tab() -> None:
    result: ScanResult | None = st.session_state.get("scan_result")
    store: DecisionStore | None = st.session_state.get("store")
    if result is None:
        st.warning(C.UI_NEED_SCAN)
        return

    selected_count = sum(1 for r in result.readable if r.decision == DECISION_SELECTED)
    st.info(C.UI_REN_SELECTED.format(count=selected_count))
    if not selected_count:
        st.warning(C.UI_REN_NOTHING)
        return

    col1, col2, col3 = st.columns([3, 1, 2])
    with col1:
        template = st.text_input(
            C.UI_REN_TEMPLATE, value=C.DEMO_TEMPLATE, help=C.UI_REN_TEMPLATE_HELP, key="rename_template"
        )
    with col2:
        start_num = int(st.number_input(C.UI_REN_START, min_value=0, value=1, step=1, key="rename_start"))
    with col3:
        out_root = st.text_input(
            C.UI_REN_OUT, value=st.session_state.get("out_root", C.CLI_DEFAULT_OUT),
            help=C.UI_REN_OUT_HELP, key="rename_out_root",
        )
        st.session_state["out_root"] = out_root

    # Предпросмотр строится той же функцией, что и финальный план, но без выходной папки.
    try:
        plan = build_preview(result.records, template, start_num)
    except TemplateError as exc:
        st.session_state.pop("plan", None)
        st.error(str(exc))
        st.button(C.UI_REN_CONFIRM.format(count=selected_count), type="primary", disabled=True, key="rename_confirm")
        return
    st.session_state["plan"] = plan

    st.subheader(C.UI_REN_PREVIEW)
    if plan.width_expanded:
        st.warning(C.MSG_WIDTH_EXPANDED.format(width=plan.effective_width))
    st.dataframe(_preview_table(plan), hide_index=True, use_container_width=True)
    if plan.has_conflicts:
        st.error(C.UI_REN_CONFLICTS.format(count=len(plan.conflicts)))

    if not st.button(
        C.UI_REN_CONFIRM.format(count=len(plan.items)),
        type="primary",
        disabled=plan.has_conflicts,
        key="rename_confirm",
    ):
        return

    try:
        out_root_path = Path(out_root)
        if is_inside(out_root_path, result.folder):
            st.error(C.UI_REN_OUT_INSIDE)
            return
        out_dir = create_output_dir(out_root_path, result.folder)
        final_plan = build_preview(result.records, template, start_num, existing_names(out_dir))
        if final_plan.has_conflicts:
            st.session_state["plan"] = final_plan
            st.error(C.UI_REN_CONFLICTS_AFTER)
            return

        copy_bar = st.progress(0.0)

        def copy_progress(done: int, total: int, name: str) -> None:
            copy_bar.progress(done / total, text=C.UI_REN_COPYING.format(done=done, total=total, name=name))

        clear_copy_results(result.records)
        exported = copy_selected(final_plan, out_dir, progress=copy_progress)
        copy_bar.empty()
        paths = write_registry(result, out_dir)
        paths["summary"] = write_summary(result, compute_statistics(result), out_dir)
        if store is not None:
            paths["decisions_log"] = write_decisions_log(store.log, out_dir)

        st.session_state["export_result"] = {
            "out_dir": out_dir,
            "copied": exported.copied,
            "verified": exported.verified,
            "failed": exported.failed_copies,
            "paths": paths,
        }
        st.success(C.UI_REN_DONE.format(copied=exported.copied, verified=exported.verified, path=out_dir))
        if exported.failed_copies:
            st.warning(
                C.UI_REN_FAILED_HEADER.format(count=len(exported.failed_copies))
                + "\n\n"
                + "\n".join(f"- {name}: {reason}" for name, reason in exported.failed_copies)
            )
    except ExportError as exc:
        st.error(str(exc))
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        st.error(C.UI_ERR_ACCESS.format(error=exc))
    except TemplateError as exc:
        st.error(str(exc))
    except Exception as exc:  # noqa: BLE001 - трейсбек пользователю не показываем
        st.error(C.UI_ERR_UNEXPECTED.format(error=repr(exc)))


# ═══════════════════════════════════════════════════════════════════════════
# Вкладка 6: Итог
# ═══════════════════════════════════════════════════════════════════════════

def render_summary_tab() -> None:
    result: ScanResult | None = st.session_state.get("scan_result")
    export_result: dict | None = st.session_state.get("export_result")

    if result is None:
        st.warning(C.UI_NEED_SCAN)
        return

    stats = compute_statistics(result)

    st.subheader(C.UI_SUM_HEADER)
    # Не st.metric: метрики вкладки «Загрузка» должны оставаться единственными.
    for row in (
        ((C.UI_SUM_TOTAL, stats.total), (C.UI_SUM_READABLE, stats.readable),
         (C.UI_SUM_ERRORS, stats.errors), (C.UI_SUM_DUP_GROUPS, stats.duplicate_groups),
         (C.UI_SUM_SIMILAR_GROUPS, stats.similar_groups)),
        ((C.UI_SUM_OK, stats.ok), (C.UI_SUM_REVIEW, stats.needs_review), (C.UI_SUM_DEFECT, stats.with_defects)),
        ((C.UI_SUM_SELECTED, stats.selected), (C.UI_SUM_EXCLUDED, stats.excluded),
         (C.UI_SUM_UNDECIDED, stats.undecided)),
    ):
        st.markdown(" · ".join(f"**{label}:** {value}" for label, value in row))

    if not export_result:
        st.info(C.UI_SUM_NO_EXPORT)
        return

    st.divider()
    out_dir: Path = export_result["out_dir"]
    copied, verified = export_result["copied"], export_result["verified"]
    st.success(C.UI_SUM_OUT_DIR.format(path=out_dir))
    if verified == copied:
        st.success(C.UI_SUM_ALL_VERIFIED.format(count=copied))
    else:
        st.warning(C.UI_SUM_PART_VERIFIED.format(verified=verified, copied=copied))

    xlsx_path = out_dir / "registry.xlsx"
    csv_path = out_dir / "registry.csv"
    log_path = out_dir / C.DECISIONS_LOG_NAME
    dl1, dl2, dl3, dl4 = st.columns(4)
    if xlsx_path.exists():
        dl1.download_button(
            C.UI_SUM_DOWNLOAD_XLSX,
            data=xlsx_path.read_bytes(),
            file_name=xlsx_path.name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="dl_xlsx",
        )
    if csv_path.exists():
        dl2.download_button(
            C.UI_SUM_DOWNLOAD_CSV, data=csv_path.read_bytes(), file_name=csv_path.name, mime="text/csv", key="dl_csv"
        )
    if log_path.exists():
        dl3.download_button(
            C.UI_SUM_DOWNLOAD_LOG,
            data=log_path.read_bytes(),
            file_name=log_path.name,
            mime="text/csv",
            help=C.UI_SUM_DOWNLOAD_LOG_HELP,
            key="dl_log",
        )
    if dl4.button(C.UI_SUM_OPEN_FOLDER, key="open_folder") and not open_folder(out_dir):
        st.warning(C.UI_SUM_OPEN_FAILED.format(path=out_dir))


# ═══════════════════════════════════════════════════════════════════════════
# Боковая панель с порогами
# ═══════════════════════════════════════════════════════════════════════════

# Поле QualityThresholds → (подпись, минимум, максимум, шаг). Ключ виджета: thr_<поле>.
_THRESHOLD_SLIDERS: dict[str, tuple[str, float, float, float]] = {
    "dark_mean": ("Нижняя яркость: недостаток", 0.0, 120.0, 1.0),
    "dark_mean_soft": ("Нижняя яркость: проверить", 0.0, 150.0, 1.0),
    "bright_mean": ("Верхняя яркость (пересвет)", 150.0, 255.0, 1.0),
    "overexposed_share": ("Доля засвеченных пикселей: недостаток", 0.05, 1.0, 0.01),
    "overexposed_share_soft": ("Доля засвеченных пикселей: проверить", 0.0, 1.0, 0.01),
    "blur_strong": ("Резкость: недостаток (сильное размытие)", 0.0, 200.0, 1.0),
    "blur_soft": ("Резкость: проверить", 0.0, 500.0, 1.0),
    "flat_std": ("Разброс яркости: недостаток (однотонное)", 0.0, 60.0, 1.0),
    "flat_std_soft": ("Разброс яркости: проверить", 0.0, 80.0, 1.0),
    "low_detail_entropy": ("Энтропия: недостаток (нет деталей)", 0.0, 8.0, 0.1),
    "low_detail_entropy_soft": ("Энтропия: проверить", 0.0, 8.0, 0.1),
    "partial_loss_share": ("Утрата части кадра (доля снизу)", 0.02, 0.9, 0.01),
}


def _reset_thresholds() -> None:
    """Вернуть ползунки к значениям по умолчанию. Вызывается до отрисовки виджетов."""
    for field in _THRESHOLD_SLIDERS:
        st.session_state[f"thr_{field}"] = float(getattr(DEFAULT_THRESHOLDS, field))


def _render_sidebar() -> QualityThresholds:
    with st.sidebar:
        st.subheader("⚙️ Пороги качества")
        st.caption("Категории пересчитываются сразу, принятые решения об отборе не сбрасываются.")
        values = {}
        for field, (label, low, high, step) in _THRESHOLD_SLIDERS.items():
            key = f"thr_{field}"
            if key not in st.session_state:
                st.session_state[key] = float(getattr(DEFAULT_THRESHOLDS, field))
            values[field] = st.slider(label, low, high, step=step, key=key)

        st.divider()
        st.button("🔄 Сбросить пороги", on_click=_reset_thresholds, key="reset_thresholds")

        if st.button("🗑️ Начать заново", type="secondary"):
            for key in ["scan_result", "store", "plan", "export_result", "folder", "assessed_thresholds"]:
                st.session_state.pop(key, None)
            st.rerun()

    return replace(DEFAULT_THRESHOLDS, **values)


def _reassess_if_thresholds_changed(thresholds: QualityThresholds) -> None:
    """Пороги поменяли после загрузки — пересчитать категории без повторной описи."""
    result: ScanResult | None = st.session_state.get("scan_result")
    if result is None or st.session_state.get("assessed_thresholds") == thresholds:
        return
    with st.spinner("Пересчитываю категории по новым порогам…"):
        assess_quality(result, thresholds)
    st.session_state["assessed_thresholds"] = thresholds


# ═══════════════════════════════════════════════════════════════════════════
# main
# ═══════════════════════════════════════════════════════════════════════════

def main() -> None:
    st.set_page_config(page_title="ArchivePrep", page_icon="🗂️", layout="wide")
    st.title("ArchivePrep")
    st.caption(f"Предархивная обработка фотодокументов · версия {__version__}")
    st.info(ADVISORY_NOTE)

    thresholds = _render_sidebar()
    _reassess_if_thresholds_changed(thresholds)

    upload, analysis, duplicates, selection, rename, summary = st.tabs(TABS)

    with upload:
        render_upload_tab(thresholds)
    with analysis:
        render_analysis_tab()
    with duplicates:
        render_duplicates_tab()
    with selection:
        render_selection_tab()
    with rename:
        render_rename_tab()
    with summary:
        render_summary_tab()


main()
