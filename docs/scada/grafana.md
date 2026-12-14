# Grafana + InfluxDB dashboard (optional, next to the PV SCADA)

State: 2026-12-14. Built and tested on SYNTHETIC replay data (cloud container with Docker,
and Asim's laptop without Docker). Not yet run on real logger data.

## 1. What it is, in one picture

```
 ESP32 logger (UNCHANGED)
    | SD copy / USB serial
    v
 scada.run  (start-scada.bat)  -->  historian.sqlite   <- the record of truth, as before
                                        |  read-only
                                        v
                         scada.influx_bridge  (start-grafana.bat window)
                                        |  HTTP, line protocol
                                        v
                         InfluxDB 2.7  (time-series database, 127.0.0.1:8086)
                                        |
                                        v
                         Grafana 13  (dashboards, 127.0.0.1:3000)
```

- **Nothing in the logger, the firmware, the analysis or the PV SCADA changes.** The bridge
  only reads the historian file.
- **Why add it if the PV SCADA already has a page?** InfluxDB + Grafana is the stack that
  utilities, data centres and plants use for monitoring. Building it on our own rig is the
  career value; it also gives the defence and ITEX a professional live screen.
  (architecture.md §5 kept SQLite for ONE logger; that still holds: SQLite stays the record,
  InfluxDB is only a mirror for the dashboard.)
- **LIVE and REPLAY never mix.** A live historian goes to bucket `nasim`, a replay historian
  to bucket `nasim_replay`. The bridge refuses any other pairing. The dashboard's **Data**
  switch at the top picks the bucket.

## 2. Setup on Windows (once, no Docker, no admin)

1. Run `setup-windows.bat` first if `.venv` does not exist yet (PV SCADA setup).
2. Double-click **`setup-grafana.bat`**. It downloads InfluxDB 2.7.12 and Grafana 13.0.2
   (≈ 400 MB, official zips, SHA-256 checked) into `%LOCALAPPDATA%\NASIM-Grafana`, creates
   the org `nasim`, the two buckets, a random password and token, and saves them in
   `scada\influx.local.json` (**local only, ignored by git, never share it**).

## 3. Every day

| Step | Do | Result |
|---|---|---|
| 1 | Double-click **PV SCADA** (`start-scada.bat`) | fills the historian (live, or the replay demo) |
| 2 | Double-click **`start-grafana.bat`** | starts InfluxDB + Grafana, opens the dashboard, copies rows |
| 3 | Stop: close both windows, then **`stop-grafana.bat`** | InfluxDB and Grafana stop |

Live or replay follows the same rule as `start-scada.bat`: `scada-live.cfg` exists → LIVE.
Grafana opens without a login (view only, this PC only). To edit panels, sign in as
`admin` / `admin` and set a new password when asked.

With Docker instead (Linux, macOS): `cd scada/grafana && docker compose up -d`, then
`python -m scada.influx_bridge --token nasim-dev-token` (dev token, 127.0.0.1 only).

## 4. The dashboard (`scada/grafana/dashboards/nasim-live.json`)

| Row | Panels |
|---|---|
| Top | Module temp (mean T1..T5), ambient, module − ambient, irradiance, power, NASIM p, newest row time |
| Temperatures | T1..T5, T_module (thick red), T_ambient (dashed blue) |
| Sun and power | irradiance (left axis) and logged power (right axis); module rise over ambient |
| Detectors | NASIM p and the alarm bit of each on-board detector (NASIM, threshold, CUSUM) |
| Bottom | SCADA alarm journal (RAISED / CLEARED / ACKED), logger health (flash buffer, SD fails) |
| Annotations | red = alarm raised, purple = button marker / LOAD mark, orange = logger events (off by default) |

Honest-labelling rules carried over: power is logged through the charge controller, so it
is **not P_mp**; the power cost of a spike comes from γ (literature range), never from this
chart. Replay data are marked REPLAY and the demo files are SYNTHETIC.

## 5. What is written to InfluxDB

| Measurement | Fields | Tags |
|---|---|---|
| `pv` | every historian column, `T_module`, `dT_module_ambient`, `alm_NASIM/THRESHOLD/CUSUM` (0/1), `load_mode` | `mode`, `time_source` |
| `alarm_event` | `text`, `detail`, `priority`, `alarm_id` | `mode`, `code`, `event` |
| `marker` | `note`, `millis` | `mode` |
| `logger_event` | `detail`, `uptime_ms` | `mode`, `event` |

Times are the DATA times (UTC). Re-copying is harmless (InfluxDB keeps one point per
series and second), so the bridge simply copies everything again after a restart.

## 6. Problems

| Message | Fix |
|---|---|
| `no InfluxDB token` | run `setup-grafana.bat` |
| `InfluxDB did not answer` | port 8086 busy: another InfluxDB is running; `stop-grafana.bat` |
| Dashboard empty in REPLAY | start PV SCADA too; check the time range covers the replayed days |
| `... is a 'replay' historian ... not 'nasim'` | the safety rule worked: live and replay never mix |
| Logs | `%LOCALAPPDATA%\NASIM-Grafana\logs` |

## 7. Next (not built)

- Spray events: ingest the control loop's event file (`ctrl_events`) into the historian,
  then a "spray" annotation and a pump-energy panel (pump is OFF in Campaign 1).
- MQTT from the ESP32 (roadmap.md §2) would feed the same historian; the bridge and the
  dashboard need no change.
- Grafana alert rules (e.g. module > 70 °C) next to the Telegram alerts.

Tests: `python -m pytest tests/test_scada_influx_bridge.py` (no InfluxDB needed).
