"""Ядро ArchivePrep. Здесь нельзя импортировать Streamlit: ядро работает из CLI и тестов."""
from archiveprep.core.scan import PhotoRecord, ScanResult, scan_folder
from archiveprep.core.quality import assess_quality, assess_one
from archiveprep.core.duplicates import DuplicateGroup, find_duplicates
from archiveprep.core.decisions import DecisionStore
from archiveprep.core.rename import (
    RenamePlan,
    RenameItem,
    TemplateError,
    build_rename_plan,
)
from archiveprep.core.export import (
    ExportError,
    ExportResult,
    clear_copy_results,
    copy_selected,
    create_output_dir,
    existing_names,
)
from archiveprep.core.registry import Statistics, compute_statistics, write_registry, write_summary

__all__ = [
    "PhotoRecord",
    "ScanResult",
    "scan_folder",
    "assess_quality",
    "assess_one",
    "DuplicateGroup",
    "find_duplicates",
    "DecisionStore",
    "RenamePlan",
    "RenameItem",
    "TemplateError",
    "build_rename_plan",
    "ExportError",
    "ExportResult",
    "clear_copy_results",
    "copy_selected",
    "create_output_dir",
    "existing_names",
    "Statistics",
    "compute_statistics",
    "write_registry",
    "write_summary",
]
