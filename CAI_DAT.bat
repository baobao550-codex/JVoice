@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==== Cai dat JVoice (chi can chay 1 lan) ====
set PY=
where py >nul 2>nul && set PY=py -3
if "%PY%"=="" where python >nul 2>nul && set PY=python
if "%PY%"=="" (
  echo Khong tim thay Python. Hay cai Python 3.10+ tu python.org roi chay lai.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Dang tao moi truong rieng...
  %PY% -m venv .venv || (echo Loi tao venv & pause & exit /b 1)
)
echo Dang cai thu vien (mat vai phut)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install --upgrade -r requirements.txt || (echo Loi cai thu vien & pause & exit /b 1)
echo.
echo ==== Xong! Bay gio mo file MO_TOOL.bat de dung. ====
echo (Lan dau mo tool se tai model giong noi khoang vai tram MB.)
pause
