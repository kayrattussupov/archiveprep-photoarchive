"""Smoke-тесты каркаса: пакет импортируется, CLI и интерфейс запускаются, фикстуры честные."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import archiveprep
from archiveprep import config
from archiveprep.__main__ import EXIT_BAD_INPUT, EXIT_OK, main
from archiveprep.core.scan import FolderError, count_by_extension, list_image_files

from conftest import BROKEN_NAMES, DATASET_DIR, EVERYDAY_DIR, IMAGE_NAMES, READABLE_NAMES


def folder_snapshot(folder: Path) -> dict[str, str]:
    """Имя файла -> SHA-256. Так проверяем, что папку никто не изменил."""
    return {
        item.name: hashlib.sha256(item.read_bytes()).hexdigest()
        for item in sorted(folder.iterdir())
        if item.is_file()
    }


# --- пакет и настройки -------------------------------------------------------


def test_package_has_version():
    assert archiveprep.__version__


def test_core_does_not_import_streamlit():
    """Инвариант: ядро работает без интерфейса. Проверяем в чистом процессе."""
    code = (
        "import sys, archiveprep.core.scan, archiveprep.config, archiveprep.__main__; "
        "sys.exit(1 if 'streamlit' in sys.modules else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=EVERYDAY_DIR)
    assert result.returncode == 0


def test_thresholds_are_consistent():
    t = config.DEFAULT_THRESHOLDS
    assert 0 < t.dark_mean < t.bright_mean < 255
    assert 0 < t.blur_strong < t.blur_soft
    assert 0 < t.overexposed_share < 1
    assert all(ext == ext.lower() and ext.startswith(".") for ext in config.SUPPORTED_EXTENSIONS)


# --- список файлов -----------------------------------------------------------


def test_list_image_files_takes_only_images(photo_dir: Path):
    files = list_image_files(photo_dir)
    assert [f.name for f in files] == list(IMAGE_NAMES)


def test_list_image_files_keeps_broken_files(photo_dir: Path):
    """Битые файлы нельзя пропускать молча: они должны дойти до описи и стать ошибками."""
    names = {f.name for f in list_image_files(photo_dir)}
    assert set(BROKEN_NAMES) <= names


def test_list_image_files_does_not_touch_source(photo_dir: Path):
    before = folder_snapshot(photo_dir)
    list_image_files(photo_dir)
    assert folder_snapshot(photo_dir) == before


def test_list_image_files_ignores_subfolders_unless_recursive(photo_dir: Path):
    nested = photo_dir / "вложенная папка"
    nested.mkdir()
    (nested / "inner.png").write_bytes((photo_dir / "picture.png").read_bytes())
    # Папка с именем как у картинки не должна считаться файлом.
    (photo_dir / "folder.jpg").mkdir()

    assert len(list_image_files(photo_dir)) == len(IMAGE_NAMES)
    assert len(list_image_files(photo_dir, recursive=True)) == len(IMAGE_NAMES) + 1


def test_empty_folder_gives_empty_list(tmp_path: Path):
    assert list_image_files(tmp_path) == []


def test_path_in_quotes_is_accepted(photo_dir: Path):
    """Путь, скопированный из Проводника через «Копировать как путь», приходит в кавычках."""
    assert len(list_image_files(f'"{photo_dir}"')) == len(IMAGE_NAMES)


@pytest.mark.parametrize(
    ("make_path", "message"),
    [
        (lambda tmp: tmp / "нет такой папки", "Папка не найдена"),
        (lambda tmp: "", "Укажите папку"),
        (lambda tmp: "   ", "Укажите папку"),
    ],
)
def test_bad_folder_gives_clear_error(tmp_path: Path, make_path, message: str):
    with pytest.raises(FolderError, match=message):
        list_image_files(make_path(tmp_path))


def test_file_instead_of_folder_gives_clear_error(photo_dir: Path):
    with pytest.raises(FolderError, match="файл, а не папка"):
        list_image_files(photo_dir / "normal.jpg")


def test_count_by_extension_is_case_insensitive(photo_dir: Path):
    counts = count_by_extension(list_image_files(photo_dir))
    assert counts == {".jpg": 7, ".jpeg": 1, ".png": 1, ".tiff": 1}


# --- синтетические фото: фикстуры должны быть тем, чем названы -----------------


def gray_stats(path: Path) -> tuple[float, float]:
    with Image.open(path) as image:
        image.load()
        gray = np.asarray(image.convert("L"), dtype=np.float64)
    return float(gray.mean()), float(gray.std())


@pytest.mark.parametrize("name", READABLE_NAMES)
def test_synthetic_readable_files_decode(photo_dir: Path, name: str):
    with Image.open(photo_dir / name) as image:
        image.load()
        assert image.size == (640, 480)


@pytest.mark.parametrize("name", BROKEN_NAMES)
def test_synthetic_broken_files_do_not_decode(photo_dir: Path, name: str):
    with pytest.raises(Exception):
        with Image.open(photo_dir / name) as image:
            image.load()


def test_synthetic_photos_differ_as_named(photo_dir: Path):
    t = config.DEFAULT_THRESHOLDS
    normal_mean, normal_std = gray_stats(photo_dir / "normal.jpg")
    dark_mean, _ = gray_stats(photo_dir / "dark.jpg")
    bright_mean, _ = gray_stats(photo_dir / "overexposed.jpg")
    _, flat_std = gray_stats(photo_dir / "flat.jpg")

    assert t.dark_mean < normal_mean < t.bright_mean
    assert normal_std > t.flat_std
    assert dark_mean < t.dark_mean
    assert bright_mean > t.bright_mean
    assert flat_std < t.flat_std


def test_synthetic_duplicate_is_byte_identical(photo_dir: Path):
    original = (photo_dir / "normal.jpg").read_bytes()
    assert (photo_dir / "normal_copy.JPEG").read_bytes() == original
    assert (photo_dir / "picture.png").read_bytes() != original


# --- CLI ---------------------------------------------------------------------


def test_cli_counts_files(photo_dir: Path, tmp_path: Path, capsys):
    assert main([str(photo_dir), "--out", str(tmp_path / "out"), "--dry-run"]) == EXIT_OK
    out = capsys.readouterr().out
    assert f"Найдено фотодокументов: {len(IMAGE_NAMES)}" in out
    assert f"успешно обработано: {len(READABLE_NAMES)}" in out
    assert f"с ошибками: {len(BROKEN_NAMES)}" in out
    # Ошибка файла печатается с причиной всегда, даже без --verbose.
    assert "broken_header.jpg: Файл повреждён" in out
    # Без --verbose по читаемым файлам детали (дата, камера) не печатаются.
    assert "normal.jpg:" not in out


def test_cli_verbose_lists_readable_files(photo_dir: Path, tmp_path: Path, capsys):
    assert main([str(photo_dir), "--out", str(tmp_path / "out"), "--verbose", "--dry-run"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "normal.jpg: JPEG 640×480" in out
    assert "дата неизвестна" in out


def test_cli_missing_folder_is_error_without_traceback(tmp_path: Path, capsys):
    assert main([str(tmp_path / "missing")]) == EXIT_BAD_INPUT
    captured = capsys.readouterr()
    assert "Папка не найдена" in captured.err
    assert "Traceback" not in captured.err


def test_cli_empty_folder_is_error(tmp_path: Path, capsys):
    assert main([str(tmp_path)]) == EXIT_BAD_INPUT
    assert "нет изображений" in capsys.readouterr().err


def test_cli_runs_as_module(photo_dir: Path, tmp_path: Path):
    """Команда из README: python -m archiveprep <папка>, в том числе с кириллицей в выводе."""
    result = subprocess.run(
        [sys.executable, "-m", "archiveprep", str(photo_dir), "--out", str(tmp_path / "out"), "--dry-run"],
        cwd=EVERYDAY_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert result.returncode == EXIT_OK, result.stderr
    assert "Найдено фотодокументов" in result.stdout


# --- интерфейс ---------------------------------------------------------------


@pytest.fixture
def app():
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(str(EVERYDAY_DIR / "app.py"), default_timeout=30)


def test_app_starts_without_errors(app):
    app.run()
    assert not app.exception
    assert app.title[0].value == "ArchivePrep"
    assert [tab.label for tab in app.tabs] == [
        "Загрузка",
        "Анализ",
        "Дубликаты",
        "Отбор",
        "Переименование",
        "Итог",
    ]
    assert any(config.ADVISORY_NOTE in info.value for info in app.info)


def test_app_counts_files_in_folder(app, photo_dir: Path):
    app.run()
    app.text_input(key="folder_input").set_value(str(photo_dir))
    app.button(key="scan_button").click().run()

    assert not app.exception
    assert not app.error
    values = [m.value for m in app.metric]
    assert values == [str(len(IMAGE_NAMES)), str(len(READABLE_NAMES)), str(len(BROKEN_NAMES))]


def test_app_shows_readable_table_and_errors(app, photo_dir: Path):
    app.run()
    app.text_input(key="folder_input").set_value(str(photo_dir))
    app.button(key="scan_button").click().run()

    assert not app.exception
    dataframes = [c.value for c in app.dataframe]
    readable_table = next(df for df in dataframes if "normal.jpg" in df["Исходное имя"].values)
    errors_table = next(df for df in dataframes if "Причина" in df.columns)

    assert "Превью" in readable_table.columns
    assert readable_table.loc[readable_table["Исходное имя"] == "normal.jpg", "Превью"].iloc[0]
    assert set(errors_table["Исходное имя"]) == set(BROKEN_NAMES)
    assert all(errors_table["Причина"].str.len() > 0)


def test_app_shows_message_instead_of_traceback(app, tmp_path: Path):
    app.run()
    app.text_input(key="folder_input").set_value(str(tmp_path / "нет такой папки"))
    app.button(key="scan_button").click().run()

    assert not app.exception
    assert "Папка не найдена" in app.error[0].value


def test_app_warns_about_empty_folder(app, tmp_path: Path):
    app.run()
    app.text_input(key="folder_input").set_value(str(tmp_path))
    app.button(key="scan_button").click().run()

    assert not app.exception
    assert "нет изображений" in app.warning[0].value


# --- датасет организаторов ---------------------------------------------------


def test_dataset_matches_expected_counts():
    """Коллекция на месте и не изменилась: расширения сходятся с expected.json."""
    expected = json.loads((DATASET_DIR / "expected.json").read_text(encoding="utf-8"))
    files = list_image_files(DATASET_DIR)

    assert len(files) == expected["total_files"] == 150
    assert count_by_extension(files) == expected["extensions"]
    assert set(expected["broken"]) <= {f.name for f in files}
