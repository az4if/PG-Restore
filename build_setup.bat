@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title PG Restore - build Setup.exe

echo.
echo ==========================================================
echo   PG Restore - building PG-Restore-Setup.exe
echo ==========================================================
echo.

REM ---- 1. Python ---------------------------------------------------------
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY goto :nopython
%PY% --version >nul 2>&1
if errorlevel 1 goto :nopython
%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 goto :notk

REM ---- 2. PostgreSQL client tools ---------------------------------------
set "MISSING="
for %%f in (psql.exe pg_restore.exe pg_dump.exe) do if not exist "pgsql\bin\%%f" set "MISSING=!MISSING! %%f"
if defined MISSING goto :notools

REM ---- 3. Python packages --------------------------------------------------
echo [1/4] Installing build requirements...
%PY% -m pip install -r requirements.txt
if errorlevel 1 goto :fail

REM ---- 4. App folder (PyInstaller) ------------------------------------------
echo.
echo [2/4] Building the app...
if exist dist rd /s /q dist
if exist build rd /s /q build
%PY% -m PyInstaller --noconfirm --clean "PG Restore.spec"
if errorlevel 1 goto :fail
if not exist "dist\PG Restore\PG Restore.exe" goto :fail

REM ---- 5. Inno Setup ------------------------------------------------------------
echo.
echo [3/4] Looking for Inno Setup...
call :find_iscc
if defined ISCC goto :have_iscc

echo Inno Setup is not installed - installing it now (one time)...
where winget >nul 2>&1
if not errorlevel 1 winget install -e --id JRSoftware.InnoSetup --silent --accept-package-agreements --accept-source-agreements
call :find_iscc
if defined ISCC goto :have_iscc

echo winget did not work - downloading Inno Setup directly...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing 'https://jrsoftware.org/download.php/is.exe' -OutFile '%TEMP%\innosetup-installer.exe' } catch { exit 1 }"
if exist "%TEMP%\innosetup-installer.exe" "%TEMP%\innosetup-installer.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CURRENTUSER
call :find_iscc
if not defined ISCC goto :noinno

:have_iscc
echo Using: %ISCC%

REM ---- 6. Setup.exe ----------------------------------------------------------------
echo.
echo [4/4] Building Setup.exe...
set "APPVER=2.0.1"
for /f "delims=" %%v in ('%PY% -c "import pgcore; print(pgcore.APP_VERSION)"') do set "APPVER=%%v"
"%ISCC%" /Qp "/DMyAppVersion=%APPVER%" "installer\setup.iss"
if errorlevel 1 goto :fail
if not exist "installer_output\PG-Restore-Setup.exe" goto :fail

echo.
echo ==========================================================
echo   Done:  installer_output\PG-Restore-Setup.exe
echo ==========================================================
explorer /select,"%~dp0installer_output\PG-Restore-Setup.exe"
pause
exit /b 0

:find_iscc
set "ISCC="
set "PF86=%ProgramFiles(x86)%"
for %%p in ("%PF86%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" "%PF86%\Inno Setup 7\ISCC.exe" "%ProgramFiles%\Inno Setup 7\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 7\ISCC.exe") do if exist %%p set "ISCC=%%~p"
if not defined ISCC for /f "delims=" %%i in ('where ISCC.exe 2^>nul') do set "ISCC=%%i"
exit /b 0

:nopython
echo ERROR: Python 3 was not found.
echo Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this file again.
goto :end
:notk
echo ERROR: This Python has no tkinter. Re-run the Python installer, choose Modify, and tick "tcl/tk and IDLE".
goto :end
:notools
echo ERROR: Missing in pgsql\bin:!MISSING!
echo Copy psql.exe, pg_restore.exe and pg_dump.exe (and ALL the .dll files from the same PostgreSQL "bin" folder)
echo into the pgsql\bin folder next to this file, then run this file again.
goto :end
:noinno
echo ERROR: Could not install Inno Setup automatically.
echo Install it from https://jrsoftware.org/isdl.php and run this file again.
goto :end
:fail
echo.
echo ERROR: The build failed - scroll up to see why.
:end
echo.
pause
exit /b 1
