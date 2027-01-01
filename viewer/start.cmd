@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist "dist\index.html" (
    echo Building Road Structure Atlas for the first time...
    call npm.cmd ci --no-audit --no-fund
    if errorlevel 1 goto failed
    call npm.cmd run build
    if errorlevel 1 goto failed
)
set "openflag=--open"
if /i "%~1"=="--no-open" set "openflag="
if exist "..\.venv\Scripts\python.exe" (
    "..\.venv\Scripts\python.exe" -B serve.py %openflag%
) else (
    uv run --project .. --locked python serve.py %openflag%
)
if errorlevel 1 goto failed
exit /b 0
:failed
echo Could not start the map. See viewer\README.md.
pause
exit /b 1
