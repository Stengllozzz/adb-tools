@echo off
setlocal EnableExtensions EnableDelayedExpansion

:: ============================================================================
::  Install latest Python for Windows
:: ============================================================================
::  Steps:
::    1. Check administrator rights.
::    2. Check if Python 3.8+ is already installed (skip Microsoft Store stub).
::    3. Fetch the latest stable version number from python.org.
::    4. Download the official installer via curl or PowerShell.
::    5. Install silently with all users + PATH.
::    6. Verify installation.
::    7. Cleanup temp files.
:: ============================================================================

title Python Installer

:: ============================================================================
::  STEP 1 - Administrator rights
:: ============================================================================
echo.
echo ============================================
echo   Checking administrator rights
echo ============================================
echo.

net session >nul 2>nul
if %errorlevel% neq 0 (
    echo ERROR: Administrator rights required.
    echo Right-click this file and select "Run as administrator".
    goto :end
)
echo OK - running as administrator.

:: ============================================================================
::  STEP 2 - Check if Python 3.8+ is already installed
::           Skip Microsoft Store stub (it has no -V output / returns error)
:: ============================================================================
echo.
echo ============================================
echo   Checking existing Python installation
echo ============================================
echo.

set "PYTHON_OK=0"
set "PYTHON_FOUND_VER="

for /f "delims=" %%P in ('where python 2^>nul') do (
    set "PYTHON_EXE=%%P"
    :: Skip Windows Store stubs (path contains WindowsApps)
    echo %%P | find /i "WindowsApps" >nul 2>nul
    if !errorlevel! neq 0 (
        :: Get version and check it is 3.8+
        for /f "tokens=2 delims= " %%V in ('"%%P" --version 2^>nul') do (
            set "PYTHON_FOUND_VER=%%V"
        )
        if defined PYTHON_FOUND_VER (
            :: Parse major.minor
            for /f "tokens=1,2 delims=." %%A in ("!PYTHON_FOUND_VER!") do (
                set "PY_MAJOR=%%A"
                set "PY_MINOR=%%B"
            )
            if !PY_MAJOR! geq 3 (
                if !PY_MINOR! geq 8 (
                    set "PYTHON_OK=1"
                )
            )
        )
    )
)

if "!PYTHON_OK!"=="1" (
    echo Python !PYTHON_FOUND_VER! is already installed and meets requirements ^(3.8+^).
    echo Location: !PYTHON_EXE!
    echo.
    echo Nothing to do.
    goto :end
)

if defined PYTHON_FOUND_VER (
    echo Found Python !PYTHON_FOUND_VER! but it is older than 3.8.
    echo Will install the latest version.
) else (
    echo Python not found. Will install the latest version.
)

:: ============================================================================
::  STEP 3 - Fetch latest stable version from python.org
:: ============================================================================
echo.
echo ============================================
echo   Fetching latest Python version from python.org
echo ============================================
echo.

set "PYTHON_VERSION="

:: Try with curl first (available on Windows 10 1803+)
where curl >nul 2>nul
if %errorlevel%==0 (
    echo Using curl to fetch version...
    for /f "delims=" %%L in ('curl -s --max-time 15 "https://www.python.org/downloads/" 2^>nul ^| findstr /i "Download Python [0-9]"') do (
        if not defined PYTHON_VERSION (
            for /f "tokens=3 delims= <>" %%V in ("%%L") do (
                :: Take only lines that look like a version number X.Y.Z
                echo %%V | findstr /r "^[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$" >nul 2>nul
                if !errorlevel!==0 (
                    if not defined PYTHON_VERSION set "PYTHON_VERSION=%%V"
                )
            )
        )
    )
)

:: Fallback: PowerShell regex parse
if not defined PYTHON_VERSION (
    echo Trying PowerShell to fetch version...
    for /f "delims=" %%V in ('powershell -NoProfile -Command ^
        "$r=(Invoke-WebRequest 'https://www.python.org/downloads/' -UseBasicParsing -TimeoutSec 15).Content;" ^
        "$m=[regex]::Match($r,'Download Python (\d+\.\d+\.\d+)');" ^
        "if($m.Success){$m.Groups[1].Value}" 2^>nul') do (
        if not defined PYTHON_VERSION set "PYTHON_VERSION=%%V"
    )
)

if not defined PYTHON_VERSION (
    echo.
    echo ERROR: Could not determine the latest Python version.
    echo Check your internet connection and try again.
    echo You can also download manually: https://www.python.org/downloads/windows/
    goto :end
)

echo Latest stable version: %PYTHON_VERSION%

:: ============================================================================
::  STEP 4 - Download installer
:: ============================================================================
echo.
echo ============================================
echo   Downloading Python %PYTHON_VERSION%
echo ============================================
echo.

set "PYTHON_URL=https://www.python.org/ftp/python/%PYTHON_VERSION%/python-%PYTHON_VERSION%-amd64.exe"
set "INSTALLER=%TEMP%\python-%PYTHON_VERSION%-amd64.exe"

echo URL: %PYTHON_URL%
echo Saving to: %INSTALLER%
echo.

if exist "%INSTALLER%" (
    echo Installer already cached in TEMP. Skipping download.
    goto :install
)

where curl >nul 2>nul
if %errorlevel%==0 (
    echo Downloading via curl...
    curl -L --progress-bar --max-time 300 --retry 3 --retry-delay 5 ^
         -o "%INSTALLER%" "%PYTHON_URL%"
    set "DL_ERR=!errorlevel!"
) else (
    echo curl not found, downloading via PowerShell...
    powershell -NoProfile -Command ^
        "$ProgressPreference='SilentlyContinue';" ^
        "Invoke-WebRequest -Uri '%PYTHON_URL%' -OutFile '%INSTALLER%' -TimeoutSec 300"
    set "DL_ERR=!errorlevel!"
)

if !DL_ERR! neq 0 (
    echo.
    echo ERROR: Download failed with code !DL_ERR!.
    echo Check your internet connection and try again.
    goto :cleanup
)

if not exist "%INSTALLER%" (
    echo.
    echo ERROR: File not found after download. Something went wrong.
    goto :end
)

:: Quick size check - installer should be at least 5 MB
for %%F in ("%INSTALLER%") do set "FILE_SIZE=%%~zF"
if !FILE_SIZE! lss 5000000 (
    echo.
    echo ERROR: Downloaded file is too small ^(!FILE_SIZE! bytes^).
    echo It may be corrupted or the URL is wrong.
    del "%INSTALLER%" >nul 2>nul
    goto :end
)

echo Download complete ^(!FILE_SIZE! bytes^).

:install
:: ============================================================================
::  STEP 5 - Silent install
:: ============================================================================
echo.
echo ============================================
echo   Installing Python %PYTHON_VERSION%
echo ============================================
echo.
echo Options: InstallAllUsers=1 PrependPath=1 Include_test=0 Include_launcher=1
echo Please wait...
echo.

start /wait "" "%INSTALLER%" /quiet ^
    InstallAllUsers=1 ^
    PrependPath=1 ^
    Include_test=0 ^
    Include_launcher=1 ^
    Include_pip=1

set "INST_ERR=!errorlevel!"

if !INST_ERR! neq 0 (
    echo.
    echo ERROR: Installer exited with code !INST_ERR!.
    if !INST_ERR!==1602 echo        User cancelled the installation.
    if !INST_ERR!==1603 echo        Fatal error during installation. Try restarting and running again.
    if !INST_ERR!==1618 echo        Another installer is already running. Close it and try again.
    goto :cleanup
)

echo Installation finished.

:: ============================================================================
::  STEP 6 - Verify
:: ============================================================================
echo.
echo ============================================
echo   Verifying installation
echo ============================================
echo.

:: Reload PATH from registry so we can test in current session
for /f "tokens=2*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v Path 2^>nul') do (
    set "SYS_PATH=%%B"
)
for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v Path 2^>nul') do (
    set "USR_PATH=%%B"
)
if defined SYS_PATH set "PATH=!SYS_PATH!"
if defined USR_PATH set "PATH=!PATH!;!USR_PATH!"

where python >nul 2>nul
if %errorlevel%==0 (
    for /f "tokens=2 delims= " %%V in ('python --version 2^>nul') do set "INSTALLED_VER=%%V"
    echo Python !INSTALLED_VER! is ready.
    echo.
    for /f "delims=" %%P in ('where python') do (
        echo Location : %%P
        goto :ver_done
    )
    :ver_done
    echo.
    echo pip version:
    python -m pip --version 2>nul || echo pip not available.
    echo.
    echo SUCCESS. Open a new command prompt and run:  python --version
) else (
    echo.
    echo Python installed but not yet visible in this session PATH.
    echo This is normal - PATH is refreshed in new windows only.
    echo Open a new command prompt and run:  python --version
)

:cleanup
:: ============================================================================
::  STEP 7 - Cleanup
:: ============================================================================
if exist "%INSTALLER%" (
    echo.
    echo Removing installer from TEMP...
    del "%INSTALLER%" >nul 2>nul
    if exist "%INSTALLER%" (
        echo WARNING: Could not delete %INSTALLER% - you can remove it manually.
    ) else (
        echo Done.
    )
)

:end
echo.
echo ============================================
echo   Press Enter to close this window
echo ============================================
pause >nul
endlocal
