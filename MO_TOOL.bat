@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Chua cai dat. Hay chay CAI_DAT.bat truoc.
  pause
  exit /b 1
)
rem khoi_dong.pyw mo JVoice (nut Cap nhat nam trong app)
start "" ".venv\Scripts\pythonw.exe" "%~dp0khoi_dong.pyw"
