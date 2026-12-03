"""Открытие папки в файловом менеджере системы (кнопка «Открыть папку» на вкладке Итог)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def open_folder(path: Path) -> bool:
    """Открыть папку в Проводнике / Finder / файловом менеджере. True — если получилось."""
    path = Path(path)
    if not path.is_dir():
        return False
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])  # noqa: S603, S607
        else:
            subprocess.Popen(["xdg-open", str(path)])  # noqa: S603, S607
    except OSError:
        return False
    return True


def is_inside(child: Path, parent: Path) -> bool:
    """Лежит ли child внутри parent (или совпадает с ним)."""
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
    except ValueError:
        return False
    return True
