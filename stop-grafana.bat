@echo off
rem Stops the InfluxDB and Grafana that start-grafana.bat started (only those, by path).
powershell -NoProfile -ExecutionPolicy Bypass -Command "$h = Join-Path $env:LOCALAPPDATA 'NASIM-Grafana'; Get-Process influxd, grafana -ErrorAction SilentlyContinue | Where-Object { $_.Path -like \"$h*\" } | ForEach-Object { Write-Host ('stopping ' + $_.Name + ' (' + $_.Id + ')'); Stop-Process -Id $_.Id -Force }"
echo Done.
pause
