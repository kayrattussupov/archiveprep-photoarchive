@echo off
rem ArchivePrep: создаёт окружение, ставит зависимости и открывает интерфейс.
rem Папку окружения можно вынести: set ARCHIVEPREP_VENV=C:\venvs\archiveprep
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"

if "%ARCHIVEPREP_VENV%"=="" set "ARCHIVEPREP_VENV=%~dp0.venv"
set "VENV_PY=%ARCHIVEPREP_VENV%\Scripts\python.exe"

if exist "%VENV_PY%" goto install

where python >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Python не найден. Установите Python 3.10 или новее: https://www.python.org/downloads/
    echo При установке отметьте галочку "Add python.exe to PATH" и запустите run.bat снова.
    goto fail
)

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo [ОШИБКА] Нужен Python 3.10 или новее. Сейчас установлен:
    python --version
    goto fail
)

echo [1/3] Создаю окружение: %ARCHIVEPREP_VENV%
python -m venv "%ARCHIVEPREP_VENV%"
if errorlevel 1 (
    echo [ОШИБКА] Не удалось создать окружение в "%ARCHIVEPREP_VENV%".
    goto fail
)

:install
echo [2/3] Проверяю зависимости (первый запуск занимает 1-3 минуты, нужен интернет)
"%VENV_PY%" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo [ОШИБКА] Не удалось установить зависимости. Проверьте интернет и запустите run.bat снова.
    goto fail
)

echo [3/3] Запускаю ArchivePrep: http://localhost:8501
echo Чтобы остановить, нажмите Ctrl+C в этом окне.
"%VENV_PY%" -m streamlit run app.py
endlocal
exit /b %errorlevel%

:fail
endlocal
pause
exit /b 1
