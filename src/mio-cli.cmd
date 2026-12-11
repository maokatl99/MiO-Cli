@echo off
setlocal
set "CLI_DIR=%~dp0"
if not defined MIO_SOURCE_PATH set "MIO_SOURCE_PATH=%CLI_DIR%..\..\MIO-KITCHEN-SOURCE"
set "PY=%MIO_SOURCE_PATH%\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [mio-cli] Python venv not found: %PY%
    echo [mio-cli] Please create it: python -m venv "%MIO_SOURCE_PATH%\.venv" ^&^& "%PY%" -m pip install -r "%MIO_SOURCE_PATH%\requirements.txt"
    exit /b 2
)
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH=%CLI_DIR%"
"%PY%" -m mio_cli %*
exit /b %ERRORLEVEL%
