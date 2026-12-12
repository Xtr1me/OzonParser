@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH="
set "PYTHONHOME="
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Python environment is missing. Run Setup.cmd
  pause
  exit /b 1
)
if "%~1"=="" (
  cd /d "%~dp0"
  ".venv\Scripts\python.exe" -X utf8 -m ozonparser gui
  if errorlevel 1 pause
  exit /b
)
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0run.py" %*
exit /b %errorlevel%
