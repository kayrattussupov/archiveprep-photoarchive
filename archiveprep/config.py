"""Форматы, пороги и имена: все настраиваемые числа проекта в одном месте.

Пороги качества здесь начальные (гипотеза из `docs/spec.md`, раздел 9).
Их калибруют на датасете, поэтому код берёт значения только отсюда.
"""

from __future__ import annotations

from dataclasses import dataclass

# Расширения, которые считаем фотодокументами (сравнение без учёта регистра).
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".tif", ".tiff")

# Метрики считаем на уменьшенной копии, чтобы они не зависели от разрешения.
ANALYSIS_MAX_SIDE = 1024

# Размер блока при потоковом подсчёте SHA-256.
HASH_CHUNK_BYTES = 1024 * 1024

# Сколько первых байт смотрим, чтобы объяснить, почему файл не открылся.
HEADER_CHECK_BYTES = 4096

# Превью для таблиц интерфейса: длинная сторона в пикселях и качество JPEG.
THUMBNAIL_MAX_SIDE = 240
THUMBNAIL_JPEG_QUALITY = 75

# Выходная папка каждый раз новая: ArchivePrep_ГГГГ-ММ-ДД_ЧЧ-ММ-СС.
OUTPUT_DIR_PREFIX = "ArchivePrep_"
OUTPUT_DIR_TIME_FORMAT = "%Y-%m-%d_%H-%M-%S"

# Категории результата проверки качества.
CATEGORY_OK = "без замечаний"
CATEGORY_REVIEW = "требует проверки"
CATEGORY_DEFECT = "есть признаки недостатков"
CATEGORIES: tuple[str, ...] = (CATEGORY_OK, CATEGORY_REVIEW, CATEGORY_DEFECT)

ADVISORY_NOTE = (
    "Результат проверки рекомендательный и не определяет архивную ценность снимка. "
    "Финальное решение принимает специалист."
)


@dataclass(frozen=True)
class QualityThresholds:
    """Пороги технического качества. Яркость в шкале 0-255."""

    # Средняя яркость ниже порога: недостаточная яркость.
    dark_mean: float = 60.0
    # Средняя яркость выше порога: чрезмерная яркость.
    bright_mean: float = 200.0
    # Яркость пикселя, начиная с которой он считается пересвеченным.
    overexposed_pixel: int = 250
    # Доля пересвеченных пикселей выше порога: засветка.
    overexposed_share: float = 0.25
    # Дисперсия лапласиана ниже порога: сильное размытие.
    blur_strong: float = 40.0
    # Дисперсия лапласиана ниже порога: недостаточная резкость.
    blur_soft: float = 100.0
    # Стандартное отклонение яркости ниже порога: почти однотонное изображение.
    flat_std: float = 20.0
    # Энтропия гистограммы яркости (бит) ниже порога: нет выраженных деталей.
    low_detail_entropy: float = 4.0
    # Доля высоты кадра, залитая снизу одним цветом, начиная с которой
    # подозреваем утрату изображения (обрезанный файл дорисован серым).
    partial_loss_share: float = 0.10


DEFAULT_THRESHOLDS = QualityThresholds()

# Строка снизу считается частью однотонной заливки, если её разброс яркости
# и отличие от самой нижней строки меньше этого значения (шкала 0-255).
PARTIAL_LOSS_ROW_TOLERANCE = 2.0
# Заливка почти на весь кадр — это однотонный снимок, его ловит flat_std.
PARTIAL_LOSS_MAX_SHARE = 0.95

# --- Отбор и экспорт ---

# Сколько последних операций отбора можно отменить.
UNDO_DEPTH = 50

# Размер блока при копировании файла в выходную папку.
COPY_CHUNK_BYTES = 1024 * 1024

# Имена служебных файлов в выходной папке.
DECISIONS_LOG_NAME = "decisions_log.csv"

# Колонки журнала решений: когда / кто (источник) / что.
DECISIONS_LOG_COLUMNS: tuple[str, ...] = (
    "Время",
    "Источник",
    "Операция",
    "Файл",
    "Было",
    "Стало",
)

# Подписи решений и источников в реестре и журнале.
DECISION_LABELS: dict[str, str] = {
    "selected": "отобран",
    "excluded": "исключён",
    "undecided": "не решено",
}
SOURCE_LABELS: dict[str, str] = {
    "manual": "вручную",
    "bulk": "массовая операция",
    "duplicate": "выбор в группе дубликатов",
    "similar": "выбор среди похожих",
    "undo": "отмена",
}

# Сообщения экспорта, которые видит пользователь.
MSG_OUT_INSIDE_SOURCE = (
    "Выходная папка «{out}» лежит внутри исходной «{source}». "
    "Выберите папку вне исходной: оригиналы и копии не должны смешиваться."
)
MSG_OUT_DIR_FAILED = "Не удалось создать выходную папку «{out}»: {reason}"
MSG_OUT_DIR_EXISTS = "папка с таким именем уже существует"
MSG_COPY_EXISTS = "файл «{name}» уже есть в выходной папке, перезапись запрещена"
MSG_COPY_FAILED = "не удалось скопировать: {reason}"
MSG_COPY_MISMATCH = "SHA-256 копии не совпал с оригиналом"
MSG_UNDO_LABEL = "Отмена: {label}"
MSG_DUPLICATE_OF = "идентичен {names}"
ERRORS_DUPLICATE_COLUMN = "Совпадение по SHA-256"
ERRORS_INTACT_COLUMN = "Целая копия"

# Визуально похожие (core/similar.py): перцептивный хеш 64 бита, расстояние Хэмминга.
SIMILAR_MAX_DISTANCE = 8          # не больше — считаем снимки похожими
SIMILAR_MAX_DISTANCE_LIMIT = 20   # верхняя граница ползунка в интерфейсе
SIMILAR_MIN_STD = 3.0             # почти однотонные кадры в сравнении не участвуют
SIMILAR_REASON_QUALITY = "лучше качество проверки: «{category}»"
SIMILAR_REASON_RESOLUTION = "при том же качестве больше разрешение {resolution}"
SIMILAR_REASON_SIZE = "при том же разрешении больше файл ({size})"
SIMILAR_REASON_FIRST = "кадры равноценны, предложен первый по имени"
SIMILAR_NOTE_RECOMMENDED = "похож на: {names}; рекомендован как лучший"
SIMILAR_NOTE_OTHER = "похож на {name}"

# Визуально похожие (core/similar.py): перцептивный хеш 64 бита, расстояние Хэмминга.
SIMILAR_MAX_DISTANCE = 8          # не больше — считаем снимки похожими
SIMILAR_MAX_DISTANCE_LIMIT = 20   # верхняя граница ползунка в интерфейсе
SIMILAR_MIN_STD = 3.0             # почти однотонные кадры в сравнении не участвуют
SIMILAR_REASON_QUALITY = "лучше качество проверки: «{category}»"
SIMILAR_REASON_RESOLUTION = "при том же качестве больше разрешение {resolution}"
SIMILAR_REASON_SIZE = "при том же разрешении больше файл ({size})"
SIMILAR_REASON_FIRST = "кадры равноценны, предложен первый по имени"
SIMILAR_NOTE_RECOMMENDED = "похож на: {names}; рекомендован как лучший"
SIMILAR_NOTE_OTHER = "похож на {name}"

# Дубликаты (core/duplicates.py): объяснение выбора и пометки в описи.
DUP_REASON_RESOLUTION = "больше разрешение {resolution}"
DUP_REASON_SIZE = "при том же разрешении больше файл ({size})"
DUP_REASON_IDENTICAL = "копии идентичны, предложен первый по имени"
DUP_NOTE_RECOMMENDED = "дубликат, рекомендован к сохранению; копии: {names}"
DUP_NOTE_COPY = "дубликат файла {name}"
DUP_NOTE_BROKEN = "повреждён; содержимое идентично: {names}"
DUP_NOTE_BROKEN_BASE = "повреждён"
DUP_NOTE_INTACT = "целая копия: {names}"
# Целая копия битого файла: уцелевшие байты битого файла (без нулей в начале и конце)
# целиком встречаются в читаемом файле. Меньше этого — совпадение ничего не доказывает.
INTACT_COPY_MIN_BYTES = 1024

# Алиасы для export.py (разные сессии использовали разные имена)
MSG_EXPORT_OUT_INSIDE = "Выходная папка не может находиться внутри исходной."
MSG_EXPORT_NOT_WRITABLE = "Нет прав на запись в папку {path}: {error}"
MSG_EXPORT_HAS_CONFLICTS = "Есть конфликты имён: несколько файлов получат одинаковое имя."
MSG_EXPORT_NAME_TAKEN = MSG_COPY_EXISTS
MSG_EXPORT_HASH_MISMATCH = MSG_COPY_MISMATCH
MSG_EXPORT_COPY_FAILED = MSG_COPY_FAILED
MSG_EXPORT_NO_SPACE = "Недостаточно места: нужно {need}, доступно {free}."

# --- Переименование (core/rename.py) -----------------------------------------

DEFAULT_TEMPLATE = "ArchivePrep_{###}"
DEMO_TEMPLATE = "F708_OP1_D25_{###}"
# Длина имени без пути: запас до лимита пути Windows.
MAX_NAME_LENGTH = 200

MSG_TEMPLATE_EMPTY = "Шаблон пустой. Пример: F708_OP1_D25_{###}."
MSG_TEMPLATE_NO_PLACEHOLDER = (
    "Шаблон должен содержать {###} или {n} — место для порядкового номера."
)
MSG_TEMPLATE_MANY_PLACEHOLDERS = "В шаблоне больше одного места для номера — оставьте одно."
MSG_TEMPLATE_FORBIDDEN_CHAR = "Символ «{char}» нельзя использовать в имени файла. Уберите его из шаблона."
MSG_TEMPLATE_CONTROL_CHAR = "В шаблоне есть невидимый управляющий символ (код {code}). Наберите шаблон заново."
MSG_TEMPLATE_TRAILING = (
    "Имя не может заканчиваться точкой или пробелом: Windows молча их отрежет, "
    "и имя перестанет совпадать с реестром."
)
MSG_TEMPLATE_RESERVED = "Имя «{name}» зарезервировано в Windows. Измените шаблон."
MSG_TEMPLATE_TOO_LONG = "Имя «{name}» длиннее {limit} символов. Сократите шаблон."
MSG_START_NEGATIVE = "Начальный номер не может быть отрицательным."
MSG_CONFLICT_EXISTING = "имя «{name}» уже занято в целевой папке"
MSG_CONFLICT_INTERNAL = "совпадает с новым именем снимка «{other}»"
MSG_WIDTH_EXPANDED = (
    "Номеров больше, чем вмещает шаблон: ширина нумерации увеличена до {width} знаков."
)


# --- Запуск без интерфейса (__main__.py) -------------------------------------

CLI_DESCRIPTION = "ArchivePrep: предархивная обработка фотодокументов без интерфейса."
CLI_HELP_FOLDER = "папка с фотографиями (только чтение)"
CLI_HELP_OUT = "корень для выходных папок (по умолчанию ./output)"
CLI_HELP_TEMPLATE = "шаблон имени, {###} или {n} — номер (по умолчанию " + DEFAULT_TEMPLATE + ")"
CLI_HELP_START = "начальный номер (по умолчанию 1)"
CLI_HELP_SELECT = "категории для автоотбора через запятую: ok,review,defect (по умолчанию ok,review)"
CLI_HELP_DRY_RUN = "только анализ и предпросмотр имён: ничего не копируется и не записывается"
CLI_HELP_RECURSIVE = "обходить вложенные папки"
CLI_HELP_QUIET = "без прогресса, только итог"
CLI_HELP_VERBOSE = "показать дату, камеру и автора по каждому файлу"
CLI_DEFAULT_OUT = "output"
CLI_DEFAULT_SELECT = "ok,review"
# Ключи --select -> категории качества.
CLI_SELECT_KEYS: dict[str, str] = {
    "ok": CATEGORY_OK,
    "review": CATEGORY_REVIEW,
    "defect": CATEGORY_DEFECT,
}
CLI_ERR_PREFIX = "Ошибка: "
CLI_ERR_NO_IMAGES = (
    "В папке нет изображений. Поддерживаются {formats}. "
    "Если файлы во вложенных папках, добавьте --recursive."
)
CLI_ERR_BAD_SELECT = "Неизвестная категория в --select: «{key}». Допустимо: {allowed}."
CLI_ERR_OUT_INSIDE_SOURCE = (
    "Выходная папка не может лежать внутри исходной: исходная папка только на чтение. "
    "Укажите другую в --out."
)
CLI_ERR_CONFLICTS = "Есть конфликты имён, копирование не начато:"
CLI_ERR_INTERNAL = "Внутренняя ошибка ArchivePrep. Пришлите разработчикам текст ниже."
CLI_PROGRESS_SCAN = "Опись: {done} из {total}: {name}"
CLI_PROGRESS_COPY = "Копирование: {done} из {total}: {name}"
CLI_FOUND = "Найдено фотодокументов: {total}"
CLI_READABLE = "  успешно обработано: {count}"
CLI_ERRORS = "  с ошибками: {count}"
CLI_SECONDS = "Опись заняла {seconds:.1f} с."
CLI_FILES_HEADER = "Файлы:"
CLI_ERRORS_HEADER = "Ошибки:"
CLI_DATE_UNKNOWN = "дата неизвестна"
CLI_QUALITY = "Качество: без замечаний {ok}, требует проверки {review}, есть недостатки {defect}"
CLI_DUPLICATES = "Дубликаты: групп {groups}, файлов в группах {files}"
CLI_SIMILAR = "Визуально похожие: групп {groups} (рекомендательно, автоматически не исключаются)"
CLI_SELECTED = "Отобрано: {selected}, исключено: {excluded}, не решено: {undecided}"
CLI_PREVIEW_HEADER = "Предпросмотр имён (первые {shown} из {total}):"
CLI_DRY_RUN_DONE = "Пробный прогон (--dry-run): ничего не скопировано и не записано."
CLI_NOTHING_SELECTED = "Ни один снимок не отобран — копировать нечего. Проверьте --select."
CLI_COPIED = "Скопировано: {copied}, сверено по SHA-256: {verified}"
CLI_OUT_DIR = "Выходная папка: {path}"
CLI_ARTIFACT = "  {name}: {path}"
CLI_PREVIEW_LIMIT = 10


# --- Интерфейс: вкладки Дубликаты, Отбор, Переименование, Итог (app.py) -------

UI_NEED_SCAN = "Сначала загрузите папку на вкладке «Загрузка»."

UI_SIM_TITLE = "Визуально похожие кадры"
UI_SIM_HELP = ("Это не точные копии, а похожие кадры (другой размер, пересжатие, лёгкая правка). "
               "Совпадение определяется по перцептивному хешу и носит рекомендательный характер.")
UI_SIM_SLIDER = "Порог похожести (расстояние Хэмминга, меньше — строже)"
UI_SIM_NONE = "Визуально похожих кадров при этом пороге не найдено."
UI_SIM_FOUND = "Найдено групп похожих: {count}."
UI_SIM_GROUP = "Похожие {number}: {count} файла(ов), макс. расстояние {distance}"
UI_SIM_RADIO = "Оставить кадр:"
UI_SIM_APPLY = "Применить выбор"
UI_SIM_APPLIED = "Выбор применён: «{name}» отобран, остальные исключены."
UI_SIM_TITLE = "Визуально похожие кадры"
UI_SIM_HELP = ("Это не точные копии, а похожие кадры (другой размер, пересжатие, лёгкая правка). "
               "Совпадение определяется по перцептивному хешу и носит рекомендательный характер.")
UI_SIM_SLIDER = "Порог похожести (расстояние Хэмминга, меньше — строже)"
UI_SIM_NONE = "Визуально похожих кадров при этом пороге не найдено."
UI_SIM_FOUND = "Найдено групп похожих: {count}."
UI_SIM_GROUP = "Похожие {number}: {count} файла(ов), макс. расстояние {distance}"
UI_SIM_RADIO = "Оставить кадр:"
UI_SIM_APPLY = "Применить выбор"
UI_SIM_APPLIED = "Выбор применён: «{name}» отобран, остальные исключены."
UI_DUP_NONE = "Точных дублей не обнаружено."
UI_DUP_FOUND = "Найдено групп дублей: {count}. Сравните экземпляры и выберите, какой оставить."
UI_DUP_GROUP = "Группа {number}: {count} файла(ов), SHA-256 {sha}…"
UI_DUP_RECOMMENDED_BADGE = "✓ Рекомендован"
UI_DUP_RADIO = "Оставить экземпляр:"
UI_DUP_REASON = "Рекомендован, потому что: {reason}"
UI_DUP_APPLY = "Применить выбор"
UI_DUP_APPLIED = "Выбор применён: «{name}» отобран, остальные исключены."
UI_DUP_STATE = "Сейчас: {state}"
UI_DUP_NO_DELETE = "Файлы не удаляются: исключённый экземпляр просто не попадёт в копии."

UI_DECISION_LABELS: dict[str, str] = {
    "selected": "✅ отобран",
    "excluded": "❌ исключён",
    "undecided": "❓ не решено",
}
UI_SEL_COUNTERS = "✅ **Отобрано:** {selected} · ❌ **Исключено:** {excluded} · ❓ **Не решено:** {undecided}"
UI_SEL_BULK_OK = "✅ Отобрать все без замечаний"
UI_SEL_BULK_DEFECT = "❌ Исключить все с недостатками"
UI_SEL_BULK_DONE = "Затронуто файлов: {count}."
UI_SEL_BULK_NOTHING = "Ничего не изменилось: по этим снимкам решение уже принято."
UI_SEL_BULK_HELP = (
    "Затрагивает только снимки без решения. Уже принятые решения, "
    "в том числе выбор в группе дублей, не отменяются — для этого есть "
    "кнопки у строки и «Отменить»."
)
UI_SEL_UNDO = "↩️ Отменить"
UI_SEL_UNDO_WITH_LABEL = "↩️ Отменить: {label}"
UI_SEL_UNDONE = "Отменено: {label}"
UI_SEL_FILTER = "Показать"
UI_SEL_FILTER_ALL = "все"
UI_SEL_HEADER = "Поштучный отбор"
UI_SEL_SELECT = "Отобрать"
UI_SEL_EXCLUDE = "Исключить"
UI_SEL_RESET = "Сбросить решение"
UI_SEL_PAGE = "Страница"
UI_SEL_PAGE_SIZE = 50

UI_REN_SELECTED = "Отобрано файлов для копирования: **{count}**"
UI_REN_NOTHING = "Ни один файл не отобран. Перейдите на вкладку «Отбор»."
UI_REN_TEMPLATE = "Шаблон имени"
UI_REN_TEMPLATE_HELP = "{###} — номер с нулями (ширина = числу #), {n} — номер без нулей. Расширение берётся из файла."
UI_REN_START = "Начальный номер"
UI_REN_OUT = "Корень выходной папки"
UI_REN_OUT_HELP = "Копии будут в новой подпапке ArchivePrep_ГГГГ-ММ-ДД_ЧЧ-ММ-СС."
UI_REN_PREVIEW = "Предпросмотр: старое имя → новое имя"
UI_REN_COL_OLD = "Исходное имя"
UI_REN_COL_NEW = "Новое имя"
UI_REN_COL_STATUS = "Проверка"
UI_REN_OK = "✓"
UI_REN_CONFLICTS = "Есть конфликты имён ({count}). Измените шаблон или начальный номер — копирование заблокировано."
UI_REN_CONFIRM = "Подтвердить: создать {count} копий"
UI_REN_COPYING = "Скопировано {done} из {total}: {name}"
UI_REN_CONFLICTS_AFTER = "В выходной папке обнаружились конфликты имён, копирование не начато."
UI_REN_DONE = "Скопировано {copied}, сверено по SHA-256: {verified}. Выходная папка: {path}"
UI_ERR_ACCESS = "Нет доступа к папке: {error}. Проверьте путь и права."
UI_ERR_UNEXPECTED = "Непредвиденная ошибка. Пришлите разработчикам этот текст: {error}"

UI_SUM_HEADER = "Статистика обработки"
UI_SUM_TOTAL = "Всего файлов"
UI_SUM_READABLE = "Обработано"
UI_SUM_ERRORS = "С ошибками"
UI_SUM_DUP_GROUPS = "Групп дублей"
UI_SUM_SIMILAR_GROUPS = "Групп похожих"
UI_SUM_OK = "🟢 Без замечаний"
UI_SUM_REVIEW = "🟡 Требует проверки"
UI_SUM_DEFECT = "🔴 Есть недостатки"
UI_SUM_SELECTED = "✅ Отобрано"
UI_SUM_EXCLUDED = "❌ Исключено"
UI_SUM_UNDECIDED = "❓ Не решено"
UI_SUM_OUT_DIR = "📁 Выходная папка: {path}"
UI_SUM_ALL_VERIFIED = "Все {count} копий сверены с оригиналами по SHA-256."
UI_SUM_PART_VERIFIED = "Сверено {verified} из {copied} копий. Несовпавшие отмечены в реестре."
UI_SUM_DOWNLOAD_XLSX = "⬇️ Скачать registry.xlsx"
UI_SUM_DOWNLOAD_CSV = "⬇️ Скачать registry.csv"
UI_SUM_DOWNLOAD_LOG = "⬇️ Журнал решений"
UI_SUM_DOWNLOAD_LOG_HELP = (
    "decisions_log.csv: когда, кем (вручную / массово / по дублям / отмена) "
    "и как менялось решение по каждому файлу."
)
UI_SUM_OPEN_FOLDER = "📂 Открыть папку"
UI_SUM_OPEN_FAILED = "Не удалось открыть папку автоматически. Путь: {path}"
UI_SUM_NO_EXPORT = "Копии и реестр ещё не созданы: перейдите на вкладку «Переименование»."

# --- Экспорт копий: новые константы (core/export.py) -------------------------

MSG_EXPORT_OUT_INSIDE = (
    "Выходная папка находится внутри исходной — выберите другую, "
    "иначе копии попадут в следующий анализ."
)
MSG_EXPORT_NOT_WRITABLE = "Нет прав на запись в папку «{path}»: {error}. Выберите другую папку."
MSG_EXPORT_HAS_CONFLICTS = "В плане переименования есть конфликты имён — копирование не начато."
MSG_EXPORT_NO_SPACE = "Недостаточно места: нужно {need}, свободно {free}."
MSG_EXPORT_NAME_TAKEN = "имя уже занято"
MSG_EXPORT_HASH_MISMATCH = "копия не совпала с оригиналом по SHA-256"
MSG_EXPORT_COPY_FAILED = "не удалось скопировать: {error}"
UI_REN_FAILED_HEADER = "Не скопированы ({count}):"
UI_REN_OUT_INSIDE = "Выходная папка не может лежать внутри исходной. Укажите другую."
CLI_FAILED_HEADER = "Не скопированы ({count}):"
UI_ERR_ACCESS = "Нет доступа к папке: {error}. Проверьте путь и права."
UI_ERR_UNEXPECTED = "Непредвиденная ошибка. Пришлите разработчикам этот текст: {error}"
