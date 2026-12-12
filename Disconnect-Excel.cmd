@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "OzonParserExcel.exe" (
  echo OzonParserExcel.exe was not found. Extract the full Windows archive.
  pause
  exit /b 1
)
"%~dp0OzonParserExcel.exe" --unregister
set "rc=%ERRORLEVEL%"
pause
exit /b %rc%
