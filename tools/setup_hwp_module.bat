@echo off
setlocal

rem Registers the Hangul automation security module (run once per PC).
rem Usage:
rem   tools\setup_hwp_module.bat                  (DLL in tools\ or repo root)
rem   tools\setup_hwp_module.bat C:\path\to\FilePathCheckerModuleExample.dll
rem No admin rights needed (writes to HKCU only).

set "NAME=FilePathCheckerModuleExample.dll"
set "DEST_DIR=C:\HwpAutomation"
set "KEY=HKCU\SOFTWARE\HNC\HwpAutomation\Modules"
set "VALUE=FilePathCheckerModule"

set "SRC=%~1"
if "%SRC%"=="" if exist "%~dp0%NAME%" set "SRC=%~dp0%NAME%"
if "%SRC%"=="" if exist "%~dp0..\%NAME%" set "SRC=%~dp0..\%NAME%"
if "%SRC%"=="" if exist "%DEST_DIR%\%NAME%" set "SRC=%DEST_DIR%\%NAME%"

if "%SRC%"=="" (
    echo [ERROR] %NAME% not found.
    echo Put the DLL in the tools folder or the repo root, or pass its path:
    echo   tools\setup_hwp_module.bat C:\path\to\%NAME%
    pause
    exit /b 1
)
if not exist "%SRC%" (
    echo [ERROR] File not found: %SRC%
    pause
    exit /b 1
)

if not exist "%DEST_DIR%" mkdir "%DEST_DIR%"
if /i not "%SRC%"=="%DEST_DIR%\%NAME%" (
    copy /y "%SRC%" "%DEST_DIR%\%NAME%" >nul || (
        echo [ERROR] Copy failed. Close Hangul and try again.
        pause
        exit /b 1
    )
)

reg add "%KEY%" /v %VALUE% /t REG_SZ /d "%DEST_DIR%\%NAME%" /f >nul || (
    echo [ERROR] Registry write failed.
    pause
    exit /b 1
)

echo.
echo Registered:
reg query "%KEY%" /v %VALUE%
echo Done. Restart Hangul if it is open.
pause
