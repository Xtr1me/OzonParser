@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
if not exist ".venv\Scripts\python.exe" exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --version >nul 2>nul
if errorlevel 1 ".venv\Scripts\python.exe" -m pip install "pyinstaller==6.22.3"
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -B -X utf8 -m PyInstaller --noconfirm --onefile --windowed --name OzonParser --log-level WARN --specpath .private --workpath .private\build --distpath . --add-data "%CD%\extension\extract.js;extension" --add-data "%CD%\tests\fixtures;tests\fixtures" --paths "%CD%" launcher.pyw
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -B -X utf8 -m PyInstaller --noconfirm --onefile --console --name OzonParserExcel --log-level WARN --specpath .private --workpath .private\build --distpath . --additional-hooks-dir "%CD%\tools\excel_hooks" --paths "%CD%" excel_host.py
exit /b %errorlevel%
