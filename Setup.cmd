@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -B -X utf8 -m ozonparser doctor
if errorlevel 1 goto failed
echo Setup complete. Start ozon.cmd
pause
exit /b 0
:failed
echo Setup failed. Check Python 3.12, Py Launcher and your Internet connection.
pause
exit /b 1
