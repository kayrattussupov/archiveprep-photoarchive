"""Управление решениями об отборе фотографий. ТЗ 4.4.

DecisionStore хранит стек отмены и предоставляет методы для поштучного
и массового выставления решений. Отмена работает как одна операция —
возвращает состояние до последнего действия в этом хранилище.
Стек отмены ограничен UNDO_DEPTH операциями; журнал (`log`) хранит всё:
когда, кем (источник: вручную / массово / дубликаты / отмена) и что изменено.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from archiveprep.config import (
    CATEGORY_DEFECT,
    CATEGORY_OK,
    DECISION_LABELS,
    CSV_DELIMITER,
    CSV_LINE_TERMINATOR,
    DECISIONS_LOG_COLUMNS,
    DECISIONS_LOG_NAME,
    MSG_UNDO_LABEL,
    SOURCE_LABELS,
    UNDO_DEPTH,
)
from archiveprep.core.scan import PhotoRecord, ScanResult

DECISION_SELECTED = "selected"
DECISION_EXCLUDED = "excluded"
DECISION_UNDECIDED = "undecided"
DECISIONS = (DECISION_SELECTED, DECISION_EXCLUDED, DECISION_UNDECIDED)

SOURCE_MANUAL = "manual"
SOURCE_BULK = "bulk"
SOURCE_DUPLICATE = "duplicate"
SOURCE_SIMILAR = "similar"
SOURCE_UNDO = "undo"


@dataclass
class _Snapshot:
    label: str
    states: list[tuple[PhotoRecord, str]]  # (record, decision_before)


@dataclass(frozen=True)
class LogEntry:
    """Одна строка журнала решений: когда, кем (источник), что и с каким файлом."""

    timestamp: datetime
    source: str
    operation: str
    name: str
    before: str
    after: str

    def as_row(self) -> list[str]:
        return [
            self.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            SOURCE_LABELS.get(self.source, self.source),
            self.operation,
            self.name,
            DECISION_LABELS.get(self.before, self.before),
            DECISION_LABELS.get(self.after, self.after),
        ]


def write_decisions_log(log: Iterable[LogEntry], out_dir: Path) -> Path:
    """Записать журнал решений в ``out_dir/decisions_log.csv``. Возвращает путь.

    Журнал показывает, как сложился отбор: когда, кем (вручную / массово /
    по дублям / отмена) и что изменилось. Пустой журнал пишется с одной
    шапкой — выходная папка остаётся предсказуемой по составу.
    UTF-8 с BOM, как у реестра: Excel открывает кириллицу без настроек.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / DECISIONS_LOG_NAME
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=CSV_DELIMITER, lineterminator=CSV_LINE_TERMINATOR)
        writer.writerow(DECISIONS_LOG_COLUMNS)
        writer.writerows(entry.as_row() for entry in log)
    return path


class DecisionStore:
    """Управляет решениями с поддержкой отмены.

    Хранилище мутирует поля `decision` прямо в `PhotoRecord`, не делает копий.
    """

    def __init__(self, records: list[PhotoRecord], undo_depth: int = UNDO_DEPTH) -> None:
        self._records = records
        self._history: list[_Snapshot] = []
        self._undo_depth = undo_depth
        self.log: list[LogEntry] = []

    @classmethod
    def from_result(cls, result: ScanResult) -> "DecisionStore":
        return cls(result.readable)

    # --- поштучные операции ---

    def select(self, record: PhotoRecord) -> None:
        self._apply([(record, DECISION_SELECTED)], f"Отобрать {record.name}", SOURCE_MANUAL)

    def exclude(self, record: PhotoRecord) -> None:
        self._apply([(record, DECISION_EXCLUDED)], f"Исключить {record.name}", SOURCE_MANUAL)

    def undecide(self, record: PhotoRecord) -> None:
        self._apply([(record, DECISION_UNDECIDED)], f"Сбросить решение {record.name}", SOURCE_MANUAL)

    def set_decision(self, record: PhotoRecord, decision: str) -> None:
        if decision not in DECISIONS:
            raise ValueError(f"Неизвестное решение: {decision!r}")
        self._apply([(record, decision)], f"Решение для {record.name}", SOURCE_MANUAL)

    # --- массовые операции ---

    def bulk_select_ok(self) -> int:
        """Отобрать снимки без замечаний, по которым решения ещё нет.

        Возвращает количество затронутых.
        """
        return self._bulk_by_category(
            CATEGORY_OK, DECISION_SELECTED, "Отобрать все без замечаний"
        )

    def bulk_exclude_defects(self) -> int:
        """Исключить снимки с дефектами, по которым решения ещё нет.

        Возвращает количество затронутых.
        """
        return self._bulk_by_category(
            CATEGORY_DEFECT, DECISION_EXCLUDED, "Исключить все с недостатками"
        )

    def _bulk_by_category(self, category: str, decision: str, title: str) -> int:
        """Массовая операция по категории — только там, где решения ещё нет.

        Уже принятые решения (вручную или выбором в группе дублей) не трогаем:
        иначе исключённый экземпляр дубля снова попал бы в копии. Чтобы изменить
        принятое решение, есть кнопки у строки и «Отменить».
        """
        affected = [
            r
            for r in self._records
            if r.category == category and r.decision == DECISION_UNDECIDED
        ]
        if not affected:
            return 0
        self._apply(
            [(r, decision) for r in affected],
            f"{title} ({len(affected)})",
            SOURCE_BULK,
        )
        return len(affected)

    def bulk_select_undecided(self, categories: Iterable[str]) -> int:
        """Отобрать нерешённые снимки указанных категорий (автоотбор CLI --select).

        Уже принятые решения (вручную или выбором в группе дублей) не трогает,
        иначе второй экземпляр дубля снова попадёт в копии.
        """
        wanted = set(categories)
        affected = [
            r for r in self._records if r.decision == DECISION_UNDECIDED and r.category in wanted
        ]
        if not affected:
            return 0
        self._apply(
            [(r, DECISION_SELECTED) for r in affected],
            f"Автоотбор по категориям ({len(affected)})",
            SOURCE_BULK,
        )
        return len(affected)

    def apply_duplicate_choice(self, group) -> int:
        """Отобрать рекомендованный экземпляр группы, исключить остальных."""
        changes = [
            (m, DECISION_SELECTED if m is group.recommended else DECISION_EXCLUDED)
            for m in group.members
        ]
        self._apply(changes, f"Выбор в группе дублей (SHA {group.sha256[:8]}…)", SOURCE_DUPLICATE)
        return len(group.members)

    def apply_similar_choice(self, group) -> int:
        """Отобрать выбранный кадр среди визуально похожих, исключить остальных.

        Решение принимает пользователь; из точных групп затрагивается только представитель.
        """
        changes = [
            (m, DECISION_SELECTED if m is group.recommended else DECISION_EXCLUDED)
            for m in group.members
        ]
        self._apply(changes, f"Выбор среди похожих ({group.recommended.name})", SOURCE_SIMILAR)
        return len(group.members)

    # --- отмена ---

    @property
    def can_undo(self) -> bool:
        return bool(self._history)

    @property
    def undo_label(self) -> str:
        return self._history[-1].label if self._history else ""

    def undo(self) -> str:
        """Откатить последнюю операцию. Возвращает её метку или '' если нечего откатывать."""
        if not self._history:
            return ""
        snapshot = self._history.pop()
        now = datetime.now()
        operation = MSG_UNDO_LABEL.format(label=snapshot.label)
        for record, prev_decision in snapshot.states:
            self.log.append(
                LogEntry(now, SOURCE_UNDO, operation, record.name, record.decision, prev_decision)
            )
            record.decision = prev_decision
        return snapshot.label

    # --- счётчики ---

    def counts(self) -> dict[str, int]:
        return {
            DECISION_SELECTED: sum(1 for r in self._records if r.decision == DECISION_SELECTED),
            DECISION_EXCLUDED: sum(1 for r in self._records if r.decision == DECISION_EXCLUDED),
            DECISION_UNDECIDED: sum(1 for r in self._records if r.decision == DECISION_UNDECIDED),
        }

    # --- внутренние методы ---

    def _apply(self, changes: list[tuple[PhotoRecord, str]], label: str, source: str) -> None:
        """Одна операция: снимок для отмены, запись в журнал, новые решения."""
        self._history.append(
            _Snapshot(label=label, states=[(record, record.decision) for record, _ in changes])
        )
        if len(self._history) > self._undo_depth:
            del self._history[: len(self._history) - self._undo_depth]
        now = datetime.now()
        for record, decision in changes:
            self.log.append(LogEntry(now, source, label, record.name, record.decision, decision))
            record.decision = decision
