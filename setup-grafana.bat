@echo off
rem One-time setup of InfluxDB + Grafana for the NASIM dashboard (no Docker, no admin).
rem See docs/scada/grafana.md.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scada\grafana\setup-grafana-windows.ps1"
echo.
pause
