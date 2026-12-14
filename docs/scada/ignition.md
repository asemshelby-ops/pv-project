# Ignition (industrial SCADA) on the NASIM rig — plan and first step

State: 2026-12-14. Plan + a ready gateway script; Ignition itself is NOT installed yet.

## 1. Why Ignition as well as Grafana

| | Grafana + InfluxDB | Ignition |
|---|---|---|
| What it is | monitoring dashboards on a time-series DB | full SCADA/HMI platform: tags, alarms, historian, HMI screens, control |
| Where it is used | IT/OT monitoring, data centres, energy analytics | plants, utilities, water, oil and gas (a common SCADA in Saudi industrial projects [EST: check job ads]) |
| What we learn | time-series data, queries (Flux), dashboard design | tag model, Perspective HMI screens, alarm pipelines, OPC UA, MQTT |
| Effort | built (grafana.md) | 1–2 sessions for a first screen |

## 2. Licence (checked 2026-12-14)

**Maker Edition** is free, for **personal or educational, non-commercial** use: up to
10,000 tags and 10 Perspective sessions, most core modules (Perspective, Alarm
Notification, Reporting), and it supports the Cirrus Link MQTT modules
([IA blog](https://inductiveautomation.com/blog/bring-innovation-home-with-ignition-maker-edition),
[IA docs 8.3](https://docs.inductiveautomation.com/docs/8.3/other-editions/ignition-maker-edition)).

**Caution:** the docs add that *educational institutions* should contact IA Sales for
classroom or **senior-project** options, and ITEX is a commercial-leaning invention expo.
So: Maker for Asim's own learning at home is fine; before showing it at the defence or ITEX,
email IA (free academic options exist [EST]) or run the normal Ignition **trial mode**
(full features, resets every 2 hours [EST: confirm at install]).

## 3. Data path (no firmware change)

```
 logger -> scada.run (historian, JSON API on 127.0.0.1:8050)
                 |  GET /api/state every 10 s (read-only)
                 v
 Ignition Gateway timer script  ->  memory tags [default]NASIM/*  ->  Perspective screen
                                                         \->  Tag Historian + alarms (Ignition)
```

Later, with MQTT on the ESP32 (roadmap.md §2), Ignition reads the same rows directly via
the Cirrus Link MQTT Engine module, the way real plants do it.

## 4. Steps (one session)

1. Download Ignition (latest 8.3) from inductiveautomation.com, install, open
   `http://localhost:8088`, choose **Maker Edition** (or trial), create the admin user.
2. Activate the Maker licence from your IA account (account.inductiveautomation.com).
3. Open the Designer, create project `NASIM`.
4. Project → **Gateway Events → Timer** → add `nasim_poll`, 10000 ms, fixed rate; paste
   `scada/ignition/gateway_poll_scada.py`. Start PV SCADA; the tags appear under
   `[default]NASIM` within 10 s, `comm_ok` = true.
5. Perspective view: 6 big value displays (as on Grafana's top row), two Power Chart
   components (temperatures; irradiance + power), a status LED for `comm_ok`.
6. Tag history on `T_module`, `irradiance`, `power` (internal SQLite historian of Maker).
7. One Ignition alarm: `T_module > 70 °C` (high), to compare with the PV SCADA's alarms.

Done when: the Perspective page shows the same newest values as the PV SCADA page
(`/api/state`) for the replay demo, and `comm_ok` goes false within 20 s after PV SCADA
is closed.
