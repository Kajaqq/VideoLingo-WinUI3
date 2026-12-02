@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /D "%~dp0"

for /F "tokens=1,2 delims=#" %%A in ('"prompt #$H#$E# & echo on & for %%B in (1) do rem"') do set "ESC=%%B"
set "C_RESET=%ESC%[0m"
set "C_GREEN=%ESC%[32m"
set "C_YELLOW=%ESC%[33m"
set "C_RED=%ESC%[31m"
set "C_CYAN=%ESC%[36m"

if not exist "logs" mkdir "logs"
for /f %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "dt=%%I"
set "LOGFILE=logs\videolingo_%dt%.log"
set "CHECK_ONLY="
if /I "%~1"=="--check-only" set "CHECK_ONLY=1"

> "%LOGFILE%" echo [%DATE% %TIME%] VideoLingo starting...
echo %C_CYAN%Log file:%C_RESET% %LOGFILE%

rem Install uv into the user's executable directory so uv run works in new terminals.
where uv >nul 2>nul
if errorlevel 1 (
    if defined CHECK_ONLY goto uv_ready
    echo %C_YELLOW%Installing uv for this user...%C_RESET%
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; irm https://astral.sh/uv/install.ps1 | iex"
    if errorlevel 1 goto install_failed
)
:uv_ready
if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"

if defined CHECK_ONLY (
    where uv >nul 2>nul
    if errorlevel 1 (
        echo %C_RED%ERROR: uv is not installed. Run OneKeyStart.bat without --check-only first.%C_RESET%
        exit /b 1
    )
    uv run start.py --check
    exit /b !errorlevel!
)

where uv >nul 2>nul
if errorlevel 1 goto install_failed

rem start.py syncs the environment with uv (local speech recognition adds several GB), then starts the web UI.
echo %C_GREEN%Starting VideoLingo...%C_RESET%
uv run start.py 2>&1 | powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\streamlit-log.ps1"
goto end

:install_failed
echo %C_RED%Install/repair failed. Check the messages above and the log file.%C_RESET%
echo Double-click OneKeyStart.bat again to retry.
pause
exit /b 1

:end
pause
