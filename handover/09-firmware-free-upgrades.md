# Handover 09 — Firmware Free Upgrades (Parts 1–8)

Date: 2026-12-10
Branch: `firmware-free-upgrades` (branched from `main` at `edd2b4a`; **merged into main at 8fac7a4, not pushed**).

## What was done

All 8 firmware upgrades are implemented in pure C (`*_logic.c/.h`) with PC unit tests and wired into `firmware/logger/logger.ino`, each gated behind a feature flag in `firmware/libraries/PvDaq/src/pv_config.h`:

| Part | Feature | Flag (default) | Pure C module(s) | Key commit |
|---|---|---|---|---|
| 1 | Water guard (NVS daily litre cap + GPIO 39 debounced float switch + `WATER` cmd) | `ENABLE_WATER_GUARD 1`, `HAS_FLOAT 0` | `pv_ctrl_logic.c`, `pv_float_logic.c`, `pv_flow_logic.c` | `4f95bdc` |
| 2 | Daily pump self-test (2 s @ 100 % in `CTRL AUTO`, `PASS`/`CLOG`/`DRY_OR_OPEN`/`JAM`, NVS fault latch until `PUMP RESET`) | `ENABLE_PUMP_SELFTEST 1` | `pv_selftest_logic.c` | `6e98d50` |
| 3 | Per-spray energy & water (`pump_J` from `bus_V * current_A`, `mean_pump_I` appended to `/ctrl_events.csv` v2) | (built into `pv_ctrl_logic.c`) | `pv_ctrl_logic.c` | `6e98d50` |
| 4 | Marker press codes on GPIO 27 (`1` panel cleaned, `2` tank refilled → resets Part 1 litres, `3` shade cloth on → tags AUTO alarm, `4` long hold ≥ 2 s → shade cloth off; `/markers.csv` appends `code,meaning`) | `ENABLE_MARKER_CODES 1` | `pv_marker_logic.c` | `41d3b28` |
| 5 | DS18B20 panel probe cross-check (10-min T1..T5 median comparison, 30-min deviation/stuck flags; CSV v6 → v7 `probe_flag`; PC `analysis/ingest.py` & `control/analyze.py` drop flagged rows) | `ENABLE_PROBE_CHECK 1` | `pv_probe_logic.c`, `pv_log_logic.c` | `41d3b28` |
| 6 | Return-to-trend lockout (steady-state Faiman model `T_exp = Ta + G / U_eff` from `twin/thermal.py` & `CLAUDE.md`, min/max guards, missing-sensor fallback to fixed 15 min) | `ENABLE_WASHOUT 0` | `pv_washout_logic.c`, `pv_ctrl_logic.c` | `41d3b28` |
| 7 | Spray-block scheduler (`/schedule.csv` parser + `ctrl_scheduled()` with `origin = scheduled` + PC generator `python -m control.schedule`) | `ENABLE_BLOCKS 0` | `pv_sched_logic.c`, `pv_ctrl_logic.c` | `41d3b28` |
| 8 | Non-blocking core-0 Wi-Fi task, OTA (`CTRL OFF` only + `pvOutputsOff()` + 60 s rollback confirm), Telegram bot alerts & sunset summary, read-only status web page, gitignored `pv_secrets.h` + `pv_secrets.example.h` | `HAS_WIFI 0` | `pv_wifi_logic.c` (+ `pv_wifi.cpp` when `HAS_WIFI 1`) | `acf854f` |

## Complete `[ASSUMPTION]` table (and what measurement sets each)

All constants live in `firmware/libraries/PvDaq/src/pv_config.h`. None of these has been run on hardware yet.

| Constant | Placeholder value | Part | What sets the real value |
|---|---|---|---|
| `CTRL_MAX_L_DAY` | `4.0f` L | 1 | Actual tank usable volume minus reserve + first spray week (inactive while `FLOW_PULSES_PER_L == 0`) |
| `FLOAT_DEBOUNCE_MS` | `2000` ms | 1 | Bench slosh test with the real tank and float switch |
| `FLOAT_LOW_LEVEL` | `1` (HIGH = low) | 1 | Bench multimeter check of float switch polarity with external ~10 kΩ pull-up on GPIO 39 (keep fail-safe: open wire = `TANK_LOW`) |
| `SELFTEST_UTC_MIN` | `360` (06:00 UTC) | 2 | Morning cleaning / field schedule (default 09:00 Makkah local) |
| `SELFTEST_WINDOW_MIN` | `30` min | 2 | Field reboot margin around scheduled self-test time |
| `SELFTEST_RUN_MS` | `2000` ms | 2 | Bucket test: shortest 100 % run giving stable current and flow pulses |
| `SELFTEST_SETTLE_MS` | `1000` ms | 2 | Bucket test ramp trace (must cover `PUMP_RAMP_MS`) |
| `SELFTEST_I_LOW_A` | `0.20f` A | 2 | Bucket test: 100 % dry-running current vs wet current |
| `SELFTEST_I_HIGH_A` | `1.20f` A | 2 | Bucket test: 100 % normal wet current vs blocked-outlet (jam) current (below `PUMP_I_TRIP_A`) |
| `SELFTEST_FLOW_MIN_LMIN` | `0.30f` L/min | 2 | Bucket test: normal 100 % flow rate vs partially clogged hose (YF-S401 lower spec 0.3 L/min) |
| `SELFTEST_MIN_PULSES` | `5` pulses | 2 | Bucket test: raw pulses in 2 s at 100 % (used only while `FLOW_PULSES_PER_L == 0`) |
| `MARKER_DEBOUNCE_MS` | `40` ms | 4 | Bench check of tactile button bounce on GPIO 27 |
| `MARKER_MIN_PRESS_MS` | `50` ms | 4 | Bench check of shortest intentional tap vs noise glitch |
| `MARKER_WINDOW_MS` | `2000` ms | 4 | Operator comfort test for 1 / 2 / 3 taps on the rig |
| `MARKER_LONG_MS` | `2000` ms | 4 | Operator comfort test for long hold (`shade_cloth_off`) |
| `PROBE_CHECK_S` | `600` s (10 min) | 5 | First logging week (trade-off between fast fault detection and transient shade) |
| `PROBE_FAULT_MIN` | `30` min | 5 | First logging week (must exceed transient cloud/partial-shade duration) |
| `PROBE_DEV_MAX_C` | `3.0f` °C | 5 | Water-bath cross-calibration spread + first logging week across-module gradient |
| `PROBE_MEDIAN_MOVE_C` | `0.0625f` °C | 5 | First logging week (raise if calm nights cause false stuck flags; DS18B20 LSB = 0.0625 °C datasheet) |
| `WASHOUT_U_EFF` | `38.68f` W/(m²·K) | 6 | Fit `T_mod = T_a + G / U_eff` from first logging week (`ENABLE_WASHOUT = 0` until fitted) |
| `WASHOUT_DT_C` | `1.0f` °C | 6 | First logging week thermal-model residual spread |
| `WASHOUT_MIN_LOCKOUT_MIN` | `5` min | 6 | First spray cooling tests (hard floor after spray end) |
| `WASHOUT_MAX_LOCKOUT_MIN` | `30` min | 6 | First spray cooling tests (hard ceiling ≈ 5 τ) |
| `SCHED_GRACE_S` | `60` s | 7 | Field logging loop timing margin (`ENABLE_BLOCKS = 0` until supervisor approves) |
| `SCHED_MAX_BLOCK_MIN` | `15` min | 7 | Supervisor-approved maximum scheduled burst length (≤ `CTRL_MAX_SPRAY_S_DAY`) |
| `WIFI_CONNECT_TIMEOUT_MS` | `10000` ms | 8 | Field Wi-Fi AP association check (`HAS_WIFI = 0` default) |
| `WIFI_RETRY_BACKOFF_MS` | `30000` ms | 8 | Battery/power budget check on 9 Ah AGM when AP is out of range |
| `WIFI_HTTP_TIMEOUT_MS` | `5000` ms | 8 | Field mobile/campus network latency to `api.telegram.org` |
| `WIFI_SUNSET_UTC_MIN` | `900` (15:00 UTC) | 8 | Local Makkah sunset / `DAY_END` (18:00 local) |
| `WIFI_OTA_CONFIRM_MS` | `60000` ms | 8 | Bench OTA boot/rollback test (must exceed one full 10 s sample + SD write cycle) |
| `WiFiClientSecure::setInsecure()` | no CA pin | 8 | Pin Telegram root CA certificate before long-term public deployment |

*(Existing pre-upgrade placeholders `PUMP_D_MIN`, `PUMP_I_DRY_A`, `PUMP_I_TRIP_A`, `FLOW_PULSES_PER_L`, `CTRL_*` remain open in `docs/known-issues.md` until the bucket test.)*

## Verification results

- **PC test suite (`NO_PROXY=127.0.0.1,localhost`):** **823 passed, 1 skipped, 0 failed** (including 14 tests in `test_water_guard.py`, 19 in `test_pump_selftest.py` + `test_ctrl_energy.py`, 12 in `test_batch_b.py`, and 6 in `test_wifi_logic.py`).
- **ESP32 builds (`python firmware/build_all.py`, all 16 targets OK, 0 own warnings):**
  - `logger` (default, `HAS_WIFI=0`): **560,346 B flash (42% of 1.25 MB), 36,968 B RAM (11%)**
  - `logger_pump` (`ENABLE_PUMP=1 HAS_FLOW=1`): **578,417 B flash (44%), 37,176 B RAM (11%)**
  - `logger_pump_float` (`ENABLE_PUMP=1 HAS_FLOW=1 HAS_FLOAT=1 ENABLE_WASHOUT=1 ENABLE_BLOCKS=1`): **582,245 B flash (44%), 39,224 B RAM (11%)**
  - `logger_wifi` (`ENABLE_PUMP=1 HAS_FLOW=1 HAS_FLOAT=1 HAS_WIFI=1`, `PartitionScheme=min_spiffs`): **1,393,122 B flash (70% of 1.9 MB OTA slot), 72,856 B RAM (22%, 254,824 B free)**
  - `logger_bucket` (`BUCKET_TEST=1`): **578,577 B flash (44%), 37,176 B RAM (11%)**

## Exact next steps

1. Run the bench checks in `firmware/BRINGUP.md` §17 (starting with default `logger` for `WATER`, marker codes, and CSV v7 `probe_flag`).
2. Perform the bucket test (`firmware/BRINGUP.md` §14) to replace `FLOW_PULSES_PER_L`, `PUMP_D_MIN`, `PUMP_I_DRY_A`, `PUMP_I_TRIP_A`, and `SELFTEST_*` placeholders.
3. After the first logging week, tune `PROBE_*` and (if desired) fit `WASHOUT_U_EFF` / `WASHOUT_DT_C` before setting `ENABLE_WASHOUT 1`.
4. Only enable `ENABLE_BLOCKS 1` after supervisor approval of scheduled blocks; only enable `HAS_WIFI 1` after copying `firmware/logger/pv_secrets.example.h` → `firmware/logger/pv_secrets.h` (gitignored) and flashing with `PartitionScheme=min_spiffs`.
