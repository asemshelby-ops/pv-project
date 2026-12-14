@echo off
rem NASIM daily data report: one PDF page + a Telegram message for the newest day of data.
rem Double-click it in the evening, or let Windows Task Scheduler run it (docs/daily-report.md).
rem
rem Where the data comes from: the folder in the first line of daily-report.cfg (a file you
rem create next to this script, ignored by git), for example   D:\sd_copy
rem Without that file: data\raw in this folder.
rem It only READS the data. The report goes to out\daily\<date>\.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: .venv\Scripts\python.exe not found. Double-click setup-windows.bat once, then try again.
  goto :fail
)
set "DATA=data\raw"
if exist "daily-report.cfg" set /p DATA=<"daily-report.cfg"
set "TG="
if exist "scada\telegram.local.json" set "TG=--telegram"
if not defined TG echo Telegram is not set up ^(scada\telegram.local.json missing^): the PDF is made, nothing is sent.
".venv\Scripts\python.exe" -m analysis.daily_report --data "%DATA%" %TG% %*
if errorlevel 1 goto :fail
if "%NASIM_NO_OPEN%"=="" start "" "out\daily"
exit /b 0
:fail
echo.
echo The daily report did not finish. Read the message above.
if "%NASIM_NO_OPEN%"=="" pause
exit /b 1
