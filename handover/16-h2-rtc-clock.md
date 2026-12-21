# 16 - Logger RTC clock fixes H2(a)–(d) (branch `h2-rtc-clock`, from main `ce94139`)

Date: 2026-12-21. Local Windows worktree `C:\Users\asems\pv-project-wt\h2-clock` (`C:\Users\asems\pv-project` left untouched). Nothing pushed; nothing flashed.

## Goal and "Done when"
Fix all four firmware/pipeline parts of `docs/LOGGER_FIELD_AUDIT.md` section H2 (DS3231 clock handling) without changing default logger behaviour outside those four fixes:
- (a) Eliminate the RTClib `lostPower()` latch bug by reading DS3231 status register `0x0F` directly with byte-count checks on every row.
- (b) Reject a stopped RTC clock (unchanged timestamp after >= 5 s uptime), logging `"rtc_stopped"` and setting a new status bit on 2+ consecutive frozen rows.
- (c) On a failed RTC bus read when a valid base time exists, write the estimated UTC (`pvlog_time_at`) plus a new `"time estimated"` status bit so rows stay dated and detectors keep running, and preserve the bit through `data/schema.py`, analysis, and SCADA.
- (d) Persist the last accepted UTC time in NVS at most once per hour and log an event at boot showing how far the RTC is from it, without ever auto-correcting the RTC from NVS.

Done when: each fix is committed separately with PC test(s) that FAIL before the fix and PASS after, full `python -m pytest -q` passes, default `logger` compiles cleanly with `arduino-cli` (`esp32:esp32:esp32wrover`), and `docs/LOGGER_FIELD_AUDIT.md`, `docs/progress.md`, and this handover are updated.

## What was done (4 separate fix commits + docs commit)

1. **H2(a) — `fd817aa`: Read DS3231 status register `0x0F` directly on every row, drop `lostPower()`**
   - `firmware/libraries/PvDaq/src/pv_ds3231.h`, `pv_ds3231.cpp`: added `PvDs3231::readStatus(uint8_t &reg)` doing `beginTransmission(0x68)` -> `write(0x0F)` -> `endTransmission(false) == 0` -> `requestFrom(0x68, 1) == 1` -> `read()`.
   - Removed `rtc_.lostPower()` completely. Both `begin()` and `read()` call `readStatus(sr)` and set `timeValid = (sr & 0x80u) == 0u`. A failed status read returns `PvStatus::ReadError` without modifying `timeValid`.

2. **H2(b) — `1e358f1`: Reject stopped RTC clock (>= 5 s), log `rtc_stopped` and set `ST_RTC_STOPPED`**
   - `firmware/libraries/PvDaq/src/pv_status.h`, `data/schema.py`, `scada/model.py`, `docs/scada/tag-list.md`: added `ST_RTC_STOPPED` (`1u << 10`, value 1024), SCADA status text, health/detail support, and Priority-1 `AlarmDef("RTC_STOPPED", ...)`.
   - `firmware/libraries/PvDaq/src/pv_log_logic.h`, `pv_log_logic.c`: added `RTC_STOPPED_MS = 5000u` and `rtc_stopped_run` / `rtc_stopped_logged` state on `pvlog_t`. In `accept_time()`, if `unix_s == L->base_unix` after `(int32_t)(ms - L->base_ms) >= 5000` (or matches a pending `cand_unix` after >= 5000 ms), the reading is rejected. Two or more consecutive frozen rows set `ST_RTC_STOPPED` and queue one `"rtc_stopped"` event per outage; when the clock advances again, the state resets cleanly.

3. **H2(c) — `8db4920`: Estimate UTC from uptime on failed RTC read (`ST_TIME_ESTIMATED`) and preserve in schema/analysis/SCADA**
   - `firmware/libraries/PvDaq/src/pv_status.h`, `data/schema.py`: added `ST_TIME_ESTIMATED` (`1u << 11`, value 2048).
   - `firmware/libraries/PvDaq/src/pv_log_logic.c` (`pvlog_read`): when `!read_ok` (I2C/read failure) and a valid base time exists with non-negative uptime delta (`(uint32_t)(r->uptime_ms - L->base_ms) < 0x80000000u`), fills `r->unix_s` via `pvlog_time_at()`, sets `r->have_time = 1`, and sets `ST_TIME_ESTIMATED` (instead of empty date + `ST_RTC_INVALID`, while `sens_fail` bit `rtc` and `f_rtc` still count the failed read). Without a base time — or on `!valid` (`OSF=1`), rejected jump, or stopped clock — behaviour stays empty date + `ST_RTC_INVALID`.
   - `analysis/ingest.py`, `analysis/daily_report.py`: `_row_times()` marks `TIME_ESTIMATED` rows `time_source = "estimated"` and prefers true RTC rows as the `boot_start` anchor; `localise_and_segment()` and `daily_report.py` treat `time_source in ("rtc", "estimated")` as timed rows so PC detectors keep running identically to the board; `sensor_checks()` surfaces `TIME_ESTIMATED` in Logger health.
   - `scada/ingest.py`, `scada/historian.py`, `scada/model.py`, `docs/scada/tag-list.md`: `RowParser.parse()` preserves `time_source = "estimated"` without overwriting `anchor_ms`; `model.py` adds `ST.TIME_ESTIMATED` tag, health `"warn"`, detail text, and Priority-3 `AlarmDef("TIME_ESTIMATED", ...)` (tag list regenerated: 48 tags, 19 alarms).
   - `tests/test_logger_robustness.py`: updated `test_a_row_without_time_goes_to_the_file_of_the_last_row_that_had_one` to set `rig.rtc_valid = False` (instead of `rig.rtc.present = False`, which now writes an estimated time) so the test still verifies untimed row file routing.

4. **H2(d) — `06eff3e`: Persist last accepted UTC in NVS (<= 1/h) and log RTC drift at boot**
   - `firmware/libraries/PvDaq/src/pv_log_logic.h`, `pv_log_logic.c`: added `PVLOG_NVS_SAVE_INTERVAL_S = 3600u`, `pvlog_boot_rtc_check(L, nvs_unix_s, rtc_ok, rtc_valid, rtc_unix_s)`, and `pvlog_nvs_take_save(L, now_ms, &unix_s_out)`.
   - `pvlog_boot_rtc_check()` queues one `"rtc_boot"` event comparing the boot RTC against NVS `"last_utc"` (reporting signed `+`/`-` seconds offset, or dead-battery/unreadable/no-saved notices) and **never** seeds `base_valid` or modifies the RTC.
   - `pvlog_nvs_take_save()` returns 1 at most once per 3600 s of uptime within a boot, and across rapid reboots requires >= 3600 s elapsed since the NVS-loaded UTC before writing again; never saves unaccepted or estimated timestamps.
   - `firmware/logger/logger.ino`: tracks `nvs_ready`, calls `pvlog_boot_rtc_check()` in `setup()` using `nvs.getUInt("last_utc", 0)` and `rtc.read()`, and calls `pvlog_nvs_take_save(&plog, row.uptime_ms, &nvs_t)` -> `nvs.putUInt("last_utc", nvs_t)` in `sample()`. Never calls `rtc.set()`.
   - `firmware/tools/logger_sim.py`: bound `pvlog_boot_rtc_check` and `pvlog_nvs_take_save` on the ctypes handle.

5. **Docs & handover commit:** updated `docs/LOGGER_FIELD_AUDIT.md` (H2 marked `[FIXED]`, 69 shifted `file:line` refs verified with 0 bad, M5 noted as partially addressed by PR #8), `docs/known-issues.md`, `docs/progress.md`, and this file.

## Decisions and why
- **Stopped-clock check (`unix_s == base_unix` at `>= 5000 ms`) instead of `unix_s <= base_unix`:** existing firmware mutation test (`tests/test_firmware_mutation_kills.py`) verifies that a `-60 s` backward correction is still accepted; checking equality after >= 5 s catches a frozen oscillator/register cleanly without breaking backward-step tolerance.
- **Estimated UTC only on bus/read failure (`!read_ok`), not on `!valid` or rejected jumps/stopped clocks:** preserves jump-rejection tests and allows `analysis/ingest.py` to rebuild stopped-clock rows cleanly while keeping rows dated and on-board detectors running through transient I2C/RTC read failures.
- **Pass `row.uptime_ms` (not post-row `millis()`) to `pvlog_nvs_take_save()`:** row 0 runs the 1-Wire unknown-ROM scan (~105 ms), which would otherwise delay the 1-hour save by one 10 s row; using the exact `row.uptime_ms` grid saves cleanly at row 0, row 360 (+3600 s), row 720 (+7200 s).
- **`df.attrs` keys left unchanged in `analysis/ingest.py`:** `tests/test_logger_format.py` and `tests/test_audit_ingest_sentinels.py` assert exact key sets on `df.attrs`; estimated rows are tracked via `time_source == "estimated"` and `status` bit `TIME_ESTIMATED`.
- **`TIME_ESTIMATED` SCADA alarm is Priority 3 (low) and `RTC_STOPPED` is Priority 1 (high):** `tests/test_scada_notify.py` verifies P1/P2 page Telegram and P3 does not — a stopped clock is urgent, whereas single-row estimated timestamps during a transient bus glitch should warn in the HMI without paging.

## Tests (`tests/test_h2_rtc_clock.py`)

Each test was run against the pre-fix code first to verify it FAILED, then re-run after its fix to verify it PASSED:

| Fix | Test (`tests/test_h2_rtc_clock.py`) | Before -> After |
|---|---|---|
| (a) Latch bug | `test_fix_a_ds3231_failed_status_read_never_latches_time_invalid` | FAIL (`begin()` returned 1 on NACK & `lostPower()` latched `timeValid=0`) -> PASS |
| (a) Latch bug | `test_fix_a_ds3231_reads_0x0f_every_row_without_lostpower` | FAIL (`lostPower()` called once, `read()` never read reg `0x0F`) -> PASS |
| (b) Stopped clock | `test_fix_b_stopped_rtc_frozen_60_rows_rejected_and_logged` | FAIL (60 repeated timestamps accepted, no `rtc_stopped` event, no bit) -> PASS |
| (b) Stopped clock | `test_fix_b_stopped_rtc_respects_5s_uptime_threshold` | FAIL (`r2.have_time == 1` at 5000 ms with same timestamp) -> PASS |
| (c) Time estimated | `test_fix_c_failed_rtc_read_with_base_writes_estimated_time_and_keeps_detectors_running` | FAIL (row 2 had empty `date == ''` & detectors skipped) -> PASS |
| (c) Time estimated | `test_fix_c_time_estimated_bit_preserved_in_schema_analysis_and_scada` | FAIL (`TIME_ESTIMATED` missing from `STATUS_BITS`, readers/SCADA) -> PASS |
| (d) NVS boot drift | `test_fix_d_nvs_saves_at_most_once_per_hour_and_never_saves_unaccepted_time` | FAIL (`pvlog_nvs_take_save` absent) -> PASS |
| (d) NVS boot drift | `test_fix_d_boot_logs_rtc_drift_from_nvs_without_autocorrecting` | FAIL (`pvlog_boot_rtc_check` absent) -> PASS |

Full PC suite (`C:\Users\asems\pv-project\.venv\Scripts\python.exe -m pytest -q`, `NO_PROXY=127.0.0.1,localhost`):
- **Baseline (`origin/main` `ce94139`):** 919 passed, 4 skipped, 0 failed (10m 42s)
- **After H2(a)–(d) (`06eff3e`):** **929 passed, 4 skipped, 0 failed** (8m 46s; +8 new tests in `tests/test_h2_rtc_clock.py`, +2 parametrized alarm tests in `tests/test_scada_notify.py` for `RTC_STOPPED` and `TIME_ESTIMATED`)

## Firmware build (`arduino-cli`, `esp32:esp32:esp32wrover`, `--warnings all`)

| Build | Flash (of 1,310,720 B) | RAM (of 327,680 B) | Own warnings |
|---|---:|---:|---:|
| `main` (`ce94139`) default `logger` | 561,150 B (42%) | 36,976 B (11%) | 0 (4 third-party OneWire) |
| `h2-rtc-clock` (`06eff3e`) default `logger` | 562,630 B (42%) | 36,992 B (11%) | 0 (4 third-party OneWire) |
| **Delta vs `main`** | **+1,480 B** | **+16 B** | **0** |

## Files changed (cumulative on `h2-rtc-clock`)
- Firmware: `firmware/libraries/PvDaq/src/pv_ds3231.h`, `pv_ds3231.cpp`, `pv_status.h`, `pv_log_logic.h`, `pv_log_logic.c`, `firmware/logger/logger.ino`, `firmware/tools/logger_sim.py`
- Schema / analysis / SCADA: `data/schema.py`, `analysis/ingest.py`, `analysis/daily_report.py`, `scada/historian.py`, `scada/ingest.py`, `scada/model.py`, `docs/scada/tag-list.md`
- Tests: `tests/test_h2_rtc_clock.py` (new), `tests/test_logger_robustness.py`
- Docs: `docs/LOGGER_FIELD_AUDIT.md`, `docs/progress.md`, `docs/known-issues.md`, `handover/16-h2-rtc-clock.md` (new)

## Open questions / bench checks
- Hardware checks from H2 remain open until the rig is on the bench: verify a fresh LIR2032 backup cell (measure at each visit), inspect the DS3231 temperature grade, and verify `rtc_boot` event output across a real power cycle and brief RTC disconnect.
- Optional NTP sync when `HAS_WIFI 1` is not part of this branch.

## Exact next step
Review commits on `h2-rtc-clock`, push / open a PR when ready, then move to the next audit item (H3: interrupt-driven marker button edge capture).
