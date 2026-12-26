@echo off
REM ============================================================
REM  GoliPOS - Windows EXE build (EK double-click)
REM  Shart: Python 3.11+ install ho, "Add python.exe to PATH" tick ho.
REM  Ye script: Python check -> PyInstaller (na ho to install) ->
REM  tamam tests -> EXE build -> installer pack tayyar.
REM ============================================================
setlocal
cd /d %~dp0
title GoliPOS EXE Build

echo [1/5] Python check...
set "PY="
python --version >nul 2>&1 && set "PY=python"
if not defined PY py --version >nul 2>&1 && set "PY=py"
if not defined PY goto :nopython
%PY% --version

echo [2/5] PyInstaller check...
%PY% -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
  echo PyInstaller nahi hai - install kar raha hu ^(internet chahiye^)...
  %PY% -m pip install --upgrade pyinstaller
  if errorlevel 1 goto :fail
)
%PY% -m PyInstaller --version

echo [3/5] Tests ^(build se pehle lazmi^)...
%PY% -m unittest discover -s tests
if errorlevel 1 goto :fail

echo [4/5] EXE build...
%PY% -m PyInstaller golipos.spec --noconfirm
if errorlevel 1 goto :fail
if not exist dist\GoliPOS\GoliPOS.exe goto :fail

echo [5/5] Installer pack tayyar...
if not exist installer-pack mkdir installer-pack
xcopy /E /I /Y dist\GoliPOS installer-pack\GoliPOS >nul
copy /Y INSTALL-GUIDE-Roman-Urdu.md installer-pack\ >nul 2>&1
copy /Y PRINTER-SCANNER-CHECKLIST.md installer-pack\ >nul 2>&1
certutil -hashfile dist\GoliPOS\GoliPOS.exe SHA256

echo.
echo ============================================================
echo  TAYYAR: dist\GoliPOS\GoliPOS.exe
echo  Dukaan par poora installer-pack\GoliPOS folder copy karo,
echo  GoliPOS.exe chalao, browser mein http://127.0.0.1:8765
echo  Data EXE ke saath data\pharmacy.db mein banega.
echo ============================================================
pause
exit /b 0

:nopython
echo.
echo PYTHON NAHI MILA.
echo 1. https://www.python.org/downloads/ se Python 3.11+ install karo
echo 2. Install ke waqt "Add python.exe to PATH" lazmi tick karo
echo 3. Phir is file ko dobara double-click karo
pause
exit /b 1

:fail
echo.
echo BUILD FAIL - oopar wala error parho, phir dobara chalao.
pause
exit /b 1
