"""Запуск без интерфейса: python -m archiveprep <папка> [опции]

Весь цикл одной командой: опись -> качество -> дубликаты -> автоотбор ->
предпросмотр имён -> копии со сверкой SHA-256 -> реестр. Порядок шагов тот же,
что в интерфейсе. Прогресс и диагностика — в stderr, итог — в stdout.

Коды выхода: 0 — успех, 1 — ошибка пользователя (одна понятная строка),
2 — непредвиденная внутренняя ошибка (с трейсбеком).
"""

from __future__ import annotations

import sys

# Проверка версии — до импорта Pillow, numpy и модулей с синтаксисом 3.10+,
# иначе на старом Python пользователь увидит SyntaxError в чужом модуле.
# Строка здесь, а не в config.py: config ещё нельзя импортировать.
if sys.version_info < (3, 10):  # pragma: no cover - проверяется только на старом Python
    sys.stderr.write(
        "ArchivePrep требует Python 3.10 или новее, у вас %d.%d.%d. "
        "Установите Python с python.org и повторите.\n" % sys.version_info[:3]
    )
    sys.exit(1)

import argparse  # noqa: E402
import traceback  # noqa: E402
from collections.abc import Sequence  # noqa: E402
from pathlib import Path  # noqa: E402

from archiveprep import __version__  # noqa: E402
from archiveprep import config as C  # noqa: E402
from archiveprep.core.decisions import DecisionStore, write_decisions_log  # noqa: E402
from archiveprep.core.duplicates import find_duplicates  # noqa: E402
from archiveprep.core.similar import find_similar  # noqa: E402
from archiveprep.core.osutil import is_inside  # noqa: E402
from archiveprep.core.quality import assess_quality  # noqa: E402
from archiveprep.core.registry import (  # noqa: E402
    compute_statistics,
    write_registry,
    write_summary,
)
from archiveprep.core.export import (  # noqa: E402
    ExportError,
    clear_copy_results,
    copy_selected,
    create_output_dir,
    existing_names,
)
from archiveprep.core.rename import TemplateError, build_preview  # noqa: E402
from archiveprep.core.scan import FolderError, format_size, scan_folder  # noqa: E402

EXIT_OK = 0
EXIT_BAD_INPUT = 1
EXIT_INTERNAL = 2


class UserError(Exception):
    """Ошибка пользователя: печатается одной строкой, код выхода 1."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m archiveprep", description=C.CLI_DESCRIPTION)
    parser.add_argument("folder", help=C.CLI_HELP_FOLDER)
    parser.add_argument("--out", default=C.CLI_DEFAULT_OUT, help=C.CLI_HELP_OUT)
    parser.add_argument("--template", default=C.DEFAULT_TEMPLATE, help=C.CLI_HELP_TEMPLATE)
    parser.add_argument("--start", type=int, default=1, help=C.CLI_HELP_START)
    parser.add_argument("--select", default=C.CLI_DEFAULT_SELECT, help=C.CLI_HELP_SELECT)
    parser.add_argument("--dry-run", action="store_true", help=C.CLI_HELP_DRY_RUN)
    parser.add_argument("--recursive", action="store_true", help=C.CLI_HELP_RECURSIVE)
    parser.add_argument("-q", "--quiet", action="store_true", help=C.CLI_HELP_QUIET)
    parser.add_argument("-v", "--verbose", action="store_true", help=C.CLI_HELP_VERBOSE)
    parser.add_argument("--version", action="version", version=f"ArchivePrep {__version__}")
    return parser


def _out(text: str = "") -> None:
    _write(sys.stdout, text)


def _err(text: str) -> None:
    _write(sys.stderr, text)


def _write(stream, text: str) -> None:
    """Печать, которая не падает на кириллице в консоли с кодовой страницей 866."""
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(encoding, errors="replace").decode(encoding) + "\n")


def _parse_select(value: str) -> list[str]:
    categories = []
    for key in (part.strip().lower() for part in value.split(",")):
        if not key:
            continue
        if key not in C.CLI_SELECT_KEYS:
            allowed = ", ".join(C.CLI_SELECT_KEYS)
            raise UserError(C.CLI_ERR_BAD_SELECT.format(key=key, allowed=allowed))
        categories.append(C.CLI_SELECT_KEYS[key])
    return categories


def _run(args: argparse.Namespace) -> int:
    categories = _parse_select(args.select)
    progress = None if args.quiet else _progress(C.CLI_PROGRESS_SCAN)

    # 1. Опись
    try:
        result = scan_folder(args.folder, recursive=args.recursive, thumbnails=False, progress=progress)
    except FolderError as exc:
        raise UserError(str(exc)) from exc
    if result.total == 0:
        formats = ", ".join(C.SUPPORTED_EXTENSIONS)
        raise UserError(C.CLI_ERR_NO_IMAGES.format(formats=formats))

    out_root = Path(args.out)
    if is_inside(out_root, result.folder):
        raise UserError(C.CLI_ERR_OUT_INSIDE_SOURCE)

    # 2. Качество, 3. дубликаты
    assess_quality(result)
    groups = find_duplicates(result)
    find_similar(result)

    # 4. Отбор: сначала рекомендованный экземпляр в каждой группе дублей,
    # потом автоотбор по категориям — уже решённые записи не трогаем,
    # иначе в копии попадут оба одинаковых файла.
    store = DecisionStore.from_result(result)
    for group in groups:
        store.apply_duplicate_choice(group)
    # Через DecisionStore, чтобы автоотбор попал в журнал решений.
    store.bulk_select_undecided(categories)

    # 5. Предпросмотр имён (проверяет шаблон до создания папки)
    plan = build_preview(result.records, args.template, args.start)

    _print_inventory(result, args.verbose)
    stats = compute_statistics(result)
    _out(C.CLI_QUALITY.format(ok=stats.ok, review=stats.needs_review, defect=stats.with_defects))
    _out(C.CLI_DUPLICATES.format(groups=stats.duplicate_groups, files=stats.duplicate_files))
    _out(C.CLI_SIMILAR.format(groups=stats.similar_groups))
    _out(C.CLI_SELECTED.format(selected=stats.selected, excluded=stats.excluded, undecided=stats.undecided))
    _print_preview(plan)

    if not args.dry_run and not plan.items:
        raise UserError(C.CLI_NOTHING_SELECTED)

    # 6. Выходная папка; копии со сверкой (кроме --dry-run); реестр, сводка, журнал
    try:
        out_dir = create_output_dir(out_root, result.folder)
        clear_copy_results(result.records)
        exported = None
        if not args.dry_run:
            plan = build_preview(result.records, args.template, args.start, existing_names(out_dir))
            if plan.has_conflicts:
                lines = [C.CLI_ERR_CONFLICTS] + [
                    f"  {i.original_name} -> {i.new_name}: {i.conflict_reason}" for i in plan.conflicts
                ]
                raise UserError("\n".join(lines))
            exported = copy_selected(plan, out_dir, None if args.quiet else _progress(C.CLI_PROGRESS_COPY))
    except ExportError as exc:
        raise UserError(str(exc)) from exc
    paths = write_registry(result, out_dir)
    paths["summary"] = write_summary(result, compute_statistics(result), out_dir, dry_run=args.dry_run)
    paths["decisions_log"] = write_decisions_log(store.log, out_dir)

    if exported is None:
        _out()
        _out(C.CLI_DRY_RUN_DONE)
        _out(C.CLI_OUT_DIR.format(path=str(out_dir)))
        for name, path in paths.items():
            if path is not None:
                _out(C.CLI_ARTIFACT.format(name=name, path=str(path)))
        return EXIT_OK

    _out()
    _out(C.CLI_COPIED.format(copied=exported.copied, verified=exported.verified))
    if exported.failed_copies:
        _out(C.CLI_FAILED_HEADER.format(count=len(exported.failed_copies)))
        for name, reason in exported.failed_copies:
            _out(f"  {name}: {reason}")
    _out(C.CLI_OUT_DIR.format(path=str(out_dir)))
    for name, path in paths.items():
        if path is not None:
            _out(C.CLI_ARTIFACT.format(name=name, path=str(path)))
    return EXIT_OK


def _progress(template: str):
    def report(done: int, total: int, name: str) -> None:
        _err(template.format(done=done, total=total, name=name))

    return report


def _print_inventory(result, verbose: bool) -> None:
    _out(C.CLI_FOUND.format(total=result.total))
    _out(C.CLI_READABLE.format(count=len(result.readable)))
    _out(C.CLI_ERRORS.format(count=len(result.errors)))
    _out(C.CLI_SECONDS.format(seconds=result.seconds))

    if verbose and result.readable:
        _out()
        _out(C.CLI_FILES_HEADER)
        for record in result.readable:
            date = record.taken_at.strftime("%d.%m.%Y %H:%M") if record.taken_at else C.CLI_DATE_UNKNOWN
            extra = ", ".join(filter(None, [record.camera, record.author]))
            _out(
                f"  {record.name}: {record.image_format} {record.resolution}, "
                f"{format_size(record.size_bytes)}, {date}" + (f" ({extra})" if extra else "")
            )

    if result.errors:
        _out()
        _out(C.CLI_ERRORS_HEADER)
        for record in result.errors:
            _out(f"  {record.name}: {record.error}")
    _out()


def _print_preview(plan) -> None:
    if plan.width_expanded:
        _out(C.MSG_WIDTH_EXPANDED.format(width=plan.effective_width))
    if not plan.items:
        return
    shown = plan.items[: C.CLI_PREVIEW_LIMIT]
    _out(C.CLI_PREVIEW_HEADER.format(shown=len(shown), total=len(plan.items)))
    for item in shown:
        mark = f"  ! {item.conflict_reason}" if item.conflict else ""
        _out(f"  {item.original_name} -> {item.new_name}{mark}")


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа. Возвращает код выхода, sys.exit не вызывает — так её тестируют."""
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except (UserError, TemplateError) as exc:
        _err(C.CLI_ERR_PREFIX + str(exc))
        return EXIT_BAD_INPUT
    except Exception:  # noqa: BLE001 - непредвиденное показываем целиком
        _err(C.CLI_ERR_INTERNAL)
        _err(traceback.format_exc())
        return EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
