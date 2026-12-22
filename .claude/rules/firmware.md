---
paths:
  - "firmware/**"
  - "export/c/**"
  - "control/**"
---

# Firmware

- The pump fails to OFF: a fault, a reboot, a low tank or a lost current reading must never start it or keep
  it running. Never remove, delay or loosen a protection, its limit or its latch (a trip waits for
  `PUMP RESET`) unless you were asked for that one by name. Even then, first find which trip fires
  (`/pump_log.csv`, or `TRIP:` on Serial) and compare the new limit with the pump's listed 0.5–0.7 A and its
  2 A fuse. If another trip fires, or the new limit is above the fuse, leave it, say why, and fix the real
  cause. Otherwise report the old value, the new value and what no longer trips.
- `firmware/libraries/PvDaq/src/pv_config.h` holds every pin and switch. Change it together with
  `firmware/PINMAP.md`. Never use GPIO 0, 2, 5, 12, 15, 6–11 or 16–17; 34–39 are input only; 14 and 33 are
  reserved and held LOW at boot.
- As flashed: `ENABLE_PUMP 0`, `HAS_FLOW 0`, `HAS_FLOAT 0`, `HAS_WIFI 0`, `HAS_ANEMOMETER 0`,
  `ENABLE_WASHOUT 0`, `ENABLE_BLOCKS 0`. Don't change a default unless asked. If the `logger` build changed
  size, report its flash and RAM before and after.
- The load is daily mode only: PWM charge controller, 12 V 9 Ah AGM battery, 12 V lamp. `LOAD R` stays in the
  code but is unused. PWM drives the pump only (20 kHz, 11 bit).
- The two INA226 units share the fixed address 0x41, one per PaHub port: 0 = panel, 1 = pump and battery
  (`bat_V`).
- Logic that can run on a PC lives in plain C (`pv_*_logic.c`) and is tested through
  `firmware/tools/logger_sim.py` and `control/clib.py`. Put new logic there, not in the `.ino`. The whole
  `logger.ino` runs on a PC too, on a fake board: `firmware/tools/pc_board.py`, `tests/test_logger_on_pc.py`.
- One CSV row every 10 s, format v7. A new column goes at the end. Change `data/schema.py` and
  `scada/model.py`, run `python -m scada.model`, which writes `docs/scada/tag-list.md`, and commit them
  together.
- The detectors use the mean of the good back-sheet probes, at least `MIN_GOOD_PROBES = 3`. The rule exists on
  the PC (`config.py`), on the board (`pv_probe_logic.c`) and in the SCADA: change all three or none.
- The RTC and the files are in UTC; the detector adds 3 h itself.
- "Compiles and passes the PC tests" is not "runs on the board". Say which one you have.
