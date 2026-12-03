#!/usr/bin/env bash
# ArchivePrep: создаёт окружение, ставит зависимости и открывает интерфейс.
# Папку окружения можно вынести: ARCHIVEPREP_VENV=~/venvs/archiveprep ./run.sh
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUTF8=1

VENV="${ARCHIVEPREP_VENV:-.venv}"
VENV_PY="$VENV/bin/python"

if [ ! -x "$VENV_PY" ]; then
    PY="$(command -v python3 || command -v python || true)"
    if [ -z "$PY" ]; then
        echo "[ОШИБКА] Python не найден. Установите Python 3.10 или новее: https://www.python.org/downloads/" >&2
        exit 1
    fi
    if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
        echo "[ОШИБКА] Нужен Python 3.10 или новее. Сейчас установлен: $("$PY" --version 2>&1)" >&2
        exit 1
    fi
    echo "[1/3] Создаю окружение: $VENV"
    if ! "$PY" -m venv "$VENV"; then
        echo "[ОШИБКА] Не удалось создать окружение. В Debian/Ubuntu поставьте пакет python3-venv." >&2
        exit 1
    fi
fi

echo "[2/3] Проверяю зависимости (первый запуск занимает 1-3 минуты, нужен интернет)"
if ! "$VENV_PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt; then
    echo "[ОШИБКА] Не удалось установить зависимости. Проверьте интернет и запустите ./run.sh снова." >&2
    exit 1
fi

echo "[3/3] Запускаю ArchivePrep: http://localhost:8501"
echo "Чтобы остановить, нажмите Ctrl+C."
exec "$VENV_PY" -m streamlit run app.py
