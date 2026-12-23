# Logger field audit — multi-week outdoor campaign

**Date:** 2026-12-21 · **Scope:** `firmware/logger/` and `firmware/libraries/PvDaq/src/`
(originally audited on `main` d3b2085; updated on `h2-rtc-clock` after PR #8 and H2 fixes, and on
`logger-field-faults`, 2026-12-23, after the H3, M2, M3, M7, M8, M9, L2, L5, L8, L9 and L14 fixes; line numbers are of
that branch).

**Question:** every way the logger could lose data, freeze, or write wrong values during
weeks outdoors (box up to 70 °C, power cuts, SD card faults, watchdog resets).

**Answer in one line:** the row/store logic is solid against a single sensor or card fault;
the real exposure was in four places — power going down, the clock (**H2 fixed**), the marker
button (**H3 fixed**), and the fact that nothing in the field shows a failure. Originally 4 High,
6 Medium, 13 Low; M7, M8, M9 and L14 were found while fixing. Open now: H1 and H4; M1, M6 and a part of M4 and M5; L1, L3,
L4, L7, L12, L13 and a part of L6. M4, L10 and L11 were read in the sources or tried on a PC; the bench has the last word.

## How this was checked

1. Read all of `logger.ino` (now 1758 lines) and all 50 files of `PvDaq/src`.
2. Read the pinned third-party sources where a finding depends on them: DallasTemperature
   4.0.6, RTClib 2.1.4, arduino-esp32 3.3.8 (SD driver, LittleFS, Wire, loop task).
3. Ran four fault scenarios and a ring-size measurement on the PC simulator
   (`firmware/tools/logger_sim.py`, the firmware's own C logic with fake drivers) and one
   Monte-Carlo run (4000 trials per code) of the firmware's marker decoder. These are marked **[SIM]**: they show what the logic does, not what the board does.
4. **Nothing ran on hardware.** Times marked **[EST]** are estimates; `docs/STATUS.md` §4 still
   says the firmware has never run on the board.

Severity: **High** = can cost days of data or make them unusable, plausible in this campaign.
**Medium** = hours of data, one wrong column, or needs two faults at once. **Low** = a row or
a value now and then, or a bench check that is still open.

Paths below: `logger.ino` = `firmware/logger/logger.ino`; `PvDaq/` = `firmware/libraries/PvDaq/src/`.

## Summary

| ID | Sev. | What | Builds |
|---|---|---|---|
| H1 | High | No low-battery behaviour: card writes go on until the supply collapses | all |
| H2 | High | **FIXED (`h2-rtc-clock`)** — RTC OSF latch, stopped clock, estimated-time fallback, NVS boot drift check | all |
| H3 | High | **FIXED (`logger-field-faults`)** — marker presses lost or decoded as another code while a row is being read | default `logger` |
| H4 | High | A failure in the field is silent; the buffer covers about 10–11 h only | all |
| M1 | Medium | Panel V, I, P are one 1.1 ms snapshot: wrong under PWM charging | all |
| M2 | Medium | **FIXED (`logger-field-faults`)** — a card that mounts but refuses writes triples the buffer use and floods the event file | all |
| M3 | Medium | **FIXED (`logger-field-faults`)** — internal flash failing + one card outage: every later row lost although the card works | all |
| M4 | Medium | **Mostly answered (2026-12-23):** the ESP32's driver frees a hung I2C bus by itself; a chip that never lets go takes time + ambient + V/I together until its supply is switched off | all |
| M5 | Medium | **Partially addressed (PR #8):** detectors now run on ≥ 3 good probes; a new probe still needs a reflash | all |
| M6 | Medium | Pump files bypass the buffer: lost while the card is away | pump builds |
| M7 | Medium | **FIXED (`logger-field-faults`)** — one damaged file on a good card held up every other file | all |
| M8 | Medium | **FIXED (`logger-field-faults`)** — a block that the card refused was reported as written: rows missing without a trace | all |
| M9 | Medium | **FIXED (`logger-field-faults`)** — a damaged internal flash restarted the board for ever: nothing stored, not even on a good card | all |
| L1–L14 | Low | see the Low section | |

---

## High

### H1 — No low-battery behaviour: the card is written until the supply collapses

- **Where:** `bat_V` is measured at every row (`firmware/logger/logger.ino:620`) but is used
  only by the pump gates (`firmware/logger/logger.ino:951`,
  `firmware/libraries/PvDaq/src/pv_ctrl_logic.c:200`). The card path has no voltage condition
  (`firmware/libraries/PvDaq/src/pv_log_logic.c:671`,
  `firmware/libraries/PvDaq/src/pv_sdcard.cpp:79`). `setup()` goes straight to the card after
  any reset, a brown-out included (`firmware/logger/logger.ino:1641`).
- **What happens:** the logger is fed from the battery itself through the buck
  (`firmware/BRINGUP.md` §15), and the lamp can empty the 9 Ah battery overnight (open item in
  `docs/STATUS.md` §6). As the voltage sags the ESP32 brown-out detector resets the chip, and
  around the limit it can do so many times (at dusk, and again at dawn while the battery
  recovers). Every boot writes a header block, boot events and a row to the FAT card.
- **Cost:** the night is lost (expected). The avoidable part: a FAT write cut by a collapsing
  supply can damage more than the last line (`docs/paper/13-logger-robustness.md` §10 item 12
  says the same) — a day file or the directory. The LittleFS ring is power-safe, but it is not
  used here because the card still "works".
- **Fix (firmware):** (1) below a set `bat_V` (≈ 11.0 V `[ASSUMPTION]`, with hysteresis) send
  rows to the ring instead of the card; a missing `bat_V` must not block the card. (2) After a
  `BROWNOUT` reset wait about 60 s before the first card access. (3) Log one `low_battery`
  event per episode.
- **Fix (hardware, better):** an under-voltage cut-off with hysteresis ahead of the buck (or
  feed the logger from the controller's load output if its LVD has hysteresis), and settle the
  lamp power so the battery survives the night.
- **If the battery never reaches cut-off at night, this drops to Medium.**

### H2 — [FIXED] Timestamps hang on one RTC, with a latch bug and no fallback

**Status: FIXED on branch `h2-rtc-clock` (2026-12-21, `handover/16-h2-rtc-clock.md`, tested on PC via `tests/test_h2_rtc_clock.py`; not yet run on hardware).**

Three separate weaknesses were found in the same place and fixed separately:

1. **`time not set` could latch until the next reboot — fixed in H2(a).**
   `PvDs3231` no longer calls RTClib `lostPower()`. `PvDs3231::readRegs()`
   (`firmware/libraries/PvDaq/src/pv_ds3231.cpp:10`) reads DS3231 status register `0x0F`
   directly with the byte count checked in both `begin()`
   (`firmware/libraries/PvDaq/src/pv_ds3231.cpp:19`) and `read()`
   (`firmware/libraries/PvDaq/src/pv_ds3231.cpp:41`) on every row, setting `timeValid` from
   OSF bit 7. A failed status read returns `ReadError` and never marks `timeValid` false.
2. **Failed RTC read & power cut visibility — fixed in H2(c) and H2(d).**
   When an RTC bus read fails while a valid base time exists
   (`firmware/libraries/PvDaq/src/pv_log_logic.c:454`), the logger writes the estimated UTC
   from `pvlog_time_at` with new status bit `ST_TIME_ESTIMATED` (bit 11, preserved in
   `data/schema.py`, `analysis/ingest.py`, `analysis/daily_report.py`, and SCADA) instead of
   an empty date, so the row stays dated and the detectors keep running
   (`firmware/logger/logger.ino:660`, `firmware/logger/logger.ino:674`). Without a base time
   after a power cut with a dead cell, rows still go to `/nodate.csv`
   (`firmware/libraries/PvDaq/src/pv_log_logic.c:254`,
   `firmware/libraries/PvDaq/src/pv_log_logic.c:544`), and `pvlog_boot_rtc_check` /
   `pvlog_nvs_take_save` (`firmware/libraries/PvDaq/src/pv_log_logic.c:189`,
   `firmware/libraries/PvDaq/src/pv_log_logic.c:230`,
   `firmware/logger/logger.ino:612`, `firmware/logger/logger.ino:1635`) persist the last
   accepted UTC in NVS (`"last_utc"`) at most once per hour and log an `rtc_boot` event at
   boot reporting how far the RTC is from it (never auto-correcting the RTC from NVS).
3. **A clock that stops was accepted for ever — fixed in H2(b).**
   `accept_time()` (`firmware/libraries/PvDaq/src/pv_log_logic.c:378`) now rejects any RTC
   timestamp that did not advance once ≥ 5 s of uptime passed. Two consecutive such rows log
   one `rtc_stopped` event and set new status bit `ST_RTC_STOPPED` (bit 10).

- **Still open (hardware / Wi-Fi):** fresh LIR2032, measure it at every visit; check the
  DS3231's temperature grade; optional NTP sync when `HAS_WIFI 1`.

### H3 — [FIXED] Marker presses were lost or decoded as another code (default `logger` build)

**Status: FIXED on `logger-field-faults` (2026-12-22, tested on PC via `tests/test_logger_field_faults.py`; not
yet run on hardware: bench check in `firmware/BRINGUP.md` §9).**

- **The fault:** the button had no interrupt with `ENABLE_MARKER_CODES 1` (default). It was read between two jobs of
  the loop, so for about 1 s of every 10 s nobody looked at it, and one missing press of three is a **different valid
  code**. **[SIM]**, the real `logger.ino` on the PC board, codes at random moments: 2.6 % lost, 6.2 % logged as
  another code. (The first estimate, with the decoder alone and longer gaps, was worse: up to 10.5 % lost and 16.5 %
  other codes.)
- **Cost:** `/markers.csv` is the ground truth for controlled spike tests, cleaning and the reference-logger
  alignment. A wrong code is worse than a missing one; "2 short" also resets the daily litre counter
  (`firmware/logger/logger.ino:846`).
- **Now:** the interrupt notes every edge with its own `millis()` (`marker_edge()`,
  `firmware/libraries/PvDaq/src/pv_marker_logic.c:96`), up to 32 edges (16 presses) while the loop is busy, contact
  bounce not counted. `pollMarker()` (`firmware/logger/logger.ino:321`) decodes them in order, each at its own time.
  The same trial: 5,157 of 5,157 right and within 0.15 s of the press.
- **Left:** the interrupt waits while the internal flash erases a block: typically 45 ms, at most 400 ms (data sheet
  W25Q32JV, a common 4 MB chip; the one in our module is not known). A press, or the gap
  between two presses, that lies inside one erase is not seen, so a code can still come out one short of a press.
  Only while the card is away (about 1 erase per row), in the hour after it is back (3 per row, at most 6, on the PC),
  and at an hourly save. So hold a press for half a second (0.2 s, the first advice, is too short). The operator still
  gets no feedback (H4: an LED).

### H4 — A failure in the field is silent; the buffer covers about 10–11 h

- **Where:** the sketch drives no LED or buzzer. Telegram alerts exist only for `PUMP_FAULT`
  and `TANK_LOW` (`firmware/logger/logger.ino:1114`, `1237`, `1379`, `1699`) and `HAS_WIFI`
  is 0 (`firmware/libraries/PvDaq/src/pv_config.h:58`). The ring holds 4096 lines
  (`firmware/libraries/PvDaq/src/pv_store_logic.h:62`); after that the oldest segment is given
  up (`firmware/libraries/PvDaq/src/pv_store_logic.c:263`).
- **What happens:** card dead or badly seated, "time not set", a probe off the back sheet, a
  reset loop — all are counted and logged correctly, and none is visible to a person standing
  at the rig. A card that fails on day 2 of an unattended week costs 6 days.
- **Fix:** (1) a status LED on a free non-strapping pin: one blink per row stored on the card,
  two = row went to the ring, fast = row lost or no valid time. (2) With `HAS_WIFI 1`: send
  `sd_lost` after N minutes, `ring_full`, RTC invalid, a `TASK_WDT`/`BROWNOUT` boot and
  `sensor_fail`. (3) A fixed visit routine: read the last `# status:` line and `ring_dropped`
  before touching the card.

---

## Medium

### M1 — Panel V, I, P are one 1.1 ms snapshot

- **Where:** `firmware/libraries/PvDaq/src/pv_ina226.cpp:24` resets the chip to its power-on
  settings (continuous, 1.1 ms, **no averaging** — stated in
  `firmware/libraries/PvDaq/src/pv_ina226.h:4`); one read per row at
  `firmware/libraries/PvDaq/src/pv_ina226.cpp:44`. `bat_V` the same way
  (`firmware/logger/logger.ino:368`).
- **What happens:** a PWM charge controller chops the module current once the battery is
  near full. A single 1.1 ms sample (V and I taken one after the other) then lands at random
  in the on or off phase: the row shows either state, not the mean, in exactly the
  `charge_limited` periods.
- **Fix:** set averaging so one reading spans many PWM periods (e.g. 256 × 1.1 ms × 2 ≈ 0.56 s);
  needs the controller's PWM frequency (scope it once). Note for the paper: even then the
  chip's `power` = mean V × mean I, which is not the mean power under PWM.

### M2 — [FIXED] A card that mounts but refuses writes tripled the buffer use

**Status: FIXED on `logger-field-faults` (2026-12-22, PC only).**

- **The fault:** `sd_back` was reported as soon as a mount succeeded and `sd_lost` again when the next write failed,
  once per row. The ring then lasted about 3.8 h instead of 11.4 h, and `/events.csv` grew by ≈ 17 000 lines a day.
- **When:** damaged FAT after a power cut, write-protected or worn-out card.
- **Now:** an outage ends with the first line that reaches the card
  (`firmware/libraries/PvDaq/src/pv_store_logic.c:110`): one `sd_lost` and one `sd_back` each. **[SIM]** card refuses
  every write for 11 h: 2,600 rows lost before, 0 now; for 14 h: 3,687 before, 988 now (what no longer fits).

### M3 — [FIXED] Internal flash failing + one card outage = later rows lost although the card works

**Status: FIXED on `logger-field-faults` (2026-12-22, PC only).**

- **The fault:** a failed append still opened a file of the ring, every row opened a new one, and rows wait while one
  exists. **[SIM]** flash appends fail, card out for 2 rows, card back: 598 of 598 following rows lost, card healthy,
  until a reboot.
- **Now:** a file whose first line was refused is taken back (`firmware/libraries/PvDaq/src/pv_store_logic.c:316`), and
  a line that the ring does not take goes to the card at once if the card is up, ahead of the waiting ones
  (`firmware/libraries/PvDaq/src/pv_log_logic.c:692`, `firmware/libraries/PvDaq/src/pv_store_logic.c:449`).
- **Three more faults found on the way, all fixed:** (1) any refused write was taken for "flash full", so it deleted
  the 32 oldest waiting rows; now only the answer "no space" does that, else only the refused line is
  lost. (2) After a restart the file numbers could jump, and rows behind the gap were given up. (3) A file whose lines
  could not be counted at boot was taken for empty and deleted after its first line: up to 31 waiting rows, and the
  event said "4294967295 given up"; now it is copied up to its real end.
- **And four smaller ones:** a file of the buffer that could not be removed was copied to the card a second time after a
  later restart; one failed read of the saved place did the same with the oldest file; a line that the flash refused
  was given up without one more mount of the card; a press that was stored twice counted twice in the analysis, which
  moved every later line of that day's log sheet to the wrong press. All fixed.
- **And two when the flash answers nothing for a while** (2026-12-23): the store gave up the oldest file, or one it could
  not read, although both were still there: 30 s of silence cost 32 rows. Now it gives a file up only if the flash can
  do something with it or with another one (`firmware/libraries/PvDaq/src/pv_store_logic.c:263`). Files that could not
  be removed at that time stayed for good and took the room of the next outage; now they are removed at a later row
  (`firmware/libraries/PvDaq/src/pv_store_logic.c:187`).
- **[SIM]** one failure, or one restart of the board, at each of the 321 storage calls of a card outage: one refused
  line cost up to 30 rows before, now that line only; a restart costs at most the row in the making and doubles none.
- **[SIM]** random faults of card, one file on it, flash and supply, 1,350,683 rows and 9,260 presses: none lost that
  the card or the flash could have taken. A line may be on the card twice when two things fail together (`docs/known-issues.md`);
  the analysis counts it once.

### M4 — I2C bus hang: the usual one is freed, a chip that never lets go is not

- **Where:** `firmware/logger/logger.ino:591`–`601` restarts the Wire driver after 3 silent rows.
- **What happens:** RTC, BME280, PaHub and both INA226 share one bus. One chip holding SDA low
  removes time, ambient, V, I and `bat_V` together; rows go on undated and the detectors stop.
- **Read in the driver (2026-12-23):** core 3.3.8 works on `i2c_master.c` of ESP-IDF 5.5.4, not on the
  older file that this report looked at first. A transfer that follows one that timed out clocks SCL up to nine
  times and sends a STOP before it starts (`s_i2c_transaction_start()`, `s_i2c_master_clear_bus()`). The BME280
  makes two such transfers in every row in which it is silent. So a chip that was cut off in the middle of an
  answer (reset of the board, a glitch on a wire) lets go within a row or two, also without the restart of the
  driver, which clears nothing itself.
- **What is left:** a chip that holds SDA or SCL low for good. No firmware frees it, and a restart of the board
  would not either, because the sensors keep their supply. The daily look at two rows shows it, and says what to do (`docs/paper/05-daily-logging-and-cleaning.md` §2a).
- **Fix:** hardware: a switched supply for the I2C sensors, so the firmware can power-cycle them.

### M5 — [Partially addressed by PR #8] Dead back-sheet probes & reflashing for a new probe

- **Addressed by PR #8 (`handover/14-board-probe-rule.md`):** the on-board detectors no
  longer stop on a single dead back-sheet probe. `probe_det_gate_step()`
  (`firmware/logger/logger.ino:660`, `firmware/libraries/PvDaq/src/pv_probe_logic.c:120`) and
  `probe_detector_inputs()` (`firmware/libraries/PvDaq/src/pv_probe_logic.c:96`) run
  all three detectors on the mean of the good T1..T5 probes whenever at least
  `MIN_GOOD_PROBES = 3` are good (matching the PC rule); detectors stop only if fewer than 3
  probes are good.
- **Still open:** the ROM table is still compiled in (`firmware/logger/logger.ino:135`); a
  replacement probe whose ROM is not in `T_ROM` is "not logged"
  (`firmware/libraries/PvDaq/src/pv_log_logic.c:367`) until reflashed.
- **Fix (remaining):** a serial command that stores the ROM table in NVS (the
  `claude/vigilant-ride` branch had one, `docs/STATUS.md` §5); mount the two spare probes now
  as T6/T7.

### M6 — Pump files bypass the buffer (pump builds)

- **Where:** `firmware/logger/logger.ino:878` (`/pump_log.csv`),
  `firmware/logger/logger.ino:1279` (`/PPYYYYMMDD.csv`) and
  `firmware/logger/logger.ino:516` (`/rom_scan.txt`) write only `if (sd.ok())`.
- **Cost:** the per-row pump voltage, current, duty and flow of a spray during a card outage
  are gone (the per-event totals in `/ctrl_events.csv` survive). A failed side-file write also
  marks the card bad and forces a re-mount at the next row. Known and documented
  (`docs/paper/13-logger-robustness.md` §5); it matters once the flow-rate tests start.
- **Fix:** send both files through `pvstore_put()` as two more line kinds.

### M7 — [FIXED] One damaged file on a good card held up all the others

**Status: FIXED on `logger-field-faults` (2026-12-23, PC only; found by a fresh reviewer of the M2 and M3 fixes).**

- **The fault:** when the card refused one file only, the store took the whole card for broken. The line waited in the
  buffer, and all later rows, events and markers waited behind it: 11.4 h later rows were lost, on a card that worked.
- **When:** a bad spot under the end of the day file, or a damaged directory entry after a power cut (H1).
- **Now:** after six refusals in a row the lines of that file go to `/NAME_2.csv`, event `file_bad`
  (`firmware/libraries/PvDaq/src/pv_store_logic.c:151`). The programs on the PC read both files. Without the buffer it
  costs five rows. A damaged side file (`/PP*.csv`, `/pump_log.csv`) costs its own lines only
  (`firmware/logger/logger.ino:503`). Not tried with a real damaged card.

### M8 — [FIXED] A block that the card refused was reported as written

**Status: FIXED on `logger-field-faults` (2026-12-23, PC only; found by a reviewer in the pinned library).**

- **The fault:** when the card refuses a single 512-byte block, the SD library of the ESP32 core 3.3.8 still answers
  "written" (`libraries/SD/src/sd_diskio.cpp`, `sdWriteSector()`). A row, or a piece of the card's file table, was then
  missing: `status` 0, no event, nothing in the buffer.
- **When:** a bit flipped on the SPI wire (long leads, no pull-ups, a pump switching near by), a worn card.
- **Now:** the driver reads every block back, compares it and writes it again, up to three times
  (`PvSdCard`, `pv_sdcard.cpp`). If it still differs the write counts as refused, and the row goes through the buffer.
- **[SIM]** real SD library, FAT code and LittleFS on a PC, one refused block at every place of an append: 176 cases,
  nothing missing. How often a real card refuses a block is not known; the logger does not count it.

### M9 — [FIXED] A damaged internal flash restarted the board for ever

**Status: FIXED on `logger-field-faults` (2026-12-23, PC only; found with the real LittleFS code and made-up faults).**

- **The fault:** LittleFS stops the board itself when its bookkeeping does not fit: with an "assert" after a refused
  write or erase, or with a division by zero at every mount if its first two blocks are damaged in the wrong way. The
  first is one restart. The second came back at every start: no row stored, although the card was good.
- **Now:** the board counts, over the restarts, the runs in a row that ended inside LittleFS within 10 minutes of their
  start. After three the internal flash is formatted before the mount, after six it is left alone until the power is cut
  (`countStops()`, `pv_flashring.cpp`). The saved place has a folder of its own, so the first two blocks are hardly ever
  written. Rows that waited in a flash that must be formatted are lost; the event `ring_formatted` says so.
- **Left:** a refused write or erase of the internal flash can still cost one restart, about 10 s, and no stored row.

---

## Low

| ID | Where | What | Fix |
|---|---|---|---|
| L1 | `firmware/logger/logger.ino:1750` | A row that overruns 10 s makes the next one be skipped: Serial warning only, no event, no status bit | `pvlog_event("overrun", …)` and a counter |
| L2 | `firmware/libraries/PvDaq/src/pv_ds3231.cpp:65` | **FIXED (`logger-field-faults`).** `T_encl`: RTClib `getTemperature()` does not check its read; a failed read returned **17.00 °C** (the buffer still holds the register address 0x11). This is the column that watches the 70 °C box | done: registers 0x11–0x12 read with the byte count checked; a failed read is an empty field |
| L3 | `firmware/logger/logger.ino:361` | `bat_V` has no fail counter and no event: a pump INA226 that drops out leaves an empty column silently | give it a `sens_fail` bit |
| L4 | `firmware/libraries/PvDaq/src/pv_ds18b20.cpp:54` | A probe that misses the convert command returns its previous value, CRC-valid (the stuck check needs 30 min). A real reading of exactly 85.0 °C is thrown away | accept; note in the paper's uncertainty text |
| L5 | `firmware/logger/logger.ino:450`, `firmware/libraries/PvDaq/src/pv_ds18b20.cpp:24` | **FIXED (`logger-field-faults`).** The 60 s unknown-ROM scan re-runs `begin()` + `setResolution(12)`. DallasTemperature 4.0.6 rewrites the scratchpad **and copies it to EEPROM** whenever a probe's config byte is not 0x7F. Genuine probes: no write. A clone that always reads back another value: 1440 copies a day; the data sheet promises 50,000 writes, and only up to 55 °C | done: only the first start of the probes may copy (`setAutoSaveScratchPad(false)` after it); 1440 → 1 with the real library on a made-up bus |
| L6 | `firmware/libraries/PvDaq/src/pv_log_logic.c:295`, `firmware/logger/logger.ino:819` | Events carry the time they were written (up to 10 s after they happened) and wait in RAM until the next row. **Marker part FIXED (`logger-field-faults`):** a marker after one failed RTC read in the edge search had no UTC; now the last edge that was found still serves | stamp events when queued |
| L7 | `firmware/logger/logger.ino:1749` | The 10 s grid runs on `millis()`, the label is the RTC's whole second: steps of 9 or 11 s appear, more at 70 °C | start the grid on the RTC second edge |
| L8 | `firmware/logger/logger.ino:624`, `firmware/libraries/PvDaq/src/pv_probe_logic.c:36` | **FIXED (`logger-field-faults`).** The probe check's clock switched between Unix time and uptime when the RTC came and went: each switch ran a check at once, so "stuck" was flagged after 2 min instead of 30 **[SIM]** | done: it runs on uptime only |
| L9 | `firmware/libraries/PvDaq/src/pv_flashring.cpp:68` | **FIXED (`logger-field-faults`).** If LittleFS failed to mount once it was formatted: buffered rows erased, and the event said "first use" | done: a blank partition is formatted at once, one that holds a LittleFS or does not answer only after 30 failed mounts in a row (or M9); the event `ring_formatted` gives the reason |
| L10 | `firmware/libraries/PvDaq/src/pv_sdcard.cpp:48`, `firmware/libraries/PvDaq/src/pv_pyr20.cpp:15`, `firmware/libraries/PvDaq/src/pv_bme280.h:21` | During a long outage every row re-mounts the card twice, re-opens the UART or re-allocates a driver object: heap churn for days. **No leak found (2026-12-23):** SD library and LittleFS of the core on a PC, 2,000 rows (5.5 h) with each of 8 lasting faults of card and flash: the memory in use does not grow; UART, I2C driver and BME280 object free what they had before they take it again (read in the sources). The hourly `health` event (`firmware/logger/logger.ino:761`) is the monitor | bench: card out for 1 h, read "lowest heap" |
| L11 | `firmware/logger/logger.ino:151` | Watchdog margin: if one fault pushes every row past 30 s the logger restarts for ever and stores nothing. **Room enough by calculation (2026-12-23):** slowest storage step of a row with made-up faults and the core's SD library on a PC 4.3 s (the card's data line stuck low), sensor time-outs ≈ 7 s `[EST]`: about 11 s, with load or pump about 15 s | bench: card out **and** SDA held low, read `cycle_ms` |
| L12 | `firmware/libraries/PvDaq/src/pv_log_logic.c:672` | The result of `pvlog_format_row()` is ignored; on overflow a field is skipped but shorter ones after it are still added (shifted columns). Longest possible row today ≈ 390 of 400 characters (my count, every counter at 10 digits; ≈ 330 in practice), so no risk now, but a new column can cross | check the result; raise `PVLOG_LINE_MAX` |
| L13 | `firmware/logger/logger.ino:461`, `firmware/logger/logger.ino:1739` | Pump builds: protection and the event clock are not serviced during a failed mount (seconds `[EST]`; known, `firmware/libraries/PvDaq/src/pv_pump.h:11`); a spray can overrun by the length of a blocked row. Wi-Fi build: the ring shrinks to 128 KB, about 1 h (known, `docs/known-issues.md`) | `background()` around the mount; keep Wi-Fi off unless needed |
| L14 | `firmware/libraries/PvDaq/src/pv_log_logic.c:457`, `firmware/logger/logger.ino:789` | **FIXED (`logger-field-faults`).** A clock chip that stays dead: 24.8 days after its last good read the estimated time of the rows jumped back by 49.7 days, and markers did the same | done: from then on a row has an empty date and time (`uptime_ms` still counts); markers go on counting from the last good second |

Hardware notes that no code can fix: use an industrial / high-endurance card (one synced
write per row, 8640 a day, hot box); an LIR2032 should not sit at 70 °C on a charging
RTC board — measure the box (`T_encl`) in the first days and shade or vent it.

---

## Checked and found sound

- Every wait is bounded: BME280 (own 200 ms / 100 ms limits), Modbus 300 ms, DS18B20 750 ms
  (library line 513), SD driver (500 ms waits, 3 tries per command), RTC edge 1.1 s.
- `millis()` wrap at 49.7 days: all differences are taken with wrap-around arithmetic (one gap: L14).
- No heap in the row path; row text in a fixed buffer.
- A row is on the card once after a failed write or a power cut; a cut-off line cannot join
  the next row; files written by older firmware stay readable (version block per boot).
- T1..T7 by ROM: a missing probe cannot shift a column.
- INA226 "0 for a failed read" and "calibration lost" are caught; the BME280 unplugged case is caught.
- The card is never formatted; the loop watchdog is fed by the core on every pass.
- Ring size **[SIM]**: ≈ 7.1 KB per 32-line segment → 128 segments ≈ 1.05 MB of the 1.44 MB partition.

## Suggested order of work

1. ~~H2 fix (a)–(d)~~ — **done on `h2-rtc-clock`** (`handover/16-h2-rtc-clock.md`).
2. ~~H3: marker edges by interrupt~~ — **done on `logger-field-faults`**.
3. H4: status LED (needs one pin from `firmware/PINMAP.md`).
4. H1: decide the supply (supervisor: lamp power, cut-off), then the `bat_V` rule.
5. ~~M2, M3, M7, M8, M9: storage~~ — **done on `logger-field-faults`**, with L2, L5, L8, L9, L14 and a part of L6.
6. Bench session: M4 (SDA held low), L10, L11 together with `docs/paper/13-logger-robustness.md` §9.

The faults of H3, M2, M3, M7, M8, M9, L2, L5, L6, L8, L9 and L14 are tests now: `tests/test_logger_field_faults.py` runs
the real `logger.ino` on a PC with a fake board (`firmware/tools/pc_board.py`), `tests/test_storage_drivers.py` the
drivers of the card and the internal flash, `tests/test_h2_rtc_clock.py` the clock driver, `tests/test_ds18b20_driver.py`
the one of the back sensors.
