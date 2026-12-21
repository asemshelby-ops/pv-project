# Logger field audit — multi-week outdoor campaign

**Date:** 2026-12-21 · **Scope:** `firmware/logger/` and `firmware/libraries/PvDaq/src/` as on
`main` (d3b2085) · **Report only: no code was changed.**

**Question:** every way the logger could lose data, freeze, or write wrong values during
weeks outdoors (box up to 70 °C, power cuts, SD card faults, watchdog resets).

**Answer in one line:** the row/store logic is solid against a single sensor or card fault;
the real exposure is in four places — power going down, the clock, the marker button, and
the fact that nothing in the field shows a failure. 4 High, 6 Medium, 13 Low.

## How this was checked

1. Read all of `logger.ino` (1618 lines) and all 50 files of `PvDaq/src`.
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
| H2 | High | Timestamps hang on one RTC: a latch bug, no fallback, a stopped clock is accepted | all |
| H3 | High | Marker presses lost or decoded as another code while a row is being read | default `logger` |
| H4 | High | A failure in the field is silent; the buffer covers about 10–11 h only | all |
| M1 | Medium | Panel V, I, P are one 1.1 ms snapshot: wrong under PWM charging | all |
| M2 | Medium | A card that mounts but refuses writes triples the buffer use and floods the event file | all |
| M3 | Medium | Internal flash failing + one card outage: every later row lost although the card works | all |
| M4 | Medium | I2C bus hang: recovery unproven, takes time + ambient + V/I together | all |
| M5 | Medium | One dead back-sheet probe stops all three detectors; a new probe needs a reflash | all |
| M6 | Medium | Pump files bypass the buffer: lost while the card is away | pump builds |
| L1–L13 | Low | see the Low section | |

---

## High

### H1 — No low-battery behaviour: the card is written until the supply collapses

- **Where:** `bat_V` is measured at every row (`firmware/logger/logger.ino:540`) but is used
  only by the pump gates (`firmware/logger/logger.ino:860`,
  `firmware/libraries/PvDaq/src/pv_ctrl_logic.c:200`). The card path has no voltage condition
  (`firmware/libraries/PvDaq/src/pv_log_logic.c:557`,
  `firmware/libraries/PvDaq/src/pv_sdcard.cpp:45`). `setup()` goes straight to the card after
  any reset, a brown-out included (`firmware/logger/logger.ino:1513`).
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

### H2 — Timestamps hang on one RTC, with a latch bug and no fallback

Three separate weaknesses in the same place:

1. **`time not set` can latch until the next reboot.**
   `firmware/libraries/PvDaq/src/pv_ds3231.cpp:6` sets `timeValid = !rtc_.lostPower()`.
   RTClib 2.1.4 `lostPower()` → `read_register()` returns an **uninitialised byte** when the
   I2C read fails (checked in the library source). `timeValid` is written only in `begin()`,
   and `begin()` is repeated only after a failed read
   (`firmware/libraries/PvDaq/src/pv_log_logic.c:357`). So: one glitch → RTC restarted at the
   next row → if that status read also fails, `timeValid` may come out false → every later row
   has empty date and time and the detectors skip it
   (`firmware/logger/logger.ino:581`, `firmware/logger/logger.ino:607`), although the clock is
   fine. Rows stay recoverable offline from `uptime_ms`, the on-board `p`/`alarm` do not.
2. **After a power cut with a weak backup cell the rest of the campaign is undated.** The
   DS3231 restarts at 2000-01-01, is refused (correct), and all rows go to `/nodate.csv`
   (`firmware/libraries/PvDaq/src/pv_log_logic.c:186`,
   `firmware/libraries/PvDaq/src/pv_log_logic.c:430`). `uptime_ms` restarts at every boot, so
   the time cannot be rebuilt across a second power cut. Nothing alerts (see H4). With H1 a
   power cut can happen every night; an LIR2032 held at 70 °C is the weak part.
3. **A clock that stops is accepted for ever.** The jump check compares each read with the
   last accepted one, and the reference moves at every accepted row
   (`firmware/libraries/PvDaq/src/pv_log_logic.c:313`–`338`). **[SIM]** an RTC frozen for 60
   rows: 60 rows with the same timestamp, no status bit, no event; `analysis/ingest.py` then
   drops rows with a repeated time.

- **Fix:** (a) in `PvDs3231::read()` read the status register 0x0F with the byte count
  checked, at every row, and set `timeValid` from it — never through `lostPower()`. (b) Reject
  a time that did not advance while ≥ 5 s of uptime passed (two rows in a row → `rtc_stopped`).
  (c) When one RTC read fails but a base time exists, write the estimated time
  (`pvlog_time_at`, already there) with a new status bit instead of an empty date, so the row
  stays dated and the detectors keep running. (d) Keep the last accepted time in NVS (once an
  hour is enough) and say at boot how far the RTC is from it; with `HAS_WIFI 1`, NTP can
  set the RTC.
- **Hardware:** fresh LIR2032, measure it at every visit; check the DS3231's temperature grade.

### H3 — Marker presses are lost or decoded as another code (default `logger` build)

- **Where:** with `ENABLE_MARKER_CODES 1` (default,
  `firmware/libraries/PvDaq/src/pv_config.h:42`) the button has **no interrupt**
  (`firmware/logger/logger.ino:1396`); it is polled (`firmware/logger/logger.ino:287`). The
  750 ms DS18B20 wait polls it only with `ENABLE_PUMP 1`
  (`firmware/logger/logger.ino:386`); the flashed build blocks in `probes.convert()`
  (`firmware/logger/logger.ino:392`). The sensor reads, the 1-Wire scan every 6th row and the
  card write do not poll either.
- **What happens:** for about 1 s of every 10 s (≈ 1.5 s every 6th row) `[EST]` the button is
  not looked at. A short press inside that window is not seen; in a 2- or 3-press code one
  missing press gives a **different valid code**.
- **[SIM]** (firmware decoder, presses 120–250 ms, gaps 150–300 ms, blind 0.95 s / 1.55 s —
  assumptions, not measured): 1 short → 10.5 % lost. 2 short → 5.1 % lost, 8.2 % other code.
  3 short (`shade_cloth_on`) → 1.5 % lost, **16.5 % logged as another code**. 1 long
  (`shade_cloth_off`) → 4.3 % logged as another code, and 6 % of the right ones stamped more
  than 100 ms late (up to ≈ 1 s).
- **Cost:** `/markers.csv` is the ground truth for controlled spike tests, cleaning and the
  reference-logger alignment. A wrong code is worse than a missing one; "2 short" also resets
  the daily litre counter (`firmware/logger/logger.ino:768`).
- **Fix:** take the edges in a GPIO interrupt (CHANGE) that stores `millis()` in a small
  queue and feed `marker_update()` from it; or run the decoder from a 1 ms timer task. Minimum:
  use the non-blocking conversion with `background()` in every build. Give the operator
  feedback (LED blink count = decoded code).

### H4 — A failure in the field is silent; the buffer covers about 10–11 h

- **Where:** the sketch drives no LED or buzzer. Telegram alerts exist only for `PUMP_FAULT`
  and `TANK_LOW` (`firmware/logger/logger.ino:1017`, `1129`, `1267`, `1559`) and `HAS_WIFI`
  is 0 (`firmware/libraries/PvDaq/src/pv_config.h:58`). The ring holds 4096 lines
  (`firmware/libraries/PvDaq/src/pv_store_logic.h:39`); after that the oldest segment is given
  up (`firmware/libraries/PvDaq/src/pv_store_logic.c:126`).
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
  (`firmware/logger/logger.ino:318`).
- **What happens:** a PWM charge controller chops the module current once the battery is
  near full. A single 1.1 ms sample (V and I taken one after the other) then lands at random
  in the on or off phase: the row shows either state, not the mean, in exactly the
  `charge_limited` periods.
- **Fix:** set averaging so one reading spans many PWM periods (e.g. 256 × 1.1 ms × 2 ≈ 0.56 s);
  needs the controller's PWM frequency (scope it once). Note for the paper: even then the
  chip's `power` = mean V × mean I, which is not the mean power under PWM.

### M2 — A card that mounts but refuses writes triples the buffer use

- **Where:** `sd_back` is reported as soon as a mount succeeds
  (`firmware/libraries/PvDaq/src/pv_store_logic.c:107`), `sd_lost` again when the next write
  fails (`firmware/libraries/PvDaq/src/pv_store_logic.c:44`) — once per row.
- **[SIM]** mount ok, every append fails, 60 rows → 182 ring records (60 rows, 61 `sd_lost`,
  60 `sd_back`). The ring then lasts about 3.8 h instead of 11.4 h, and `/events.csv` grows by
  ≈ 17 000 lines a day.
- **When:** damaged FAT after a power cut, write-protected or worn-out card.
- **Fix:** report `sd_back` only after the first write that succeeded (or once per outage, as
  `ring_full` already is).

### M3 — Internal flash failing + one card outage = later rows lost although the card works

- **Where:** a row goes straight to the card only while no segment exists
  (`firmware/libraries/PvDaq/src/pv_store_logic.c:93`). A failed append still opens a segment
  (`firmware/libraries/PvDaq/src/pv_store_logic.c:150`–`172`), and a segment that does not
  exist is given up only at the third row (`firmware/libraries/PvDaq/src/pv_store_logic.c:212`),
  while every row opens a new one.
- **[SIM]** flash appends fail, card out for 2 rows, card back: **598 of 598 following rows
  lost**, card healthy, until a reboot. If the flash recovers, nothing is lost.
- **Fix:** if the ring cannot take a line and the card is up, write it to the card; do not
  count a segment whose first append failed; after N failed appends set `ring_ok = 0` with one
  event.

### M4 — I2C bus hang: recovery unproven, and it takes five sensors at once

- **Where:** `firmware/logger/logger.ino:517`–`527` restarts the Wire driver after 3 silent
  rows; the comment itself says `[ASSUMPTION]`. No bus-clear (9 clock pulses) is done here, and
  none was found in the core's `esp32-hal-i2c.c`.
- **What happens:** RTC, BME280, PaHub and both INA226 share one bus. One chip holding SDA low
  removes time, ambient, V, I and `bat_V` together; rows go on undated and the detectors stop.
  There is no escalation if the restart does not help.
- **Fix:** before `Wire.begin()` clock SCL 9 times as a GPIO and send a STOP; count the
  restarts in a column; after K failed restarts `ESP.restart()` (at most once an hour).
  Hardware: a switched supply for the I2C sensors, so the firmware can power-cycle them.

### M5 — One dead back-sheet probe stops all detectors; a new probe needs a reflash

- **Where:** the detectors need all of T1..T5 (`firmware/logger/logger.ino:581`–`584`). The
  ROM table is compiled in (`firmware/logger/logger.ino:135`); a ROM that is not in it is "not
  logged" (`firmware/libraries/PvDaq/src/pv_log_logic.c:299`).
- **Cost:** raw rows continue, but `p` and `alarm` stay empty until someone reflashes with a
  laptop; in `CTRL AUTO` no event starts.
- **Fix:** a serial command that stores the ROM table in NVS (the `claude/vigilant-ride`
  branch had one, `docs/STATUS.md` §5); mount the two spare probes now as T6/T7.

### M6 — Pump files bypass the buffer (pump builds)

- **Where:** `firmware/logger/logger.ino:796` (`/pump_log.csv`),
  `firmware/logger/logger.ino:1170` (`/PPYYYYMMDD.csv`) and
  `firmware/logger/logger.ino:445` (`/rom_scan.txt`) write only `if (sd.ok())`.
- **Cost:** the per-row pump voltage, current, duty and flow of a spray during a card outage
  are gone (the per-event totals in `/ctrl_events.csv` survive). A failed side-file write also
  marks the card bad and forces a re-mount at the next row. Known and documented
  (`docs/paper/13-logger-robustness.md` §5); it matters once the flow-rate tests start.
- **Fix:** send both files through `pvstore_put()` as two more line kinds.

---

## Low

| ID | Where | What | Fix |
|---|---|---|---|
| L1 | `firmware/logger/logger.ino:1610` | A row that overruns 10 s makes the next one be skipped: Serial warning only, no event, no status bit | `pvlog_event("overrun", …)` and a counter |
| L2 | `firmware/libraries/PvDaq/src/pv_ds3231.cpp:41` | `T_encl`: RTClib `getTemperature()` does not check its read; a failed read returns **17.00 °C** (the buffer still holds the register address 0x11). This is the column that watches the 70 °C box | read registers 0x11–0x12 with the byte count checked |
| L3 | `firmware/logger/logger.ino:311` | `bat_V` has no fail counter and no event: a pump INA226 that drops out leaves an empty column silently | give it a `sens_fail` bit |
| L4 | `firmware/libraries/PvDaq/src/pv_ds18b20.cpp:51` | A probe that misses the convert command returns its previous value, CRC-valid (the stuck check needs 30 min). A real reading of exactly 85.0 °C is thrown away | accept; note in the paper's uncertainty text |
| L5 | `firmware/logger/logger.ino:400`, `firmware/libraries/PvDaq/src/pv_ds18b20.cpp:24` | The 60 s unknown-ROM scan re-runs `begin()` + `setResolution(12)`. DallasTemperature 4.0.6 rewrites the scratchpad **and copies it to EEPROM** whenever a probe's config byte is not 0x7F. Genuine probes: no write. A clone that reads back another value: one EEPROM write per probe per minute (1440 a day) | **5-min bench check:** print scratchpad byte 4 of each probe. Then scan with `OneWire::search` only, or `setAutoSaveScratchPad(false)` |
| L6 | `firmware/libraries/PvDaq/src/pv_log_logic.c:227`, `firmware/logger/logger.ino:714` | Events carry the time they were written (up to 10 s after they happened) and wait in RAM until the next row. A marker after one failed RTC read in the edge search has no UTC, although `pvlog_time_at` could give it | stamp events when queued; fall back to `pvlog_time_at` in `writeMarker` |
| L7 | `firmware/logger/logger.ino:1609` | The 10 s grid runs on `millis()`, the label is the RTC's whole second: steps of 9 or 11 s appear, more at 70 °C | start the grid on the RTC second edge |
| L8 | `firmware/logger/logger.ino:544`, `firmware/libraries/PvDaq/src/pv_probe_logic.c:36` | The probe check's clock switches between Unix time and uptime when the RTC comes and goes: each switch runs a check at once, so "stuck" can be flagged after 30 s instead of 30 min | feed it uptime only |
| L9 | `firmware/libraries/PvDaq/src/pv_flashring.cpp:18` | If LittleFS fails to mount it is formatted: buffered rows are erased, and the event says "first use" (`firmware/logger/logger.ino:1509`) | retry the mount; format only a blank partition; honest event text |
| L10 | `firmware/libraries/PvDaq/src/pv_sdcard.cpp:14`, `firmware/libraries/PvDaq/src/pv_pyr20.cpp:15`, `firmware/libraries/PvDaq/src/pv_bme280.h:21` | During a long outage every row re-mounts the card twice, re-opens the UART or re-allocates a driver object: heap churn for days. The hourly `health` event (`firmware/logger/logger.ino:682`) is the only monitor | bench: card out for 1 h, read "lowest heap" |
| L11 | `firmware/logger/logger.ino:151` | Watchdog margin is unmeasured: slowest row ≈ 7 s of sensor time-outs `[EST]` + a failed mount (two attempts) + a failed write. If one fault pushes every row past 30 s the logger restarts for ever and stores nothing | bench: card out **and** SDA held low, read `cycle_ms` |
| L12 | `firmware/libraries/PvDaq/src/pv_log_logic.c:558` | The result of `pvlog_format_row()` is ignored; on overflow a field is skipped but shorter ones after it are still added (shifted columns). Longest possible row today ≈ 390 of 400 characters (my count, every counter at 10 digits; ≈ 330 in practice), so no risk now, but a new column can cross | check the result; raise `PVLOG_LINE_MAX` |
| L13 | `firmware/logger/logger.ino:411`, `firmware/logger/logger.ino:1602` | Pump builds: protection and the event clock are not serviced during a failed mount (seconds `[EST]`; known, `firmware/libraries/PvDaq/src/pv_pump.h:9`); a spray can overrun by the length of a blocked row. Wi-Fi build: the ring shrinks to 128 KB, about 1 h (known, `docs/known-issues.md`) | `background()` around the mount; keep Wi-Fi off unless needed |

Hardware notes that no code can fix: use an industrial / high-endurance card (one synced
write per row, 8640 a day, hot box); an LIR2032 should not sit at 70 °C on a charging
RTC board — measure the box (`T_encl`) in the first days and shade or vent it.

---

## Checked and found sound

- Every wait is bounded: BME280 (own 200 ms / 100 ms limits), Modbus 300 ms, DS18B20 750 ms
  (library line 513), SD driver (500 ms waits, 3 tries per command), RTC edge 1.1 s.
- `millis()` wrap at 49.7 days: all differences are taken with wrap-around arithmetic.
- No heap in the row path; row text in a fixed buffer.
- A row is on the card once after a failed write or a power cut; a cut-off line cannot join
  the next row; files written by older firmware stay readable (version block per boot).
- T1..T7 by ROM: a missing probe cannot shift a column.
- INA226 "0 for a failed read" and "calibration lost" are caught; the BME280 unplugged case is caught.
- The card is never formatted; the loop watchdog is fed by the core on every pass.
- Ring size **[SIM]**: ≈ 7.1 KB per 32-line segment → 128 segments ≈ 1.05 MB of the 1.44 MB partition.

## Suggested order of work

1. H2 fix (a) and (b): small, pure firmware, testable on the PC simulator.
2. H3: marker edges by interrupt.
3. H4: status LED (needs one pin from `firmware/PINMAP.md`).
4. H1: decide the supply (supervisor: lamp power, cut-off), then the `bat_V` rule.
5. M2, M3: store logic, both reproducible today with `logger_sim.py`.
6. Bench session: L5, L10, L11 together with `docs/paper/13-logger-robustness.md` §9.

Scratch scripts of the simulations are not in the repo; each scenario is described above
closely enough to be rebuilt as a test with `firmware/tools/logger_sim.py`.
