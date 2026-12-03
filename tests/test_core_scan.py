"""Тесты описи: целые и битые файлы, форматы, EXIF, дата, неизменность исходной папки."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from archiveprep.config import THUMBNAIL_MAX_SIDE
from archiveprep.core import scan as scan_module
from archiveprep.core.scan import (
    DATE_SOURCE_FILENAME,
    FolderError,
    date_from_filename,
    format_size,
    scan_file,
    scan_folder,
    to_rgb8,
)

from conftest import (
    BROKEN_NAMES,
    DATASET_DIR,
    IMAGE_NAMES,
    READABLE_NAMES,
    normal_image,
    save_with_exif,
)


def folder_snapshot(folder: Path) -> dict[str, tuple[str, int]]:
    """Имя -> (SHA-256, время изменения). Так проверяем, что папку никто не тронул."""
    return {
        item.name: (hashlib.sha256(item.read_bytes()).hexdigest(), item.stat().st_mtime_ns)
        for item in sorted(folder.iterdir())
        if item.is_file()
    }


def by_name(result) -> dict:
    return {record.name: record for record in result.records}


# --- папка целиком -----------------------------------------------------------


def test_scan_counts_readable_and_broken(photo_dir: Path):
    result = scan_folder(photo_dir)

    assert result.total == len(IMAGE_NAMES)
    assert [r.name for r in result.readable] == list(READABLE_NAMES)
    assert sorted(r.name for r in result.errors) == sorted(BROKEN_NAMES)


def test_broken_file_does_not_stop_processing(photo_dir: Path):
    """Битый файл стоит в начале списка, а все следующие за ним всё равно описаны."""
    names = [r.name for r in scan_folder(photo_dir).records]
    assert names.index("broken_header.jpg") < names.index("scan.tiff")
    assert names == list(IMAGE_NAMES)


def test_scan_does_not_touch_source(photo_dir: Path):
    before = folder_snapshot(photo_dir)
    scan_folder(photo_dir)
    assert folder_snapshot(photo_dir) == before
    assert sorted(p.name for p in photo_dir.iterdir()) == sorted(before)


def test_progress_is_reported_for_every_file(photo_dir: Path):
    calls: list[tuple[int, int, str]] = []
    scan_folder(photo_dir, progress=lambda done, total, name: calls.append((done, total, name)))

    assert [done for done, _, _ in calls] == list(range(1, len(IMAGE_NAMES) + 1))
    assert {total for _, total, _ in calls} == {len(IMAGE_NAMES)}
    assert [name for _, _, name in calls] == list(IMAGE_NAMES)


def test_empty_folder_is_empty_result(tmp_path: Path):
    result = scan_folder(tmp_path)
    assert result.total == 0 and result.records == []


def test_missing_folder_raises_clear_error(tmp_path: Path):
    with pytest.raises(FolderError, match="Папка не найдена"):
        scan_folder(tmp_path / "нет")


def test_recursive_scan_uses_relative_names(photo_dir: Path):
    nested = photo_dir / "2025" / "март"
    nested.mkdir(parents=True)
    normal_image().save(nested / "inner.png")

    assert "2025/март/inner.png" not in by_name(scan_folder(photo_dir))
    assert by_name(scan_folder(photo_dir, recursive=True))["2025/март/inner.png"].ok


# --- целые файлы -------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "image_format", "extension"),
    [
        ("normal.jpg", "JPEG", ".jpg"),
        ("normal_copy.JPEG", "JPEG", ".JPEG"),
        ("picture.png", "PNG", ".png"),
        ("scan.tiff", "TIFF", ".tiff"),
    ],
)
def test_formats_and_resolution(photo_dir: Path, name: str, image_format: str, extension: str):
    record = scan_file(photo_dir / name, photo_dir)

    assert record.ok and record.error is None
    assert record.image_format == image_format
    assert record.extension == extension  # расширение сохраняем как в файле
    assert (record.width, record.height) == (640, 480)
    assert record.resolution == "640×480"
    assert record.size_bytes == (photo_dir / name).stat().st_size


def test_sha256_matches_content_and_finds_duplicates(photo_dir: Path):
    records = by_name(scan_folder(photo_dir))
    expected = hashlib.sha256((photo_dir / "normal.jpg").read_bytes()).hexdigest()

    assert records["normal.jpg"].sha256 == expected
    assert records["normal_copy.JPEG"].sha256 == expected
    assert records["picture.png"].sha256 != expected


def test_wrong_extension_reports_real_format(tmp_path: Path):
    """PNG с расширением .jpg: открывается, формат показываем настоящий."""
    normal_image().save(tmp_path / "really_png.jpg", format="PNG")
    record = scan_file(tmp_path / "really_png.jpg")

    assert record.ok
    assert record.image_format == "PNG"
    assert record.extension == ".jpg"


def test_cyrillic_and_spaces_in_names(tmp_path: Path):
    folder = tmp_path / "Фото архив 2025"
    folder.mkdir()
    normal_image().save(folder / "Парад на площади (1).jpg")

    result = scan_folder(folder)
    assert result.readable[0].name == "Парад на площади (1).jpg"


def test_thumbnail_is_small_jpeg(photo_dir: Path):
    record = scan_file(photo_dir / "scan.tiff", photo_dir)
    with Image.open(io.BytesIO(record.thumbnail_jpeg)) as thumb:
        assert thumb.format == "JPEG"
        assert max(thumb.size) == THUMBNAIL_MAX_SIDE


def test_thumbnails_can_be_switched_off(photo_dir: Path):
    assert scan_file(photo_dir / "normal.jpg", thumbnails=False).thumbnail_jpeg is None


def test_16bit_tiff_scan_is_readable_and_not_white(tmp_path: Path):
    """16-битный скан: значения 0-4000 из 65535. Наивная конвертация дала бы чёрное или белое."""
    ramp = np.tile(np.linspace(0, 4000, 320, dtype=np.uint16), (200, 1))
    Image.fromarray(ramp).save(tmp_path / "scan16.tif")

    record = scan_file(tmp_path / "scan16.tif")
    assert record.ok and record.image_format == "TIFF"

    with Image.open(tmp_path / "scan16.tif") as image:
        gray = np.asarray(to_rgb8(image).convert("L"), dtype=np.float64)
    assert gray.min() < 10 and gray.max() > 245
    assert 100 < gray.mean() < 155


def test_transparent_png_is_flattened_on_white(tmp_path: Path):
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(tmp_path / "empty.png")
    with Image.open(tmp_path / "empty.png") as image:
        assert to_rgb8(image).getpixel((10, 10)) == (255, 255, 255)


# --- битые файлы -------------------------------------------------------------


def test_zeroed_header_explains_reason(photo_dir: Path):
    record = scan_file(photo_dir / "broken_header.jpg", photo_dir)

    assert not record.ok
    assert "нет заголовка изображения" in record.error
    assert "4096" in record.error
    assert record.sha256  # хеш нужен, чтобы найти одинаковые битые файлы
    assert record.width is None and record.thumbnail_jpeg is None


def test_tiny_file_explains_reason(photo_dir: Path):
    record = scan_file(photo_dir / "tiny.jpg", photo_dir)

    assert not record.ok
    assert "слишком мал" in record.error and "2 байта" in record.error


def test_empty_file_explains_reason(tmp_path: Path):
    (tmp_path / "empty.png").write_bytes(b"")
    record = scan_file(tmp_path / "empty.png")

    assert not record.ok
    assert record.error == "Файл пустой (0 байт)."
    assert record.size_bytes == 0


def test_truncated_file_is_caught_by_full_decode(tmp_path: Path):
    """Заголовок цел, данные обрезаны: verify() это пропускает, load() ловит."""
    normal_image().save(tmp_path / "full.jpg", quality=92)
    data = (tmp_path / "full.jpg").read_bytes()
    (tmp_path / "cut.jpg").write_bytes(data[: len(data) // 2])

    with Image.open(tmp_path / "cut.jpg") as image:
        image.verify()  # не падает: поэтому в описи нужен load()

    record = scan_file(tmp_path / "cut.jpg")
    assert not record.ok
    assert "не декодируется" in record.error
    assert record.width is None


def test_text_file_with_image_extension(tmp_path: Path):
    (tmp_path / "report.jpg").write_text("это не картинка, а текст " * 20, encoding="utf-8")
    record = scan_file(tmp_path / "report.jpg")

    assert not record.ok
    assert "формат не распознан" in record.error


def test_file_that_disappeared_is_error_not_crash(tmp_path: Path):
    record = scan_file(tmp_path / "gone.jpg")
    assert not record.ok
    assert record.error.startswith("Файл недоступен")


def test_oversized_image_is_error_not_crash(tmp_path: Path, monkeypatch):
    normal_image().save(tmp_path / "huge.png")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)

    record = scan_file(tmp_path / "huge.png")
    assert not record.ok
    assert "слишком большое" in record.error


def test_error_messages_have_no_traceback(photo_dir: Path):
    for record in scan_folder(photo_dir).errors:
        assert "Traceback" not in record.error
        assert "Error" not in record.error
        assert record.error.endswith(".")


def test_unexpected_decoder_failure_is_contained(photo_dir: Path, monkeypatch):
    """Даже если превью или EXIF падают неожиданным образом, снимок остаётся в описи."""

    def explode(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(scan_module, "_make_thumbnail", explode)
    record = scan_file(photo_dir / "normal.jpg")
    assert record.ok and record.thumbnail_jpeg is None


# --- EXIF и дата -------------------------------------------------------------


def test_photo_without_exif(photo_dir: Path):
    record = scan_file(photo_dir / "normal.jpg")
    assert record.ok
    assert not record.has_exif
    assert record.taken_at is None and record.date_source is None
    assert record.camera is None and record.author is None


def test_exif_date_camera_author(tmp_path: Path):
    path = save_with_exif(
        tmp_path / "full.jpg",
        original="2024:05:09 10:30:15",
        modified="2025:01:01 00:00:00",
        make="Canon",
        model="Canon EOS 5D Mark IV",
        artist="Ivanov I.",
    )
    record = scan_file(path)

    assert record.has_exif
    assert record.taken_at == datetime(2024, 5, 9, 10, 30, 15)
    assert record.date_source == "EXIF DateTimeOriginal"  # съёмка важнее даты правки
    assert record.camera == "Canon EOS 5D Mark IV"  # производитель не дублируется
    assert record.author == "Ivanov I."


@pytest.mark.parametrize("encoding", ["utf-8", "cp1251"])
@pytest.mark.parametrize("author", ["Иванов И. И.", "Әлия Нұрғалиқызы"])
def test_cyrillic_author_is_restored(tmp_path: Path, encoding: str, author: str):
    """EXIF формально ASCII, но автора пишут в UTF-8 или Windows-1251. Кракозябры недопустимы."""
    try:
        raw = author.encode(encoding)
    except UnicodeEncodeError:
        pytest.skip("казахские буквы не помещаются в Windows-1251")
    record = scan_file(save_with_exif(tmp_path / "a.jpg", artist=raw))
    assert record.author == author


def test_exif_original_date_without_datetime(tmp_path: Path):
    """Случай из датасета: есть только DateTimeOriginal, тега DateTime нет."""
    record = scan_file(save_with_exif(tmp_path / "a.jpg", original="2019:12:31 23:59:59"))
    assert record.taken_at == datetime(2019, 12, 31, 23, 59, 59)
    assert record.date_source == "EXIF DateTimeOriginal"


def test_exif_falls_back_to_datetime(tmp_path: Path):
    record = scan_file(save_with_exif(tmp_path / "a.jpg", modified="2021:03:04 05:06:07"))
    assert record.taken_at == datetime(2021, 3, 4, 5, 6, 7)
    assert record.date_source == "EXIF DateTime"


@pytest.mark.parametrize("bad", ["0000:00:00 00:00:00", "    :  :     :  :  ", "не дата", ""])
def test_invalid_exif_date_is_ignored(tmp_path: Path, bad: str):
    record = scan_file(save_with_exif(tmp_path / "a.jpg", original=bad, make="Nikon"))
    assert record.ok and record.has_exif
    assert record.taken_at is None and record.date_source is None


def test_camera_from_make_and_model(tmp_path: Path):
    record = scan_file(save_with_exif(tmp_path / "a.jpg", make="NIKON CORPORATION", model="D750"))
    assert record.camera == "NIKON CORPORATION D750"


def test_author_falls_back_to_copyright(tmp_path: Path):
    record = scan_file(save_with_exif(tmp_path / "a.jpg", copyright_="Presidential Archive"))
    assert record.author == "Presidential Archive"


def test_exif_in_tiff(tmp_path: Path):
    # Pillow при сохранении TIFF не пишет вложенный Exif IFD (DateTimeOriginal,
    # тег 0x8769) — только основные теги верхнего уровня, поэтому тут DateTime.
    record = scan_file(save_with_exif(tmp_path / "a.tiff", modified="2020:02:29 12:00:00"))
    assert record.ok and record.image_format == "TIFF"
    assert record.taken_at == datetime(2020, 2, 29, 12, 0, 0)
    assert record.date_source == "EXIF DateTime"


def test_date_from_filename_when_no_exif(tmp_path: Path):
    normal_image().save(tmp_path / "IMG_20250314_101500.jpg")
    record = scan_file(tmp_path / "IMG_20250314_101500.jpg")

    assert record.taken_at == datetime(2025, 3, 14, 10, 15, 0)
    assert record.date_source == DATE_SOURCE_FILENAME


def test_exif_date_wins_over_filename(tmp_path: Path):
    path = save_with_exif(tmp_path / "2025-03-14 отчёт.jpg", original="2001:01:01 01:01:01")
    record = scan_file(path)
    assert record.taken_at.year == 2001
    assert record.date_source == "EXIF DateTimeOriginal"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("2025-03-14.jpg", datetime(2025, 3, 14)),
        ("20250314.jpg", datetime(2025, 3, 14)),
        ("фото_2025.03.14_парад.png", datetime(2025, 3, 14)),
        ("IMG_20250314_101500.jpg", datetime(2025, 3, 14, 10, 15, 0)),
        ("20250314101500.tif", datetime(2025, 3, 14, 10, 15, 0)),
        ("PXL 1999-12-31 23-59-58.jpg", datetime(1999, 12, 31, 23, 59, 58)),
        # Ниже даты нет: случайные имена не должны превращаться в выдуманную дату.
        ("IMG_1F22A63E2AA5.jpg", None),
        ("IMG_202503141234.jpg", None),  # 12 цифр подряд, как hex-имена датасета
        ("IMG_20250314AB.jpg", None),
        ("F708_OP1_D25_001.jpg", None),
        ("2025-02-31.jpg", None),  # 31 февраля
        ("2025-13-01.jpg", None),
        ("18991231.jpg", None),
        ("photo.jpg", None),
    ],
)
def test_date_from_filename(name: str, expected: datetime | None):
    assert date_from_filename(name) == expected


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 байт"),
        (1, "1 байт"),
        (2, "2 байта"),
        (5, "5 байт"),
        (11, "11 байт"),
        (22, "22 байта"),
        (4096, "4 КБ"),
        (1_153_434, "1,1 МБ"),
    ],
)
def test_format_size(size: int, text: str):
    assert format_size(size) == text


# --- датасет организаторов ---------------------------------------------------


@pytest.fixture(scope="module")
def dataset_result():
    before = folder_snapshot(DATASET_DIR)
    result = scan_folder(DATASET_DIR)
    assert folder_snapshot(DATASET_DIR) == before, "тестовая коллекция только на чтение"
    return result


@pytest.fixture(scope="module")
def expected() -> dict:
    return json.loads((DATASET_DIR / "expected.json").read_text(encoding="utf-8"))


def test_dataset_totals(dataset_result, expected: dict):
    assert dataset_result.total == expected["total_files"]
    assert len(dataset_result.readable) == expected["readable"]
    assert sorted(r.name for r in dataset_result.errors) == sorted(expected["broken"])


def test_dataset_every_error_has_reason(dataset_result):
    for record in dataset_result.errors:
        assert record.error and record.error.startswith("Файл")
        assert record.sha256


def test_dataset_exif_dates(dataset_result, expected: dict):
    with_exif_date = [r for r in dataset_result.readable if (r.date_source or "").startswith("EXIF")]
    assert len(with_exif_date) == expected["with_exif_date"]
    # Имена датасета случайные (IMG_<hex>): дата из имени не должна появиться ни у одного.
    assert not [r for r in dataset_result.records if r.date_source == DATE_SOURCE_FILENAME]


def test_dataset_duplicates_share_hash(dataset_result, expected: dict):
    records = by_name(dataset_result)
    groups = expected["exact_duplicate_groups"]
    for group in groups["readable"] + groups["broken"]:
        assert len({records[name].sha256 for name in group}) == 1


def test_dataset_readable_have_thumbnails_and_resolution(dataset_result):
    for record in dataset_result.readable:
        assert record.width and record.height
        assert record.thumbnail_jpeg


# --- копия для метрик качества (norm_gray) -----------------------------------


def test_norm_gray_is_small_grayscale_uint8(tmp_path: Path):
    from archiveprep.config import ANALYSIS_MAX_SIDE

    Image.new("RGB", (3000, 1500), (120, 30, 200)).save(tmp_path / "big.jpg")
    record = scan_file(tmp_path / "big.jpg")
    gray = record.norm_gray
    assert gray is not None and gray.dtype == np.uint8 and gray.ndim == 2
    assert max(gray.shape) == ANALYSIS_MAX_SIDE
    assert gray.shape == (ANALYSIS_MAX_SIDE // 2, ANALYSIS_MAX_SIDE)


def test_norm_gray_does_not_upscale_small_images(tmp_path: Path):
    Image.new("L", (300, 200), 90).save(tmp_path / "small.png")
    gray = scan_file(tmp_path / "small.png").norm_gray
    assert gray.shape == (200, 300)
    assert int(gray.mean()) == 90


def test_norm_gray_for_16bit_tiff_keeps_range(tmp_path: Path):
    data = np.tile(np.linspace(0, 65535, 256, dtype=np.uint16), (64, 1))
    Image.fromarray(data).save(tmp_path / "scan16.tiff")
    gray = scan_file(tmp_path / "scan16.tiff").norm_gray
    assert gray.min() == 0 and gray.max() == 255


def test_norm_gray_absent_for_broken_and_when_disabled(photo_dir: Path):
    assert scan_file(photo_dir / "broken_header.jpg").norm_gray is None
    assert scan_file(photo_dir / "normal.jpg", analysis=False).norm_gray is None
    assert scan_file(photo_dir / "normal.jpg").norm_gray is not None


def test_dataset_readable_have_norm_gray(dataset_result):
    from archiveprep.config import ANALYSIS_MAX_SIDE

    for record in dataset_result.readable:
        assert record.norm_gray is not None
        assert max(record.norm_gray.shape) <= ANALYSIS_MAX_SIDE
