"""Переименование отобранных фотографий по шаблону. ТЗ 4.5.

Шаблон: `F708_OP1_D25_{###}` — `{###}` заменяется на порядковый номер с ведущими
нулями (ширина = числу `#`), `{n}` — номер без дополнения нулями.

Построение предпросмотра (`parse_template`, `build_preview`) чистое: в файловую
систему не ходит. Копирование по готовому плану — в `core/export.py`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from archiveprep.config import (
    MAX_NAME_LENGTH,
    MSG_CONFLICT_EXISTING,
    MSG_CONFLICT_INTERNAL,
    MSG_START_NEGATIVE,
    MSG_TEMPLATE_CONTROL_CHAR,
    MSG_TEMPLATE_EMPTY,
    MSG_TEMPLATE_FORBIDDEN_CHAR,
    MSG_TEMPLATE_MANY_PLACEHOLDERS,
    MSG_TEMPLATE_NO_PLACEHOLDER,
    MSG_TEMPLATE_RESERVED,
    MSG_TEMPLATE_TOO_LONG,
    MSG_TEMPLATE_TRAILING,
)
from archiveprep.core.scan import PhotoRecord

DECISION_SELECTED = "selected"

#: {###} — ширина = числу решёток; {n} — без дополнения нулями.
PLACEHOLDER_RE = re.compile(r"\{(#+|n)\}")

FORBIDDEN_CHARS = frozenset('<>:"/\\|?*')
RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


class TemplateError(ValueError):
    """Шаблон переименования содержит ошибку. Текст можно показывать пользователю."""


@dataclass(frozen=True)
class ParsedTemplate:
    """Разобранный шаблон. Создаётся через parse_template."""

    raw: str
    prefix: str
    suffix: str
    width: int  # 3 для {###}, 0 для {n}
    zero_padded: bool

    def format_number(self, number: int, width: int | None = None) -> str:
        """Номер без расширения: 1 -> «001» при width=3."""
        if not self.zero_padded:
            return str(number)
        return str(number).zfill(self.width if width is None else width)

    def effective_width(self, count: int, start: int) -> int:
        """Ширина с учётом переполнения: 3 при 150 файлах, 4 при 1500."""
        if not self.zero_padded or count <= 0:
            return self.width
        return max(self.width, len(str(start + count - 1)))

    def stem(self, number: int, width: int | None = None) -> str:
        return f"{self.prefix}{self.format_number(number, width)}{self.suffix}"


@dataclass(frozen=True)
class RenameItem:
    """Строка предпросмотра «старое имя → новое имя»."""

    record: PhotoRecord
    new_name: str
    index: int = 0  # порядковый номер в плане (= номер в имени)
    conflict: bool = False
    conflict_reason: str = ""

    @property
    def original_name(self) -> str:
        return self.record.name


@dataclass
class RenamePlan:
    items: list[RenameItem] = field(default_factory=list)
    width_expanded: bool = False  # ширина нумерации увеличена автоматически
    effective_width: int = 0

    @property
    def conflicts(self) -> list[RenameItem]:
        return [item for item in self.items if item.conflict]

    @property
    def has_conflicts(self) -> bool:
        return any(item.conflict for item in self.items)

    @property
    def selected_items(self) -> list[RenameItem]:
        """Элементы, которые можно копировать (без конфликтов)."""
        return [item for item in self.items if not item.conflict]

    def pairs(self) -> list[tuple[str, str]]:
        """Предпросмотр в виде [(старое имя, новое имя), ...]."""
        return [(item.original_name, item.new_name) for item in self.items]


# --- шаблон ------------------------------------------------------------------


def parse_template(template: str) -> ParsedTemplate:
    """Разобрать и проверить шаблон. Бросает TemplateError с текстом для пользователя."""
    if template is None or not template.strip():
        raise TemplateError(MSG_TEMPLATE_EMPTY)

    matches = list(PLACEHOLDER_RE.finditer(template))
    if not matches:
        raise TemplateError(MSG_TEMPLATE_NO_PLACEHOLDER)
    if len(matches) > 1:
        raise TemplateError(MSG_TEMPLATE_MANY_PLACEHOLDERS)

    match = matches[0]
    prefix, suffix = template[: match.start()], template[match.end() :]
    fixed_text = prefix + suffix
    for char in fixed_text:
        if char in FORBIDDEN_CHARS:
            raise TemplateError(MSG_TEMPLATE_FORBIDDEN_CHAR.format(char=char))
        if ord(char) < 32:
            raise TemplateError(MSG_TEMPLATE_CONTROL_CHAR.format(code=ord(char)))
    # Остальные фигурные скобки — скорее всего опечатка в заполнителе ({##, {N}).
    for char in "{}":
        if char in fixed_text:
            raise TemplateError(MSG_TEMPLATE_FORBIDDEN_CHAR.format(char=char))
    if template[-1] in ". " or template[0] == " ":
        raise TemplateError(MSG_TEMPLATE_TRAILING)

    group = match.group(1)
    zero_padded = group != "n"
    return ParsedTemplate(
        raw=template,
        prefix=prefix,
        suffix=suffix,
        width=len(group) if zero_padded else 0,
        zero_padded=zero_padded,
    )


def _validate_name(stem: str, new_name: str) -> None:
    if stem.split(".")[0].upper() in RESERVED_NAMES:
        raise TemplateError(MSG_TEMPLATE_RESERVED.format(name=new_name))
    if len(new_name) > MAX_NAME_LENGTH:
        raise TemplateError(MSG_TEMPLATE_TOO_LONG.format(name=new_name, limit=MAX_NAME_LENGTH))


def find_conflicts(
    new_names: Sequence[str],
    existing_names: frozenset[str] = frozenset(),
) -> list[str]:
    """Причина конфликта для каждого имени ('' — конфликта нет). Без учёта регистра.

    Совпадение внутри плана помечается у обеих строк.
    """
    taken = {name.casefold() for name in existing_names}
    first_by_key: dict[str, int] = {}
    reasons = [""] * len(new_names)
    for position, name in enumerate(new_names):
        key = name.casefold()
        if key in taken:
            reasons[position] = MSG_CONFLICT_EXISTING.format(name=name)
        if key in first_by_key:
            other = first_by_key[key]
            reasons[position] = reasons[position] or MSG_CONFLICT_INTERNAL.format(
                other=new_names[other]
            )
            if not reasons[other]:
                reasons[other] = MSG_CONFLICT_INTERNAL.format(other=name)
        else:
            first_by_key[key] = position
    return reasons


def build_preview(
    records: Sequence[PhotoRecord],
    template: str,
    start_number: int = 1,
    existing_names: frozenset[str] = frozenset(),
    *,
    only_selected: bool = True,
) -> RenamePlan:
    """План переименования. На диск ничего не пишет.

    Участвуют только отобранные записи (decision == "selected"), если
    `only_selected` не выключен. Нумерация непрерывна от `start_number`,
    расширение берётся из файла и приводится к нижнему регистру.
    `existing_names` — имена, уже занятые в целевой папке.
    """
    parsed = parse_template(template)
    if start_number < 0:
        raise TemplateError(MSG_START_NEGATIVE)

    chosen = [
        r for r in records if r.ok and (not only_selected or r.decision == DECISION_SELECTED)
    ]
    width = parsed.effective_width(len(chosen), start_number)

    stems: list[str] = []
    names: list[str] = []
    for number, record in enumerate(chosen, start=start_number):
        stem = parsed.stem(number, width)
        new_name = stem + record.extension.lower()
        _validate_name(stem, new_name)
        stems.append(stem)
        names.append(new_name)

    reasons = find_conflicts(names, existing_names)
    items = [
        RenameItem(
            record=record,
            new_name=name,
            index=number,
            conflict=bool(reason),
            conflict_reason=reason,
        )
        for number, (record, name, reason) in enumerate(
            zip(chosen, names, reasons), start=start_number
        )
    ]
    return RenamePlan(
        items=items,
        width_expanded=parsed.zero_padded and width > parsed.width,
        effective_width=width,
    )


def build_rename_plan(
    records: Sequence[PhotoRecord],
    template: str,
    start: int = 1,
    existing_names: frozenset[str] = frozenset(),
) -> RenamePlan:
    """Совместимость со старым вызовом из app.py: то же, что build_preview."""
    return build_preview(records, template, start, existing_names)
