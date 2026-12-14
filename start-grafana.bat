@echo off
rem NASIM Grafana dashboard: starts InfluxDB + Grafana and copies the SCADA historian into
rem InfluxDB. Start PV SCADA (start-scada.bat) as well: it fills the historian.
rem See docs/scada/grafana.md.
title NASIM Grafana bridge - close this window to stop copying
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scada\grafana\start-grafana.ps1"
pause
