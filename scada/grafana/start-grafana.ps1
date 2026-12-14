# Start InfluxDB + Grafana + the historian bridge (docs/scada/grafana.md).
#   Double-click start-grafana.bat in the project folder. Run setup-grafana.bat once before.
#
# InfluxDB and Grafana run hidden in the background and keep running when this window is
# closed; stop them with stop-grafana.bat. This window runs the bridge: close it (or
# Ctrl+C) to stop copying.
#
# Which historian is copied (the same rule as start-scada.bat):
#   scada-live.cfg exists  -> LIVE:   out\scada\historian.sqlite -> bucket nasim
#   otherwise              -> REPLAY: out\scada\replay.sqlite    -> bucket nasim_replay
param([switch]$NoBrowser)     # -NoBrowser: do not open the dashboard (tests)
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Home_ = Join-Path $env:LOCALAPPDATA 'NASIM-Grafana'
$Config = Join-Path $Repo 'scada\influx.local.json'
$Python = Join-Path $Repo '.venv\Scripts\python.exe'
Set-Location $Repo

function Say($msg) { Write-Host "[grafana] $msg" }
function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; Read-Host 'Press Enter to close'; exit 1 }

if (-not (Test-Path $Config)) { Fail 'scada\influx.local.json missing: double-click setup-grafana.bat first.' }
if (-not (Test-Path $Python)) { Fail '.venv missing: double-click setup-windows.bat first.' }
$cfg = Get-Content $Config -Raw | ConvertFrom-Json
$influxd = Get-ChildItem (Join-Path $Home_ 'influxdb') -Recurse -Filter 'influxd.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
$grafana = Get-ChildItem (Join-Path $Home_ 'grafana\bin') -Filter 'grafana.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $influxd -or -not $grafana) { Fail 'InfluxDB or Grafana not installed: double-click setup-grafana.bat first.' }
New-Item -ItemType Directory -Force -Path (Join-Path $Home_ 'logs') | Out-Null

function Up($url) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $url | Out-Null; return $true } catch { return $false } }
function WaitUp($url, $what) {
  for ($i = 0; $i -lt 120; $i++) { if (Up $url) { return } ; Start-Sleep -Seconds 1 }
  Fail "$what did not start within 2 minutes (logs in $Home_\logs)."
}

# --- InfluxDB ---------------------------------------------------------------------------------
if (Up 'http://127.0.0.1:8086/health') { Say 'InfluxDB already running.' }
else {
  $data = Join-Path $Home_ 'influx-data'
  $a = @('--http-bind-address', '127.0.0.1:8086', '--reporting-disabled',
         '--bolt-path', (Join-Path $data 'influxd.bolt'), '--engine-path', (Join-Path $data 'engine'))
  Start-Process -FilePath $influxd.FullName -ArgumentList $a -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $Home_ 'logs\influxd.out.log') `
    -RedirectStandardError (Join-Path $Home_ 'logs\influxd.err.log') | Out-Null
  WaitUp 'http://127.0.0.1:8086/health' 'InfluxDB'
  Say 'InfluxDB started (127.0.0.1:8086).'
}

# --- Grafana ----------------------------------------------------------------------------------
if (Up 'http://127.0.0.1:3000/api/health') { Say 'Grafana already running.' }
else {
  $g = Join-Path $Home_ 'grafana-data'
  New-Item -ItemType Directory -Force -Path (Join-Path $g 'plugins') | Out-Null
  $env:INFLUX_URL = $cfg.url; $env:INFLUX_ORG = $cfg.org; $env:INFLUX_TOKEN = $cfg.token
  $env:GF_PATHS_DATA = $g
  $env:GF_PATHS_LOGS = Join-Path $Home_ 'logs'
  $env:GF_PATHS_PLUGINS = Join-Path $g 'plugins'
  $env:GF_PATHS_PROVISIONING = Join-Path $Repo 'scada\grafana\provisioning'
  $env:GF_NASIM_DASHBOARDS = Join-Path $Repo 'scada\grafana\dashboards'
  $env:GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH = Join-Path $Repo 'scada\grafana\dashboards\nasim-live.json'
  $env:GF_SERVER_HTTP_ADDR = '127.0.0.1'
  $env:GF_SERVER_HTTP_PORT = '3000'
  $env:GF_AUTH_ANONYMOUS_ENABLED = 'true'        # view without login; 127.0.0.1 only
  $env:GF_AUTH_ANONYMOUS_ORG_ROLE = 'Viewer'
  $env:GF_ANALYTICS_REPORTING_ENABLED = 'false'
  $env:GF_ANALYTICS_CHECK_FOR_UPDATES = 'false'
  $home_dir = Split-Path $grafana.DirectoryName -Parent
  Start-Process -FilePath $grafana.FullName -ArgumentList @('server', '--homepath', $home_dir) `
    -WorkingDirectory $home_dir -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $Home_ 'logs\grafana.out.log') `
    -RedirectStandardError (Join-Path $Home_ 'logs\grafana.err.log') | Out-Null
  $env:INFLUX_TOKEN = $null
  WaitUp 'http://127.0.0.1:3000/api/health' 'Grafana'
  Say 'Grafana started (http://127.0.0.1:3000, login admin / admin the first time).'
}

# --- the bridge -------------------------------------------------------------------------------
if (Test-Path (Join-Path $Repo 'scada-live.cfg')) {
  $db = 'out\scada\historian.sqlite'; $bucket = 'nasim'
  $url = 'http://127.0.0.1:3000/d/nasim-live/?var-bucket=nasim&from=now-12h&to=now&refresh=10s'
  Say 'LIVE: copying out\scada\historian.sqlite -> bucket nasim'
} else {
  $db = 'out\scada\replay.sqlite'; $bucket = 'nasim_replay'
  # the replay plays recorded days: open the dashboard on their dates
  $days = Get-ChildItem 'out\scada\demo_source' -Filter '????????.csv' -ErrorAction SilentlyContinue | Sort-Object Name
  $range = 'from=now-7d&to=now'
  if ($days) {
    $first = [datetime]::ParseExact($days[0].BaseName, 'yyyyMMdd', $null)
    $last = [datetime]::ParseExact($days[-1].BaseName, 'yyyyMMdd', $null).AddDays(1)
    $range = "from=$($first.ToString('yyyy-MM-dd'))T00:00:00.000Z&to=$($last.ToString('yyyy-MM-dd'))T00:00:00.000Z"
  }
  $url = "http://127.0.0.1:3000/d/nasim-live/?var-bucket=nasim_replay&$range&refresh=10s"
  Say 'REPLAY: copying out\scada\replay.sqlite -> bucket nasim_replay (start PV SCADA too).'
}
if (-not $NoBrowser) { Start-Process $url } else { Say "dashboard: $url" }
Write-Host ''
Write-Host '============================================================================'
Write-Host '  NASIM Grafana is running:  http://127.0.0.1:3000'
Write-Host '  This window copies the SCADA historian into InfluxDB. Close it to stop copying.'
Write-Host '  InfluxDB and Grafana keep running: stop them with stop-grafana.bat.'
Write-Host '============================================================================'
& $Python -m scada.influx_bridge --db $db --bucket $bucket --wait
