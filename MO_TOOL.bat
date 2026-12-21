@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Chua cai dat. Hay chay CAI_DAT.bat truoc.
  pause
  exit /b 1
)
rem khoi_dong.pyw tu kiem tra ban moi tren GitHub, cap nhat roi mo JVoice
start "" ".venv\Scripts\pythonw.exe" "%~dp0khoi_dong.pyw"
