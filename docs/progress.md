# Progress

Short log, newest first. One short entry per finished job. Older details live in handover/.

## 2026-12-27 — The rooftop page shows its 3D view sooner (`rooftop-fast-open`, from main `1c7ae73`)
- `/rooftop` built its 15 shader programs one after another and stalled on each. They are built together now
  (`compileAsync`), textures are drawn meanwhile, and one unused reflection map at start-up is gone. `/` was already fast.
- On the laptop, plugged in, Chrome, right after a fresh start, navigation to the roof on screen, old → new, median
  (worst), 10 paired runs: new tab 0.49 (0.80) → 0.45 (0.52) s; restarted Chrome 0.95 (1.06) → 0.87 (1.00) s; Chrome that
  never saw the page 1.31 (1.99) → 0.92 (1.42) s, 8 of 10 under 1 s. The 2.6 s camera fly-in after it is kept.
- `start-scada.bat` retries every 0.2 s, not 1 s: the browser opens 2.6 s after the double-click, not 3.4 s. The server
  alone takes 2.2 s to start, so under 1 s from the double-click needs a server that is already running.
- Same page text and same 3D pixels as before (`?intro=0`). At low battery both versions were slower, often over 1 s.
- The browser tests of `/rooftop` need Node Playwright, and `PYTHONUTF8=1` on Windows (their output is read as cp1252).

## 2026-12-25 — RTC edge, jump+freeze, and slow-card event budget fixed before roof logging (`roof-group3`, from main `1c7ae73`)
- `syncRtcEdge()` (`logger.ino`, new `pvlog_edge_ok()` in `pv_log_logic.c`): previously accepted any RTC second change
  without range check, loop `rtc.timeValid` re-check, or agreement with `plog`'s accepted time (one bad read could
  corrupt `/markers.csv` and `/pump_log.csv`). Now requires an accepted time base, `[2025..2100)`, exact `+1 s` edge
  within `±3 s` of `plog`, `rtc.timeValid` inside the loop, and a back-to-back confirm read; otherwise the older good
  anchor stays. A confirmed clock jump re-syncs the anchor immediately.
- `accept_time()` (`pv_log_logic.c`): a jumped-then-frozen RTC cleared `cand_valid` on `stuck_cand`, making
  `rtc_stopped_run` oscillate `0, 1, 0, 1` so `ST_RTC_STOPPED`/`rtc_stopped` never fired and a `+90 s` frozen time could
  be accepted once uptime caught up. Keeping `cand_valid` on `stuck_cand` reports `ST_RTC_STOPPED` + `rtc_stopped`,
  accepts no frozen time, and still accepts a real confirmed clock correction.
- `pvlog_commit()` (`pv_log_logic.c`, new `EVENT_FLUSH_BUDGET_MS = 1000` `[ASSUMPTION]` in `pv_config.h`, default
  `PVLOG_EVENT_BUDGET_MS = 1000u` in `pv_log_logic.h`): bounded per-row event writes (at least 1 event/row; stops once
  elapsed + slowest write exceeds budget; store notices wait in `S->notice` while `L->events` is full). At 3 s/write a
  9-sensor failure burst hit the 30 s watchdog before (`86.9 s` on fake board; `55.0 s` cycle in `logger_sim`); now no
  watchdog reset and all events drain in FIFO order across later rows. Deferred events keep the uptime (`ev_ms` /
  `ev_has_ms` per slot) and UTC date/time of the row they came from instead of the later write time (including `millis()
  == 0` and reused slots; boot events still get Row 0's date). Waiting events sit in RAM: if the 16-slot queue fills,
  newer events increment `ev_missed` (`events_missed` once drained); if power is cut while waiting, unsaved RAM events
  are lost.
- Checked on the simulated board (`pc_board.py` + `tests/changed.py`: 723 passed, 6 skipped, 0 failed across 39 test
  files, after re-running the known Windows SQLite flake in `test_scada_together.py`) and compiled all 5 ESP32 logger
  builds with 0 own warnings (`logger`: `569,770 -> 570,410 B` flash, `+640 B`, `38,320 -> 38,408 B` RAM, `+88 B`). Not
  yet run on a real board.

## 2026-12-24 — Pump faults fixed before a pump is connected (`pump-group2`, from main `6004bde`)
- `PUMP OFF` with a space or tab around it was ignored and the pump kept running. Blanks no longer count, in any command.
- With the two current wires of the pump's INA226 swapped, a blocked pump stopped after 13 s instead of 0.1 s. The
  over-current check looks at the size of the current now, and the `TRIP` line says that the wires are swapped.
- One failed transfer could leave that INA226 on one short sample for the rest of the run. Its settings are read back at
  every reading now; `tests/test_ina226_driver.py` lets every transfer fail once: 266 wrong currents before, 0 now.
- Daily self-test: the card and the RTC edge ran into its 2 s (pump on for up to 13 s; false `DRY_OR_OPEN` with the card
  out). It starts after the row now, and rows and marker lines wait for it.
- No limit changed. BRINGUP §4, §11, §14, §16, §17: first `PUMP RESET`, swapped wires, 22 columns, arms for the self-test.
  Not yet run on a board or with a pump.

## 2026-12-24 — One routine to check a change (`verify-skill`)
- `.claude/skills/verify/SKILL.md`: watch the change work on the simulated board, run the tests for it, build it, then say
  what only the real board can show. Tried once: with the over-current stop taken out on purpose, its pump run shows no trip.
- `python firmware/tools/pc_board.py "run 60000"` runs the real logger on the simulated board by hand.

## 2026-12-23 — Air sensor and bench guide before the first bench check (`bench-group1`, from main `0bb3447`)
- BME280/BMP280: one failed read at the start left a wrong factory calibration until the next restart (air temperature wrong,
  but normal-looking), and a failed humidity read was logged as 100 %. The calibration is checked at the start now and
  every measurement is read twice; if the two differ, the row has no air values and the sensor is started again.
- `tests/test_bme280_driver.py` lets every single I2C transfer fail once: no wrong value left. Not yet built for the ESP32,
  not yet run on a board.
- BRINGUP §5, §10 and §17 part 5b say what the program does: with one back sensor out, `p` is empty for 10 min.
- The rest of the review of 2026-12-23 (pump, clock, slow card) is open.

## 2026-12-23 — The logger keeps and labels all it can (`logger-field-faults`, from main `2701987`)
- Before Campaign 1 the real `logger.ino` ran on a PC, on the fake board, with card, flash, clock, sensors and supply
  failing. Fixed from the audit: H3, M2, M3, L2, L8, L9, parts of L6, and faults that nobody knew (M7, M8, M9, L14 and
  smaller ones).
- Marker button: 8.8 % of the codes were lost or saved as another one, because nobody looked at the button for about
  1 s of every row. An interrupt notes every edge now: 5,157 of 5,157 right, at the right time, also while the clock
  chip does not answer. Press for half a second: the interrupt waits while the internal flash erases a block.
- Buffer: a card that refuses writes for 11 h cost 2,600 rows, now none (14 h: 3,687, now the 988 that no longer fit).
  An internal flash that answers badly for a while costs only the lines it refuses in that time.
- **The SD library of the core says "written" when the card refused a block** (M8): the row was gone and nothing told
  it. `pv_sdcard.cpp` reads every block back now. In 176 places, one refused block each: no row missing.
- One damaged file on a good card held up every other file. Its lines go to `/NAME_2.csv` now (event `file_bad`), and
  the PC programs read both files. **Copy everything that is on the card**, not only the day files.
- A damaged internal flash can no longer restart the board for ever (M9; the first repair of this branch had made that
  possible). It is formatted once, told by `ring_formatted`.
- `T_encl` said 17.00 °C when its read failed, now nothing. A good back sensor was called "stuck" 2 min after the clock
  chip came and went, now not before 30 min. 24.8 days after a clock chip died the dates jumped back by 49.7 days; now
  such a row has no date.
- On the PC: a press or a control event that is on the card twice counts once; a damaged or half line hides no whole
  one, stops no program and makes up no press. The daily report adds up the rows lost in all outages of a day.
- Five reviewers who had not seen the work looked at storage, flash and card chips, PC programs and instructions. On a
  bench made of the real LittleFS and SD library code, with made-up faults that are far more frequent than real ones, `main`
  lost 21 % of the rows without telling it, the first version of this branch (`f02cf97`) 15 %. Now 0.01 % on the same days;
  at most 0.5 % on others, in a flash that had to be formatted. What is given up otherwise is told (`ring_dropped`), except
  when card **and** flash are dead at a restart.
- A cloned back sensor that never shows 12 bit had its EEPROM written every minute (L5); now once per start.
- Three points that were open for want of a board, read in the sources or tried on the PC: the ESP32's own I2C driver frees
  a hung bus (M4), no memory is lost in a long outage (L10), the slowest storage step of a row takes 4.3 s of the
  30 s of the watchdog (L11).
- Instructions: how to see in two rows that the logger is fine (docs/paper/05 §2a), what to copy and when a card may be
  cleared, and a check to do **before** a laptop is plugged in while the 5 V converter runs (BRINGUP, "Before logging").
- A reader who had not seen the work then followed the instructions step by step on the PC. New from that: a spare card
  goes along, what to do when a row has no time or the card refuses, lamp off in the evening, one sheet line for every
  press in their order. Lines in another order gave wrong excluded periods and no message: the program now tells when a
  time on the sheet is more than 3 min from its press (`SHEET_TIME_TOL_MIN`, [ASSUMPTION]). Files of several cards can
  be in one folder (`_2` to `_9`).
- Wi-Fi build (`HAS_WIFI 1`, not in use yet): a message to the phone that did not get through was lost, and so was always
  the one that `setup()` had, "the pump stays stopped". It is kept and tried again now. After 25 days of Wi-Fi the
  logger would not have connected again for up to 25 days once the network went. `tests/test_wifi_task.py` runs the
  real `pv_wifi.cpp` on the PC.
- Checks: 300 random days of 12 h with all storage faults mixed (1,350,659 rows, 9,223 presses), nothing lost that card
  or flash could take; every storage call of 16 typical outages failing once in every way (20,004 runs of a checker that
  a reviewer wrote), no line lost without being counted; one refused operation at each of 700 places of the internal
  flash cost at most the line of that moment and the next, and four times one restart; 138,252 rows with failing sensors
  and clock, no wrong value; 218 deliberately broken versions, all noticed by the tests.
- All five logger versions compile, with no warning from our own files (`logger`: 569,006 B of flash, +6,192, and
  38,312 B of RAM, +1,296); the tests pass on Windows and Linux. Not run on a board yet.
- `pv_config.h` and the columns of the row file are unchanged. Not run on a board: BRINGUP §9 has a bench check of about
  20 minutes. What is left is in docs/known-issues.md.

## 2026-12-22 — A bad back sensor no longer counts in the reports (`daily-report-bad-sensor`)
- The daily report, the 08:00 Telegram message (`scada/notify.py`) and the Power BI table leave out a back sensor that
  gives no value or that the logger marks, as the SCADA tile does, and for the whole day one that was more than 3 °C
  from the median of the five for 20 min or more (`config.PROBE_OFF_C`, `PROBE_OFF_S`, [ASSUMPTION]). The logger's mark
  comes 20 to 40 min late, or never when a loose sensor comes and goes. Board and live tile are unchanged.
- Checked on SYNTHETIC days with the board's own C code. 120 days with one bad sensor: maximum, time above 60 °C and
  number of spikes exactly as without it on every day (before: 63 to 400 spikes per kind of fault for 64 real ones). 480 days with
  five good sensors: none left out.
- New tile "Module above 60 °C" and a line in the message. With 5 min or more not measured, a maximum or a sum reads
  "≥" / "at least" and the time "not seen". `summary.json`: `t_mod_hot_s`, `t_mod_without`, `missing_s`.
- A day without any usable back sensor is a PROBLEM and reads "no data"; it used to read "0 spikes".
- A report sent at noon says "so far" and no longer holds back the one of the evening. A run between midnight and 06:00
  is about the day that ended.
- The page: no text prints over another one, over a tile or off the page any more; a test renders the fullest page and
  measures every text. A sensor that is left out is drawn dotted.
- A fresh reviewer looked twice (12 findings, all fixed); the whole-day rule by distance is newer than the second look.
  Nothing here has seen a day of real data yet.

## 2026-12-22 — A pump stop survives every reset (`pump-trip-latch`, from main `393cdf7`)
- The fault: a reset cleared a trip and the no-flow stop while `CTRL AUTO` came back from NVS, so the next alarm
  sprayed again without `PUMP RESET`. Reproduced with the unchanged program, with two more ways: the daily self-test
  ran after a no-flow stop, and an AUTO that a boot had refused came back at a later boot.
- New rule: the flash says "running" before the pump may start (`pump_latch` in `pv_pump_logic`), and no successful
  write means no start. So a reset or power cut while it runs is a stop too. Trips, the no-flow stop and the self-test
  fault are in the same record; a missing or damaged record is a stop. Only `PUMP RESET` clears them.
- Also fixed (older, found by a fresh reviewer): no flow is noticed later in a spray too (one pulse used to be
  enough); a typed `PUMP` is refused while any stop stands; a slow card no longer delays an over-current trip (1.6 s
  at 400 ms per write before, 0.1 s now, on the PC board).
- The price: after a power cut during a spray, and once at the first start of a pump build, AUTO waits for a typed
  `PUMP RESET`.
- `firmware/tools/pc_board.py` runs the real `logger.ino` on a PC with a fake board; `tests/test_logger_on_pc.py` uses
  it. Random days with faults, commands and power cuts: old program 30 bad days of 150, new one 0 of 1,250. 15
  deliberately broken versions: all noticed.
- All five logger builds compile, 0 own warnings: `logger` 562,626 -> 562,814 B flash (42 %), 36,992 -> 37,016 B RAM
  (11 %); `logger_pump` 582,621 / 37,264 B. The first build showed one text cut off in the event log (127 characters);
  a test now reads the longest ones. The pump tests also pass on Windows (132, from Git Bash and PowerShell).
- Defaults and `pv_config.h` unchanged, `ENABLE_PUMP` still 0. Not run on a board: bench check in BRINGUP §11; what is
  left is in docs/known-issues.md.

## 2026-12-22 — Shorter working rules and faster checks (`claude-workflow`)
- `CLAUDE.md` holds only the working rules (115 lines, was 346). The physics, hardware and simulation numbers moved
  to `docs/design-basis.md`. Rules for firmware and for scoring load only with those files (`.claude/rules/`).
  `AGENTS.md` gives Antigravity the same rules; until now it read none of them.
- One session takes a whole job: the step workflow and the "For MAIN" summaries are dropped (STATUS §1).
- `python tests/changed.py` runs the tests that use the changed files, `--full` the whole suite in parallel. A passed
  run prints a `--since` that leaves out what already passed.
  Checked against the files each test really opens (1,931 of 1,931 picked) and the C sources each test compiles
  (332 of 332).
- `tests/conftest.py`: one maths thread per process. Whole suite on a 4-core Linux container with 4 workers:
  8 min 46 s before, 4 min 37 s and 3 min 17 s in two runs after, same results (929 passed, 3 skipped, 1 known failure).
- Replayed on the last 157 commits, `changed.py` would have run 20 % of the test time of the whole suite.
- New reviewer agent `.claude/agents/fresh-eyes.md` for anything people will see.
- `.claude/settings.json`: Claude Code asks before a push to `main`, a flash of the board, or a run that scores
  TEST days.
- Four fresh reviewers and three trial jobs tried the rules. Found on the way: a reboot clears a pump trip
  (docs/known-issues.md).

## 2026-12-21 — Logger RTC clock handling fixes H2(a)–(d) (`h2-rtc-clock`, from main `ce94139`)
- Four separate fixes for `docs/LOGGER_FIELD_AUDIT.md` section H2, each committed with PC tests that fail before the fix and pass after (`tests/test_h2_rtc_clock.py`, 8 tests):
  - **H2(a) (`fd817aa`):** `pv_ds3231.cpp/.h` drops RTClib `lostPower()` (uninitialised byte on failed read) and reads DS3231 status register `0x0F` directly with byte-count check in both `begin()` and `read()` on every row; a failed status read returns `ReadError` and never latches `timeValid` false.
  - **H2(b) (`1e358f1`):** `pv_log_logic.c` (`accept_time`) rejects an RTC timestamp that did not advance after >= 5 s of uptime; 2+ consecutive frozen rows log one `rtc_stopped` event and set `ST_RTC_STOPPED` (bit 10, `data/schema.py`, SCADA P1 alarm, `docs/scada/tag-list.md`).
  - **H2(c) (`8db4920`):** `pv_log_logic.c` (`pvlog_read`) writes the estimated UTC from `pvlog_time_at()` with `ST_TIME_ESTIMATED` (bit 11) on a failed RTC bus read whenever a valid base time exists, keeping rows dated and detectors running; preserved in `data/schema.py`, `analysis/ingest.py` (`time_source = "estimated"`), `analysis/daily_report.py`, and SCADA (P3 alarm, `tag-list.md` now 48 tags / 19 alarms).
  - **H2(d) (`06eff3e`):** `pv_log_logic.c` + `logger.ino` persist last accepted UTC in NVS (`"last_utc"`) at most once per hour (`pvlog_nvs_take_save`, 3600 s) and log an `rtc_boot` event at boot with the signed RTC offset from NVS (`pvlog_boot_rtc_check`); never auto-corrects the RTC from NVS.
- Default `logger` build (`esp32:esp32:esp32wrover`): `561,150 -> 562,630 B` flash (`+1,480 B`, 42%), `36,976 -> 36,992 B` RAM (`+16 B`, 11%), 0 own warnings. Nothing flashed; nothing pushed.
- Tests: full PC suite **929 passed, 4 skipped, 0 failed** (vs `919 passed, 4 skipped, 0 failed` on `main`: +8 in `tests/test_h2_rtc_clock.py`, +2 parametrized alarm tests in `tests/test_scada_notify.py`).
- Docs: updated `docs/LOGGER_FIELD_AUDIT.md` (H2 marked fixed, 69 shifted `file:line` refs verified, M5 noted as partially addressed by PR #8), `docs/known-issues.md`, and wrote `handover/16-h2-rtc-clock.md`.

## 2026-12-22 — ESP32 detectors on the good probes (`claude/board-probe-rule-1797858188`, stacked on PR #6)
- Board = PC rule: `probe_detector_inputs` (pv_probe_logic.c), `MIN_GOOD_PROBES = 3` in pv_config.h,
  `nasim.c` back_mean skips NaN; `rowPanelMeanT` (controller gates, status page) same rule.
  PC `detect/` streaming detectors fixed the same way (`back_mean`). SCADA: T6/T7 tags + sentinel
  masking; tile and Grafana copy = mean of the good probes.
- Default logger builds: 560,282 -> 560,566 B flash (+284 B), RAM unchanged; all 5 logger builds and
  nasim_replay OK, 0 own warnings. Nothing flashed.
- Tests: `tests/test_board_probe_rule.py` (12, board vs PC identical on the stuck-at-85 day),
  `tests/test_scada_good_probes.py` (10). Full suite 913 passed / 3 skipped / 1 failed (pre-existing
  Sandia C-model test). Wrote `handover/14-board-probe-rule.md`.

## 2026-12-21 — Logger field audit, report only (`claude/fervent-bell-op5q3g`)
- `docs/LOGGER_FIELD_AUDIT.md`: every way the logger can lose data, freeze or write wrong values in a multi-week outdoor campaign; 4 High, 6 Medium, 13 Low, each with file, line and a suggested fix. No code changed.
- High: no low-battery behaviour (FAT written until the supply collapses); RTC `timeValid` latch + no time fallback + a stopped clock accepted; marker presses lost or mis-decoded in the default build; failures silent in the field.
- Checks: 61 file:line references verified; five `[SIM]` runs on `logger_sim.py` / the marker decoder; `tests/test_logger_robustness.py` 86 passed. Nothing run on the board. Wrote `handover/15-logger-field-audit.md`.

## 2026-12-21 — Bad probes: detectors on the mean of >= 3 good probes (same PR)
- Decision (Asim): a back-sheet probe that is empty (failed read / 85 / -127 sentinel) or flagged
  by `probe_flag` is bad; the offline detectors use the mean of the good probes if >= 3 of T1..T5
  are good (`config.MIN_GOOD_PROBES`), else the row is not used. New columns `n_good_probes`,
  `probe_degraded` (`analysis/ingest.py`, also on the historian path); `detector_frame()` empties
  flagged probes. Daily report: degraded / stopped row counts (check note, PDF line, Telegram).
- Firmware not changed in this step; done 2026-12-22 (entry above, handover/14).
- Full suite: 890 passed / 3 skipped / 1 failed (the pre-existing Sandia C-model test).
- Tests: new `tests/test_degraded_probes.py` (6); `test_batch_b.py` probe test rewritten for the new
  rule (it asserted the old "drop flagged rows"); dry-run stuck85 now expects 540 degraded rows.

## 2026-12-20 — Campaign 1 readiness dry run (`claude/determined-cerf-b7syvm`, cloud session)
- New `analysis/campaign_dryrun.py`: SYNTHETIC days written row by row by the firmware's own C
  logger code (CSV v7, CRLF, LittleFS ring, torn writes), pushed through SCADA serial + folder
  ingest, alarms (NO_DATA included), `analysis.ingest`, the pvlib baseline and the daily report
  (folder and historian, Telegram off). Scenarios: good, missing_hour, stuck85, corrupt, midnight.
- Bugs fixed (SCADA side; firmware untouched): 85/-127 degC stored as real temperatures, no alarm;
  `probe_flag` ignored; a torn line cut to an old format's width stored and kept over the full
  rewrite; `scada.replay` crashed on non-text bytes; NUL-padded row lost; `bat_V`/`T_encl`/
  `probe_flag` not in the historian (report from `--db` could not check the battery).
  New alarms `TEMP_SENTINEL`, `PROBE_FAULT`; tag list regenerated (44 tags, 17 alarms).
- Tests: `tests/test_campaign_dryrun.py` (23; 18 fail on the code before the fixes). Full suite
  883 passed / 3 skipped / 2 failed (the pre-existing Sandia C-model test, and one daily-report
  test that asserted the old "no battery in the historian" limit, now made stricter and passing). Wrote `handover/13-campaign1-dryrun.md`; risks in `docs/known-issues.md`.

## 2026-12-13 — Post-merge docs & Wi-Fi/OTA safety fixes (`main`, local, not pushed)
- Commit 1 (`53ff10a`): deduplicated `docs/progress.md` NREL audit cleanup entry/row; updated `handover/09-firmware-free-upgrades.md` merge status (`8fac7a4`) and Part 8 commit (`acf854f`); aligned `firmware/BRINGUP.md` §16 marker instructions with Part 4 press codes; added `data/raw/` to `.gitignore`.
- Commit 2 (`b429710`, `HAS_WIFI=1` only): added `extern "C" bool verifyRollbackLater() { return true; }` inside `#if HAS_WIFI` in `firmware/logger/logger.ino` (confirmed `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y` in `out/firmware_build/logger_wifi/sdkconfig` and strong `T verifyRollbackLater` in `logger_wifi` ELF while `logger` stays `W`); added pure-C `wifi_ota_password_ok()` and required non-empty `PV_OTA_PASSWORD` in `wifi_ota_allowed()` / `updateOtaGate()` with boot Serial notice and unit tests (`tests/test_wifi_logic.py`); updated `docs/decisions.md`, `docs/known-issues.md`, and `firmware/BRINGUP.md` §17 (added deliberate-crash OTA rollback bench test).
- Verification: **824 passed, 1 skipped, 0 failed** (`NO_PROXY=127.0.0.1,localhost`); **16/16 ESP32 builds OK, 0 own warnings** (`logger` unchanged at 560,346 B / 42% flash, 36,968 B / 11% RAM; `logger_wifi` 1,393,466 B / 70% flash, 72,856 B / 22% RAM). Wrote `handover/10-post-merge-fixes.md`.

## 2026-12-10 — Firmware free upgrades, Batch C (Part 8 + BRINGUP §17 + Handover 09) (`firmware-free-upgrades`)
- Part 8 (Wi-Fi, OTA & Telegram, `HAS_WIFI = 0`): pure-C OTA safety gate (`CTRL OFF` + pump stopped only), Telegram ring queue + event/skip/fault/sunset-summary formatters, and read-only HTML status page (`pv_wifi_logic.c/.h`) + core-0 FreeRTOS task driver (`pv_wifi.h/.cpp`) with bounded timeouts, `pvOutputsOff()` on OTA start, and 60 s `esp_ota_mark_app_valid_cancel_rollback()` guard.
- Secrets hygiene: added `firmware/logger/pv_secrets.h` to `.gitignore` and committed empty template `firmware/logger/pv_secrets.example.h`.
- Added `logger_wifi` build target in `firmware/build_all.py` using `PartitionScheme=min_spiffs` (dual 1.9 MB OTA slots + 128 KB LittleFS): **1,393,122 B flash (70%), 72,856 B RAM (22%), 0 own warnings** (default `logger` stays 560,346 B / 42% flash, 36,968 B / 11% RAM).
- Updated `firmware/BRINGUP.md` (§17 bench checks for Parts 1–8), `docs/decisions.md`, `docs/known-issues.md`, and wrote `handover/09-firmware-free-upgrades.md` with every `[ASSUMPTION]` constant and what measurement sets it.
- Verification: **823 passed, 1 skipped, 0 failed** on full PC pytest (`NO_PROXY=127.0.0.1,localhost`); all **16/16 ESP32 builds OK, 0 own warnings**.

## 2026-12-10 — Firmware free upgrades, Batch B (Parts 4 + 5 + 6 + 7) (`firmware-free-upgrades`)
- Part 4 (marker press codes, `ENABLE_MARKER_CODES = 1`): pure-C GPIO 27 decoder (`pv_marker_logic.c/.h`) within 2 s window: 1 short = `panel_cleaned`, 2 short = `tank_refilled` (resets Part 1 daily litre counter in NVS), 3 short = `shade_cloth_on` (tags next AUTO alarm as controlled), 1 long (>= 2 s) = `shade_cloth_off`; appended `code,meaning` to `/markers.csv` (old 3-col files still load in `analysis/ingest.py` & `scada/ingest.py`).
- Part 5 (probe cross-check, `ENABLE_PROBE_CHECK = 1`): pure-C 10-min T1..T5 median comparator (`pv_probe_logic.c/.h`); flags deviation `> PROBE_DEV_MAX_C` (3.0 C `[ASSUMPTION]`) or stuck `< 0.0625 C` while median moved for 30 min; appended `probe_flag` column (CSV v6 -> v7) + `probe_fault`/`probe_ok` events; `analysis/ingest.py` (`detector_frame`, `drop_probe_flagged`) and `control/analyze.py` drop flagged rows while v0..v6 files load unchanged.
- Part 6 (return-to-trend lockout, `ENABLE_WASHOUT = 0`): pure-C steady-state Faiman lockout (`pv_washout_logic.c/.h`, `T_exp = Ta + G / U_eff` matching `twin/thermal.py` & `CLAUDE.md`) with hard min (5 min) and max (30 min) guards and missing-sensor fallback to fixed 15 min lockout (`ctrl_saved_t` magic `CTL6` -> `CTL7`).
- Part 7 (spray-block scheduler, `ENABLE_BLOCKS = 0`): pure-C `/schedule.csv` parser/matcher (`pv_sched_logic.c/.h`) + `ctrl_scheduled()` (passes all gates & protections, logs `origin = scheduled`, leaves natural randomization balance untouched) + PC generator `python -m control.schedule` using `control.design` seeded randomization.
- Verification: 12/12 new tests in `tests/test_batch_b.py`; full PC suite **817 passed / 1 skipped / 0 failed** (`NO_PROXY=127.0.0.1,localhost`); all **15/15 ESP32 builds OK, 0 own warnings** (incl. `WASHOUT=1` + `BLOCKS=1`).

## 2026-12-10 — Firmware free upgrades, Batch A (Parts 2 + 3): daily pump self-test & per-spray J/I (`firmware-free-upgrades`)
- Part 2 (daily pump self-test, `ENABLE_PUMP_SELFTEST = 1`): added pure-C schedule + classifier (`pv_selftest_logic.c/.h`) running 2 s at 100 % through the normal pump driver (soft start + trips active) once/UTC day at 06:00 UTC (09:00 Makkah, `[ASSUMPTION]`) only in `CTRL AUTO` with tank OK and battery OK. Classifies median settled current + flow into `PASS` / `CLOG` / `DRY_OR_OPEN` / `JAM`; any failure logs `PUMP_FAULT` to `/events.csv` + `/pump_log.csv` and latches AUTO blocked in NVS (`st_fault`, `st_day`) until `PUMP RESET`.
- Part 3 (energy & water per spray): integrated INA226 `bus_V * current_A` (J) and time-weighted `mean_pump_I` (A) over each control event in `pv_ctrl_logic.c` (NVS magic bumped `CTL5` -> `CTL6`); appended `pump_J` and `mean_pump_I` to `/ctrl_events.csv` (`CTRL_EVENTS_CSV_VERSION = 2`) with backward-compatible loading of 20-col v1 files in `control/analyze.py`.
- Verification: 19/19 unit tests added (`tests/test_pump_selftest.py`, `tests/test_ctrl_energy.py`); full PC suite 805 passed / 1 skipped / 0 failed (with `NO_PROXY=127.0.0.1,localhost`); all 15/15 ESP32 builds OK with 0 warnings.

## 2026-12-10 — Firmware free upgrades, Part 1: water guard (branch `firmware-free-upgrades`)
- Added daily litre cap (`CTRL_MAX_L_DAY = 4.0 L` `[ASSUMPTION]`, `ENABLE_WATER_GUARD = 1`) persisted in NVS (`ctrl_saved_t`, magic bumped `CTL4` -> `CTL5`), resetting on UTC day change; skips with `CTRL_SKIP_CAP_LITRES` (`cap_litres`) when reached, and logs clearly at boot + falls back to `CTRL_MAX_SPRAY_S_DAY` while `FLOW_PULSES_PER_L == 0`.
- Added pure-C debounced float switch logic (`pv_float_logic.c/.h`) behind `HAS_FLOAT = 0` on GPIO 39 (VN, input-only, external pull-up required; `FLOAT_DEBOUNCE_MS = 2000 ms`, `FLOAT_LOW_LEVEL = 1` fail-safe `[ASSUMPTION]`). Tank low skips alarms (`CTRL_SKIP_TANK_LOW` + `TANK_LOW` event), aborts active sprays (`CTRL_END_TANK_LOW`), and refuses/stops manual pump runs.
- Added `WATER` serial command (today's litres, cap state, tank state), updated `firmware/PINMAP.md`, added `logger_pump_float` build target in `firmware/build_all.py`, and added 14 unit tests (`tests/test_water_guard.py`).
- Verification: PC tests 781 passed / 1 skipped / 1 pre-existing Windows SQLite `proc.terminate()` flake in `test_scada_together.py` (with `NO_PROXY=127.0.0.1,localhost`); all 15/15 ESP32 builds OK with 0 own warnings.

## 2026-12-10 — Audit cleanup: NREL reproducibility scripts, claim tightening & firmware mutation tests
- Added & verified `dl/nrel_sys4_fetch.py` (bit-for-bit 1,052,639-row parity vs `nrel_sys4_2015_2016.parquet`) and `dl/exploratory_ensemble_drift.py` (validation-only; TEST stays locked).
- Softened overclaimed headlines in `handover/08-nrel-sys4-1min-dl.md` and `docs/dl_readiness/nrel_sys4_1min/exploratory_ensemble_drift.md` (cross-site confounding, rolling-threshold circularity & spray-cooling feedback, non-significant hybrid CI); recorded decision to keep NREL TEST locked.
- Promoted 31 verified C firmware mutation regression tests (`tests/test_firmware_mutation_kills.py`) plus NREL script unit tests (`tests/test_dl_nrel_scripts.py`), and removed temporary `out/claude-review/`.

## 2026-12-07 (evening) — Path B: 2-year 1-min DL vs NASIM benchmark (NREL PVDAQ System 4, TEST locked)
- Downloaded 2 full years (2015–2016, 1.05M 1-min rows) of NREL x-Si System 4 (Golden, CO, semi-arid BSk, UTC-7) to git-ignored `data/external/nrel_pvdaq_sys4/` via `dl/nrel_sys4_fetch.py`.
- `dl.ingest`: PASS on all gates (696 complete days, 0 flat Tm runs, 3,083 valid spikes = 4.43/day).
- `dl.score_all` (348 fit / 104 tune / 104 val / 140 locked TEST): on NREL, 1D-CNN vs NASIM val recall gap is -4.7 pp vs -20.9 pp on Sandia (val recall 74.6% vs 79.3%; FA/day 0.343 vs 0.645; secondary val-swept matched FA<=0.10: 1D-CNN 3-seed mean 57.8% vs NASIM 61.2%) and GRU is -6.2 pp (73.1% at 0.427 FA/day) — consistent with the data-volume hypothesis though confounded by site/climate/3.4x spike rate. Both alarm 4 min earlier than the threshold rule (5.0 vs 9.0 min); winter->summer FA drift hits every detector.
- Saved results & figure in `docs/dl_readiness/nrel_sys4_1min/` + `handover/08-nrel-sys4-1min-dl.md`.

## 2026-12-07 — UQU K.A.CARE 15-min climate audit, twin sensitivity & Day-1 reference
- Moved raw K.A.CARE files out of tracked `firmware/Solar/` into git-ignored `data/external/uqu_kacare/`.
- Built `analysis/uqu_kacare.py` + `tests/test_uqu_kacare.py`: verified AST end-of-interval timestamps (0.095 deg zenith MAE), masked 23-day zero block (Jan 2020), 24-day GHI closure fault (Sep 2020), and high-U95 spikes; documented 15x post-outage anemometer stall jump (2020–22 vs 2015–18).
- Report `docs/UQU_KACARE_CLIMATE.md` + 3 figures (`docs/uqu_kacare/`): UQU 2015–18 clean ground data gives 199.1 spike-prone h/yr @ 20 deg south (vs PVGIS 108.0), +1.5..+3.0 C hotter Ta, 0.7..1.3 m/s calmer 3 m wind, real monthly RH (12.8–35.2%).
- Twin `[SIM]` sensitivity (`config.py` unchanged): annual net energy 11.72 Wh (PVGIS) -> 32.49 Wh (UQU clean, placeholder pump); Dec RH=35.2% cuts Dec cooling by -0.32 C (-9.6% net) vs RH=20%, offset by calmer 3 m wind.
- Generated Day-1 December reference curve (`2026-12-08`, solar noon 12:12 AST, clear-sky 20 deg POA peak 929 W/m2).

## 2026-12-06 — branches merged into local main (not pushed)
- Backup tag `backup/main-pre-merge-2026-12-06` on the old main (51d18aa).
- main fast-forwarded to dl-readiness, then merged neon-audit-dl, twin-makkah, bench-v1,
  hybrid-v2. Tests after each step: 705/1, 705/1, 713/1, 713/1, 726/1 (passed/skipped), 0 failed.
- One conflict: docs/PREREGISTRATION.md (both branches added §13). Hybrid v2 → §14,
  numbering erratum in the file, note in docs/HYBRID_V2_SANDIA.md.
- Not done: push (to confirm); ESP32 build of the new rs485_diag sketch not run.

## Where we were (2026-12-05, branch dl-readiness)
- DL-readiness work: handover 01–06 done. Last: wording fixes from the Neon audit,
  full suite 705 passed, 1 skipped (handover/06-neon-fixes.md).
- Report docs/DL_READINESS_REPORT.md ready for the PDF (made outside the repo).
- Hardware/firmware state: docs/STATUS.md §4, §6 (last updated 2026-11-22).
- Whether dl-readiness is merged to main: **to confirm**.

## Next
- Part B (MED-2, MED-3, MED-5) waits for the supervisor's data; each item starts with
  its own committed deviation (handover/06 "Exact next step").
- "Before H4" LOW items (LOW-1, -2, -3.1, -3.2, -3.4, -5): now or after the data — **to confirm**.

## Log
| Date | Step | Result | Handover |
|---|---|---|---|
| 2026-12-21 | Logger RTC clock fixes H2(a)–(d) (`h2-rtc-clock`) | 4 separate fix commits (`fd817aa`, `1e358f1`, `8db4920`, `06eff3e`); default `logger` +1,480 B flash / +16 B RAM, 0 own warnings; full suite 929 passed, 4 skipped, 0 failed (+8 H2 tests, +2 SCADA alarm tests); audit doc updated (69 refs verified) | handover/16-h2-rtc-clock.md |
| 2026-12-21 | Logger field audit, report only (`claude/fervent-bell-op5q3g`) | `docs/LOGGER_FIELD_AUDIT.md`: 4 High, 6 Medium, 13 Low with file:line and fixes; no code changed; 61 references checked, 86 robustness tests pass | handover/15-logger-field-audit.md |
| 2026-12-14 | Daily data report of the campaign (`daily-report`) | `analysis/daily_report.py` (one A4 page + Telegram message/PDF via scada.notify), `daily-report.bat`, docs/daily-report.md; 13 new tests; full suite 835 passed, 3 skipped; 1 Windows-DLL test (`test_frozen_c_model_matches_compiled_c_bit_for_bit`) cannot compile on the Linux cloud machine, unrelated | handover/12-daily-report.md |
| 2026-12-14 | pvlib baseline (`pvlib-baseline`) | `twin/pvlib_baseline.py`: pvlib-only expected temperature and P_mp per logger row; twin placeholder gamma is -0.462 vs GAMMA_LIT -0.40 %/degC; Faiman vs SAPM up to 7 degC apart in calm air; 44/44 targeted tests pass | handover/11-pvlib-baseline.md |
| 2026-12-13 | Post-merge docs & Wi-Fi/OTA safety fixes (`main`) | docs/BRINGUP §16/`.gitignore` cleanup; `verifyRollbackLater()` + non-empty `PV_OTA_PASSWORD` gate; 824/824 PC tests pass, 16/16 ESP32 builds OK | handover/10-post-merge-fixes.md |
| 2026-12-10 | Firmware upgrades Batch C: Part 8 + docs + handover (`firmware-free-upgrades`) | Wi-Fi/OTA/Telegram (`HAS_WIFI=0`), BRINGUP §17, handover 09; 823/823 PC tests pass, 16/16 ESP32 builds OK | handover/09-firmware-free-upgrades.md |
| 2026-12-10 | Firmware upgrades Batch B: Parts 4 + 5 + 6 + 7 (`firmware-free-upgrades`) | marker codes, probe cross-check (CSV v7), washout lockout, block scheduler; 817/817 PC tests pass, 15/15 ESP32 builds OK | handover/09-firmware-free-upgrades.md |
| 2026-12-10 | Firmware upgrades Batch A: Parts 2 + 3 (`firmware-free-upgrades`) | daily pump self-test + per-spray `pump_J`/`mean_pump_I`; 805/805 PC tests pass, 15/15 ESP32 builds OK | handover/09-firmware-free-upgrades.md |
| 2026-12-10 | Firmware upgrades Part 1: water guard (`firmware-free-upgrades`) | litre cap + NVS + GPIO 39 float switch + `WATER` cmd; 15/15 ESP32 builds OK, 14/14 new unit tests pass | handover/09-firmware-free-upgrades.md |
| 2026-12-10 | 08 audit cleanup & firmware mutation tests | added NREL fetch + exploratory scripts (verified) + unit tests, tightened NREL claims, kept TEST locked, promoted 31 C mutation tests | handover/08-nrel-sys4-1min-dl.md |
| 2026-12-07 | 08 Path B: NREL System 4 2-yr 1-min DL benchmark | 696 days / 3,083 spikes, TEST locked; 1D-CNN vs NASIM gap -4.7 pp (vs -20.9 pp Sandia) | handover/08-nrel-sys4-1min-dl.md |
| 2026-12-07 | 07 UQU K.A.CARE climate audit & Day-1 check | clean parquet, report + 3 figs, twin `[SIM]` comparison, 13/13 targeted tests passed | handover/07-uqu-kacare-climate.md |
| 2026-12-05 | STATUS.md §13: branch work since 22 Nov | docs only | none |
| 2026-12-05 | Light setup: progress/decisions/known-issues docs + "Done when" rules in CLAUDE.md | 4 files, docs only | none (small step) |
| 2026-12 | 06 Neon audit fixes | wording fixes, 705 passed / 1 skipped | handover/06-neon-fixes.md |
| — | 01–05 | see each handover | handover/01…05 |
