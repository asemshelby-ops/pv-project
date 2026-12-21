# 15 - Logger field audit (branch `claude/fervent-bell-op5q3g`, from main d3b2085; numbered 15 after main's handovers 13 and 14)

Date: 2026-12-21. Cloud session. **Report only: no firmware, analysis or test file changed.**

## Goal and "Done when"
List every way `firmware/logger` + `firmware/libraries/PvDaq` could lose data, freeze or write
wrong values in a multi-week outdoor campaign (70 degC box, power cuts, SD faults, watchdog
resets), ranked High / Medium / Low, each with file, line and a suggested fix.
Done when: `docs/LOGGER_FIELD_AUDIT.md` exists and every `file:line` it cites points at the
line meant (script check: 61 references, 0 bad; each line also read by eye), and
`git status` shows docs only.

## What was done
- Read all of `logger.ino` and all 50 files of `PvDaq/src`.
- Read the pinned library sources behind four findings: DallasTemperature 4.0.6, RTClib 2.1.4,
  Adafruit BusIO 1.17.4, arduino-esp32 3.3.8 (SD driver, LittleFS, Wire, loop task).
- Reproduced four findings on `firmware/tools/logger_sim.py` and one with a Monte-Carlo run of
  `pv_marker_logic.c` (all `[SIM]`, scratch scripts, not committed).
- Wrote `docs/LOGGER_FIELD_AUDIT.md`: 4 High, 6 Medium, 13 Low.

## Findings in one line each (details and lines in the report)
- H1 no low-battery behaviour: FAT card written until the supply collapses.
- H2 time: `timeValid` can latch false after one failed status read; no fallback after a power
  cut with a weak RTC cell; a stopped clock is accepted (60 rows, same timestamp, no flag).
- H3 marker presses: about 10 % lost; a 3-press code logged as another code in 16.5 % of trials.
- H4 failures are silent in the field; the ring covers about 10-11 h.
- M1 INA226 single 1.1 ms sample under PWM charging. M2 card that mounts but refuses writes:
  3 ring records per row. M3 flash failing + one card outage: later rows lost with a healthy
  card. M4 I2C hang recovery unproven. M5 one dead probe stops the detectors. M6 pump files
  bypass the ring.

## Decisions and why
- Report in the repo (not only in the chat): the next fix sessions need the line references.
- Severity by cost in THIS campaign (days of data / hours or one column / a row or a bench
  check), not by how hard the fix is.
- H1 is High only because the night-energy item of STATUS section 6 is still open.

## Checks run
- Reference check: 61 `file:line` references, 0 outside their file; each printed and read.
- `python3 -m pytest tests/test_logger_robustness.py -q`: 86 passed (code unchanged).
- NOT run: anything on the board; no ESP32 build (nothing to build).

## Files changed
`docs/LOGGER_FIELD_AUDIT.md` (new), `handover/15-logger-field-audit.md` (new),
`docs/progress.md`, `docs/known-issues.md`, `docs/STATUS.md` (section 15).

## Open questions
- H1: lamp power and the battery cut-off are the supervisor's decision (STATUS section 6).
- H4: which free pin for a status LED (PINMAP: 14 and 33 are reserved for Stage 2).
- M1: the charge controller's PWM frequency is not known (scope it once).
- L5: do our DS18B20 read back config byte 0x7F? (5-minute bench check).

## Exact next step
Ask Asim which finding to fix first. Recommended: H2 (a)+(b) in `pv_ds3231.cpp` /
`pv_log_logic.c`, with two new tests in `tests/test_logger_robustness.py` (failed status read;
RTC that stops), on a new branch from `main`.
