# Handover 10 — Post-Merge Docs & Wi-Fi/OTA Safety Fixes

Date: 2026-12-13
Branch: `main` (local commits `53ff10a`, `b429710`, plus this handover commit; **not pushed**).

## What was done

Addressed all review items found after merging `firmware-free-upgrades` into `main` (`8fac7a4`), split into clean local commits:

### Commit 1 (`53ff10a`) — Docs & `.gitignore` cleanup
- **`docs/progress.md`**: removed the duplicate 2026-12-10 NREL audit cleanup entry and table row (merged from both `nrel-dl-cleanup` and `firmware-free-upgrades`), keeping one consolidated entry and row.
- **`handover/09-firmware-free-upgrades.md`**: updated branch status from "not pushed, not merged" to "merged into main at 8fac7a4, not pushed", and replaced `Batch C` in the Part 8 row with commit `` `acf854f` ``.
- **`firmware/BRINGUP.md` §16**: reworded all marker instructions in §16 (Commands table, field-day step 1, and field-day step 3) to match Part 4 marker press codes (`ENABLE_MARKER_CODES 1`): 1 short press after cleaning = `panel_cleaned` (explicitly warning not to press twice within 2 s, since 2 short presses = `tank_refilled` resets the daily litre counter); 3 short presses within 2 s = `shade_cloth_on` (tags next AUTO alarm within 30 min as `controlled`); long hold ≥ 2 s = `shade_cloth_off`.
- **`.gitignore`**: added `data/raw/` so raw logger CSVs stay local and are backed up separately with `SHA256SUMS` (`docs/paper/05-daily-logging-and-cleaning.md` unchanged).

### Commit 2 (`b429710`) — Wi-Fi/OTA safety (`HAS_WIFI=1` builds only; default build unchanged)
- **Active 60 s OTA rollback guard**: added `extern "C" bool verifyRollbackLater() { return true; }` inside `#if HAS_WIFI` in `firmware/logger/logger.ino` (placed immediately above `setup()`). Confirmed in `out/firmware_build/logger_wifi/sdkconfig` that `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y` (line 285) and `CONFIG_APP_ROLLBACK_ENABLE=y` (line 3380). Verified via `xtensa-esp32-elf-nm` that `logger_wifi/logger.ino.elf` links strong `T verifyRollbackLater` while default `logger/logger.ino.elf` keeps weak `W verifyRollbackLater`.
- **Refuse OTA with empty `PV_OTA_PASSWORD`**: added pure-C `wifi_ota_password_ok(const char *ota_pass)` and updated `wifi_ota_allowed(int ctrl_mode, int pump_active, const char *ota_pass)` in `firmware/libraries/PvDaq/src/pv_wifi_logic.c/.h`. Updated `updateOtaGate()` in `pv_wifi.cpp` to pass `g_creds.ota_pass` and always set the password before `ArduinoOTA.begin()`. Added one clear boot Serial line in `logger.ino` (`#if HAS_WIFI`) when `PV_OTA_PASSWORD` is empty explaining that OTA is disabled and why. Bound `wifi_ota_password_ok` and updated `wifi_ota_allowed` in `control/clib.py`, and added unit + wiring tests in `tests/test_wifi_logic.py`.
- **Docs updated**: `docs/decisions.md`, `docs/known-issues.md`, and `firmware/BRINGUP.md` §17 row 8 (OTA bench check now explicitly includes testing `PV_OTA_PASSWORD ""` at boot and flashing a deliberately crashing build over OTA to confirm automatic bootloader rollback).

## Decisions made and why

1. **`extern "C"` linkage on `verifyRollbackLater()`**: Arduino-ESP32 3.3.8 declares and defines `bool verifyRollbackLater() __attribute__((weak))` in C (`esp32-hal-misc.c`) with no `extern "C"` declaration in core headers (Espressif's own `RainMaker/src/RMaker.cpp` also writes `extern "C" bool verifyRollbackLater()`). Without `extern "C"`, C++ name mangling in `.ino` produces `_Z19verifyRollbackLaterv` and leaves the weak C symbol active, silently defeating rollback. Placing it right above `setup()` also avoids Arduino's `.ino` auto-prototype preprocessor emitting prototypes before `enum Stage`.
2. **Pure-C password gate in `pv_wifi_logic.c`**: keeps the entire OTA enable rule (`CTRL_OFF && !pump_active && non-empty password`) in one PC-testable C function (`wifi_ota_allowed`) plus `wifi_ota_password_ok` for the boot Serial message, matching the repo's `*_logic.c` pattern.
3. **Keep `data/raw/` gitignored**: raw 10 s logger CSVs grow to tens of MB and belong in external backups verified by `SHA256SUMS` (`docs/paper/05`), matching `data/external/`.

## Files changed

- Commit 1 (`53ff10a`):
  - `.gitignore`
  - `docs/progress.md`
  - `firmware/BRINGUP.md`
  - `handover/09-firmware-free-upgrades.md`
- Commit 2 (`b429710`):
  - `control/clib.py`
  - `docs/decisions.md`
  - `docs/known-issues.md`
  - `firmware/BRINGUP.md`
  - `firmware/libraries/PvDaq/src/pv_wifi.cpp`
  - `firmware/libraries/PvDaq/src/pv_wifi_logic.c`
  - `firmware/libraries/PvDaq/src/pv_wifi_logic.h`
  - `firmware/logger/logger.ino`
  - `tests/test_wifi_logic.py`
- Handover commit:
  - `handover/10-post-merge-fixes.md`
  - `docs/progress.md`

## Verification

- **PC pytest suite (`NO_PROXY=127.0.0.1,localhost`):** `824 passed, 1 skipped, 612 warnings in 1251.64s (0:20:51)` (0 failed; +1 new test in `tests/test_wifi_logic.py`).
- **ESP32 builds (`python firmware/build_all.py`):** **16/16 targets OK, 0 own warnings, 0 library warnings**:
  - `logger` (default, `HAS_WIFI=0`): **560,346 B flash (42%), 36,968 B RAM (11%)** (unchanged)
  - `logger_wifi` (`HAS_WIFI=1`, `PartitionScheme=min_spiffs`): **1,393,466 B flash (70%), 72,856 B RAM (22%)**
- **ELF symbol check (`xtensa-esp32-elf-nm`):** `logger_wifi` has strong `T verifyRollbackLater`; default `logger` stays weak `W verifyRollbackLater`.

## Open questions

- **Hardware verification still pending:** neither the default `logger` upgrades nor `logger_wifi` OTA rollback / empty-password lockout have run on an ESP32 board yet.
- **Unchanged `[ASSUMPTION]` placeholders:** pump/flow/self-test/control-loop/Wi-Fi thresholds remain `[ASSUMPTION]` pending the bucket test (`firmware/BRINGUP.md` §14) and first logging week.
- **Project-level open items** (`docs/STATUS.md` §6, `docs/known-issues.md`) remain unchanged.

## Exact next step

1. Push local `main` and remove the merged local worktree and branches:
   ```
   git push origin main
   git worktree remove .claude/worktrees/nrel-dl-cleanup
   git branch -d firmware-free-upgrades nrel-dl-cleanup
   ```
2. Run the bench checks in `firmware/BRINGUP.md` §17 (including the `logger_wifi` empty-password boot check and deliberate-crash OTA rollback test) and perform the bucket test (`firmware/BRINGUP.md` §14) to replace the `[ASSUMPTION]` pump and flow thresholds.
