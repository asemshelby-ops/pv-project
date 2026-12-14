# One-time setup of InfluxDB 2.7 + Grafana for the NASIM dashboard on Windows, WITHOUT
# Docker and WITHOUT admin rights (docs/scada/grafana.md).
#
#   Double-click setup-grafana.bat in the project folder (it runs this script).
#
# What it does:
#   1. downloads the two official Windows zips (about 400 MB) into
#      %LOCALAPPDATA%\NASIM-Grafana, checks their SHA-256, unpacks them;
#   2. starts InfluxDB once and creates the org "nasim", the buckets "nasim" (live, kept)
#      and "nasim_replay" (replay, 30 days), a random admin password and a random token;
#   3. writes them to scada\influx.local.json (ignored by git; never commit it).
# Running it again is safe: what exists is kept.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'      # Invoke-WebRequest is 10x faster without it

$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Home_ = Join-Path $env:LOCALAPPDATA 'NASIM-Grafana'
$Config = Join-Path $Repo 'scada\influx.local.json'

# Pinned versions; a file with another SHA-256 (corrupt or replaced) is refused.
# Grafana: the value Grafana publishes next to the zip (<zip url>.sha256).
# InfluxDB: no checksum file is published next to this zip; the value is that of the file
# downloaded on 2026-12-14 (trust on first use).
$Parts = @(
  @{ Name = 'influxdb'; Version = '2.7.12'
     Url = 'https://dl.influxdata.com/influxdb/releases/v2.7.12/influxdb2-2.7.12-windows.zip'
     Sha256 = 'adb952c67eaeea742d81899367ec95defa26b47a0fa99dc773ab4de822e9072d' },
  @{ Name = 'grafana'; Version = '13.0.2'
     Url = 'https://dl.grafana.com/oss/release/grafana-13.0.2.windows-amd64.zip'
     Sha256 = '62a88edf06da95918fd9154a27a08a1919c635094ce2e2f7b24c87ee12076d6f' }
)

function Say($msg) { Write-Host "[setup] $msg" }

New-Item -ItemType Directory -Force -Path $Home_ | Out-Null
foreach ($p in $Parts) {
  $dest = Join-Path $Home_ $p.Name
  if (Test-Path (Join-Path $dest '.ok')) { Say "$($p.Name) $($p.Version): already installed"; continue }
  $zip = Join-Path $Home_ ($p.Name + '-' + $p.Version + '.zip')
  if (-not (Test-Path $zip)) {
    Say "downloading $($p.Name) $($p.Version) ..."
    Invoke-WebRequest -UseBasicParsing -Uri $p.Url -OutFile "$zip.part"
    Move-Item -Force "$zip.part" $zip
  }
  $sha = (Get-FileHash -Algorithm SHA256 $zip).Hash.ToLower()
  if ($sha -ne $p.Sha256) {
    Remove-Item -Force $zip
    throw "$($p.Name): SHA-256 $sha is not the pinned $($p.Sha256). File deleted; run again."
  }
  Say "unpacking $($p.Name) ..."
  $tmp = "$dest.tmp"
  if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
  Expand-Archive -Path $zip -DestinationPath $tmp
  # Grafana's zip holds one top folder (move it up); InfluxDB's holds the files directly
  if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
  $top = @(Get-ChildItem $tmp)
  if ($top.Count -eq 1 -and $top[0].PSIsContainer) {
    Move-Item $top[0].FullName $dest
    Remove-Item -Recurse -Force $tmp
  } else {
    Move-Item $tmp $dest
  }
  New-Item -ItemType File -Path (Join-Path $dest '.ok') | Out-Null
}

$influxd = Get-ChildItem (Join-Path $Home_ 'influxdb') -Recurse -Filter 'influxd.exe' | Select-Object -First 1
if (-not $influxd) { throw 'influxd.exe not found after unpacking' }

if (Test-Path $Config) {
  Say "scada\influx.local.json exists: InfluxDB was set up before, nothing changed."
  Say 'Done. Start with start-grafana.bat.'
  exit 0
}

# --- first start of InfluxDB and its setup ------------------------------------------------
$data = Join-Path $Home_ 'influx-data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$args_ = @('--http-bind-address', '127.0.0.1:8086', '--reporting-disabled',
           '--bolt-path', (Join-Path $data 'influxd.bolt'),
           '--engine-path', (Join-Path $data 'engine'))
Say 'starting InfluxDB for the setup ...'
$proc = Start-Process -FilePath $influxd.FullName -ArgumentList $args_ -WindowStyle Hidden -PassThru
try {
  $up = $false
  for ($i = 0; $i -lt 60; $i++) {
    try { Invoke-RestMethod -Uri 'http://127.0.0.1:8086/health' -TimeoutSec 2 | Out-Null; $up = $true; break }
    catch { Start-Sleep -Seconds 1 }
  }
  if (-not $up) { throw 'InfluxDB did not answer on 127.0.0.1:8086 (port busy? another InfluxDB?)' }
  $allowed = (Invoke-RestMethod -Uri 'http://127.0.0.1:8086/api/v2/setup').allowed
  if (-not $allowed) {
    throw ("InfluxDB in $data is already set up but scada\influx.local.json is missing. " +
           "Copy the token into that file (docs/scada/grafana.md), or delete $data to start over.")
  }
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  function RandomText($n) { $b = New-Object byte[] $n; $rng.GetBytes($b)
    return ([Convert]::ToBase64String($b) -replace '[+/=]', '') }
  $token = RandomText 48
  $password = RandomText 18
  $body = @{ username = 'nasim'; password = $password; org = 'nasim'; bucket = 'nasim'
             token = $token; retentionPeriodSeconds = 0 } | ConvertTo-Json
  $res = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8086/api/v2/setup' `
           -ContentType 'application/json' -Body $body
  $orgId = $res.org.id
  $hdr = @{ Authorization = "Token $token" }
  $rb = @{ orgID = $orgId; name = 'nasim_replay'
           retentionRules = @(@{ type = 'expire'; everySeconds = 2592000 }) } | ConvertTo-Json -Depth 4
  Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8086/api/v2/buckets' -Headers $hdr `
    -ContentType 'application/json' -Body $rb | Out-Null
  $cfg = [ordered]@{ url = 'http://127.0.0.1:8086'; org = 'nasim'; token = $token
                     influx_user = 'nasim'; influx_password = $password }
  # UTF-8 without BOM, so Python's json module reads it
  [System.IO.File]::WriteAllText($Config, ($cfg | ConvertTo-Json), (New-Object System.Text.UTF8Encoding $false))
  Say 'InfluxDB set up: org nasim, buckets nasim (live) and nasim_replay (30 days).'
  Say 'Token and InfluxDB password saved in scada\influx.local.json (local only, never commit).'
}
finally {
  Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
}
Say 'Done. Start with start-grafana.bat.'
