# ArchivePrep — PhotoArchive (Archive Space case)

**Track:** Everyday · **Case:** Archive Space “PhotoArchive” · **Team:** Alem AI Hackathon · **Demo video:** [YouTube](https://youtu.be/GnTX4Jg-Wuw)

## 1. Who it is for and what problem it solves

**User:** a specialist at a government body or archive (reference customer — the Archive of the President of the Republic of Kazakhstan) who prepares digital photo documents for archival storage.

**Problem:** before handing photos over to the archive, the specialist manually reviews hundreds or thousands of images with random file names: checks quality, looks for duplicates, selects, renames files and compiles an inventory in Excel. This takes days, leads to missed duplicates and numbering errors, and risks damaging the originals.

**What we improve:** the tool processes 150 photo documents in about 15 seconds. All processing is local; source files are never modified.

## 2. What is implemented (by brief section)

**4.1 Upload and initial processing**
- ✅ Batch upload from a chosen folder (“Загрузка” / Upload tab)
- ✅ File count (total / processed / failed)
- ✅ Format, file size, resolution, megapixels; supported: `.jpg .jpeg .png .tif .tiff` (no BMP)
- ✅ SHA-256 of every file (streamed), full decode with `Image.load()`
- ✅ Original file names
- ✅ Previews (240 px JPEG)
- ✅ Files that cannot be processed — separate table with the reason: zeroed header, file too small, truncated / does not decode, empty
- ✅ Processing continues when a single file fails

**4.2 Technical quality analysis** (every defect is reported with the measured value and the threshold)
- ✅ Two levels per metric: a hard threshold gives “shows defects”, a soft one gives “needs review” (thresholds calibrated on the 150-photo dataset, see `spec/SPEC-core-quality.md`)
- ✅ Insufficient brightness (mean < 60; soft: < 85)
- ✅ Excessive brightness (mean > 200) / overexposure (> 25 % of pixels ≥ 250; soft: > 10 %)
- ✅ Heavy blur (Laplacian variance < 40) / insufficient sharpness (soft: < 100)
- ✅ Lack of visible detail (histogram entropy < 4.0 bits; soft: < 5.5)
- ✅ Near-uniform image (brightness standard deviation < 20; soft: < 30)
- ✅ Partial loss of the image: the bottom ≥ 10 % of the frame is filled with one colour (a truncated file padded with grey)
- ✅ Categories: “no issues” / “needs review” / “shows defects” — “Анализ” (Analysis) tab
- ✅ Note “results are advisory and do not determine archival value”
- ✅ Adjustable thresholds in the sidebar (all 12, hard and soft): categories are recomputed at once without rescanning, decisions already made are kept; “Сбросить пороги” restores the defaults

**4.3 Duplicates** — “Дубликаты” (Duplicates) tab
- ✅ Exact duplicates by content (SHA-256), regardless of file name
- ✅ Grouping with an explanation of why a copy is recommended
- ✅ Group view: previews and metadata (name, size, resolution), the recommended copy is marked with the reason
- ✅ User chooses which copy to keep (radio button + “Apply”)
- ✅ No automatic deletion; the choice is applied only by the user

**6. Bonus: visually similar photos** — second block of the “Дубликаты” tab (`archiveprep/core/similar.py`)
- ✅ 64-bit perceptual hash (pHash: 32×32 DCT, own numpy implementation, no new dependencies) and Hamming distance; catches other resolution, recompression, light brightness edits
- ✅ Groups shown separately from exact duplicates; one representative per exact group takes part, near-uniform frames are skipped
- ✅ Best frame recommended with a reason (check category → resolution → file size); user picks, “Применить выбор” selects it and excludes the rest, undo works
- ✅ Threshold slider (Hamming distance, default 8) recomputes groups instantly; nothing is excluded automatically (CLI only reports the count)
- ✅ Register column “Наличие дубликатов” and `summary.txt` mention similar photos

**4.4 Selection and organization** — “Отбор” (Selection) tab (`archiveprep/core/decisions.py`)
- ✅ View all readable photos with preview, category and defects
- ✅ Select / exclude / reset each photo
- ✅ Bulk actions: “Select all with no issues”, “Exclude all with defects”
- ✅ Undo the last operation as a whole (stack of 50 operations, bulk ones included)
- ✅ Decision log “when / how (manual, bulk, duplicates, undo) / what” — written to `decisions_log.csv` in the output folder, with a download button on the “Итог” (Summary) tab
- ✅ Filter by decision and category, with pagination
- ✅ Counters: selected / excluded / undecided

**4.5 Renaming by template** — “Переименование” (Renaming) tab
- ✅ Template with `{###}` (any number of `#`) and a configurable start number
- ✅ Sequential numbering that keeps the actual file extension
- ✅ Preview table “old → new” with collisions highlighted
- ✅ Duplicate-name protection (collisions → “Confirm” is disabled)
- ✅ User confirmation before any file is created

**Copying** (`archiveprep/core/export.py` — the only place where copies are created)
- ✅ Copies go to a new folder `ArchivePrep_YYYY-MM-DD_HH-MM-SS` outside the source folder
- ✅ Files are written in `'xb'` mode — an existing file is never overwritten
- ✅ Every copy is verified against the original by SHA-256
- ✅ Free disk space is checked before copying; an error on one file does not stop the rest

**4.6 Final register (XLSX and CSV)** — “Итог” (Summary) tab (`archiveprep/core/registry.py`)
- ✅ `registry.xlsx` (openpyxl, “Реестр” sheet, highlighted frozen header with autofilter, auto column width, numeric size) and `registry.csv` (UTF-8 with BOM, `;` separator — Russian-locale Excel opens it by double click with Cyrillic and columns intact)
- ✅ 17 columns in the brief’s order: No., original name, new name, authors, date taken, format, size, resolution
- ✅ Check result, defects, duplicate status, selection result
- ✅ SHA-256 of original and copy, “copy verified” flag, date source, relative path
- ✅ Broken files go to `errors.csv` with the reason and SHA-256 matches (the file is always written; header only when there are no errors)
- ✅ “Download XLSX”, “Download CSV” and “Decision log” buttons in the UI

**4.7 Statistics** — “Итог” (Summary) tab and `summary.txt` in the output folder
- ✅ Total files, processed, failed, duplicate groups
- ✅ No issues / needs review / shows defects
- ✅ Selected / excluded / undecided / renamed

**Interface:**
- ✅ Upload with progress bar · previews · analysis results · filtering and selection
- ✅ Naming template with preview · processing progress · statistics · register export

**CLI:**
- ✅ `python -m archiveprep <folder> --out <folder> [--template ...] [--start N] [--dry-run]`
- ✅ `--dry-run`: analysis only — the register, `summary.txt`, `errors.csv` and the decision log are written, no files are copied (“new name” stays empty)
- ✅ Auto-selection and duplicate choices are recorded in `decisions_log.csv`
- ✅ Full cycle in one command without the UI

## 3. Technologies and third-party components

Versions are pinned in [`requirements.txt`](requirements.txt).

| Component | Type | Version | Purpose | License / source |
|---|---|---|---|---|
| Python | language | 3.10+ | | PSF |
| Streamlit | library | 1.68.0 (1.65.0 on Python 3.10) | browser UI on localhost | Apache-2.0 |
| Pillow | library | 13.0.0 (12.3.0 on Python 3.10) | reading JPEG/PNG/TIFF, EXIF, previews | MIT-CMU |
| numpy | library | 2.5.5 (2.4.6 on Python 3.11, 2.2.6 on Python 3.10) | quality metrics (brightness, Laplacian, entropy) | BSD-3-Clause |
| openpyxl | library | 3.1.5 | XLSX register | MIT |
| pytest | library | 8.3.5 | 255 automated tests | MIT |
| Archive Space dataset (150 photos) | dataset | — | development and tests; [`tests/data/archive_space_150/`](tests/data/archive_space_150/) | provided by the Claude Code Build Day Astana organizers |
| Superpowers (obra/superpowers) | Claude Code skills (development tool, not part of the app) | 7.0.2 | brainstorming → plan → TDD → verification; `.claude/skills/` | MIT, github.com/obra/superpowers |

## 4. Installation and launch

Requirements: Python 3.10 or newer (https://www.python.org/downloads/); internet is needed only to install dependencies. Photos are processed fully locally.

**Windows — one command** (PowerShell needs the `.\` prefix; in cmd plain `run.bat` works):

```powershell
.\run.bat
```

**Linux / macOS — one command:**

```bash
./run.sh
```

The script creates a virtual environment `.venv`, installs dependencies from `requirements.txt` and opens the UI in the browser: http://localhost:8501.

If the project sits in a synced folder (Google Drive, OneDrive), keep the environment on a local disk: set the `ARCHIVEPREP_VENV` variable to the environment folder path before running the script.

Manually, without the script:

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # Linux / macOS
pip install -r requirements.txt
streamlit run app.py
```

Without the UI (CLI):

```bash
python -m archiveprep <folder> --out output --template "F708_OP1_D25_{###}" --start 1
```

## 5. How to verify the main scenario

1. Start the app (section 4).
2. **“Загрузка”** (Upload) tab: enter the path `tests/data/archive_space_150` (relative to the repository root the app is started from) → “Найти фотографии” (Find photos).
   - Expected: 150 files, 139 processed, 11 failed (broken/zeroed). One group of exact duplicates.
3. **“Анализ”** (Analysis) tab: review categories and defects. Every defect has a reason with a number.
4. **“Дубликаты”** (Duplicates) tab: one group of 2 files with a recommended copy. Click “Применить” (Apply) — the other copy becomes “Excluded”.
5. **“Отбор”** (Selection) tab: click “Select all with no issues”, then “Exclude all with defects”. Check the counters. Click “Undo” — the last operation is rolled back.
6. **“Переименование”** (Renaming) tab: enter the template `F708_OP1_D25_{###}`, start number 1, folder `output`. Review the preview table → click “Confirm”.
7. **“Итог”** (Summary) tab: download `registry.xlsx`, `registry.csv` and the decision log `decisions_log.csv` (it shows which operations produced the current selection). Check that `output/ArchivePrep_<date-time>/` contains the copies, the register, `summary.txt` and the log, and that the source files are unchanged.

Automated tests:

```bash
python -m pytest -q                   # in the activated .venv
python -m pytest -q -m "not dataset"  # without the organizers' dataset
```

Expected: all tests pass (1 skipped on Windows: Kazakh letters do not fit Windows-1251).

> **Note:** the 150-photo Archive Space dataset belongs to the Claude Code Build Day Astana organizers and is not included in this repository. Put the photos into `tests/data/archive_space_150/` to run the dataset-based tests and the scenario above; without them those tests are skipped.

Full list of expected dataset facts — [`tests/data/archive_space_150/expected.json`](tests/data/archive_space_150/expected.json).

## 6. How we used Claude Code

### 1. Data contract and architecture: `archiveprep/config.py` and `archiveprep/core/`

**What we asked:** using the `brainstorming` + `writing-plans` skills on Opus 5.5, design the data types for all 7 modules (`PhotoRecord`, `DuplicateGroup`, decisions, statistics, thresholds, etc.) so team members could work independently without conflicts.

**What the agent did:** defined the records and enums, all thresholds in one `QualityThresholds` dataclass, the 17 register columns and the Russian UI strings in `config.py`; wrote tests for them.

**What we corrected:** an error record came with an `index` field that is not in the spec — removed. The `norm_gray` field of `PhotoRecord` was added later in a separate commit so as not to break modules that were already done.

---

### 2. Guarding invariants in `core/export.py` and `core/scan.py`

**What we asked:** implement file copying (Aidana’s session, `task/issue3`).

**What the agent did:** wrote `copy_and_verify` and found two invariant violations in existing code: `shutil.copy2` silently overwrote existing files, and the output folder could end up inside the source folder. Fixed both — `'xb'` mode and `is_inside()` — and covered them with new tests.

**What we corrected:** when merging with `dev`, two versions of `duplicates.py` diverged. We kept the `dev` version and added the `members` and `group_id` fields and the `recommended` setter — the agent proposed a minimal patch without refactoring.

---

### 3. Diagnosing a test failure caused by a full disk

**What we asked:** run `pytest -q` after merging `task/issue3`.

**First run:** 21 failed and 38 errors (Streamlit would not import).

**What the agent did:** found the root cause — drive C: was 100 % full, so `pip install` could not create temporary files. It showed which folders to clean. After clearing old temporary folders pytest went green — 154 passed, 1 skipped — with no code changes.

Specification: [`spec/SPEC.md`](spec/SPEC.md) and the module specs in [`spec/`](spec/) (map: [`spec/capability-map.md`](spec/capability-map.md)).

## Limitations

- Visually similar photos are found by a perceptual hash of the whole frame: a heuristic that can group neighbouring shots of one scene or miss strongly cropped/rotated copies. Orientation is not normalised (EXIF rotation is ignored). The result is advisory.
- Quality metrics are heuristic (Laplacian, brightness, entropy, uniform fill at the bottom) and do not consider image meaning. A local glare spot on an otherwise normal frame is not detected. **The verdict is advisory: the final decision on every photo is made by the archivist**, the app never excludes, deletes or renames anything on its own.
- Input is a **local folder only**. Zip and other archives, network shares addressed by URL, and cloud storage are not supported — unpack the archive to a folder first.
- Only the selected folder is scanned; **subfolders are ignored** in the interface. Recursive traversal is available in the CLI only (`python -m archiveprep <folder> --recursive`).
- **No limit on photo size**, but processing slows down noticeably on very large scans (above roughly 50 MP): every file is decoded in full and hashed with SHA-256. Images above Pillow's safety limit (~179 MP) are not processed at all — they go to the error list with the reason “Изображение слишком большое для обработки”.
- Bulk actions (“Отобрать все без замечаний”, “Исключить все с недостатками”) only touch photos with **no decision yet**. A decision already made — by hand or by choosing a copy in a duplicate group — is never overridden; change it with the per-row buttons or “Отменить” (Undo). Pressing a bulk button again therefore reports that nothing changed.
- Only JPEG, PNG and TIFF are supported. HEIC, RAW (CR2, NEF, ARW) and other formats are not.
- Authors and camera are read from EXIF; most archival scans have no EXIF, so these fields stay empty.
- Exact duplicates are found by SHA-256; visually similar frames by a perceptual hash (advisory, see the first item).
- The interface is in Russian only. Kazakh (`kk`) is not implemented.
- AI image descriptions are not implemented.
