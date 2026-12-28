---
name: verify
description: Check a change to NASIM end to end before calling it done - run the real logger on the simulated board, the tests for what changed and the build, then say what only the real board can show. Use after any change to firmware/, export/c/ or control/, and when asked to "verify", "check it" or "does it work".
---

# Verify a NASIM change

Passing tests are not the goal. The goal is to have seen the changed thing work, and to say plainly what
nobody has seen yet. Do the steps in order, each once. Never flash a board or run a pump here.

Use the Python with the project's packages: `.venv/Scripts/python.exe` on the Windows laptop.

## 1. Say what must be true

`python tests/changed.py --list` shows the test files and builds for this change. Then write down in one or
two lines what the change must do, and what would show that it does not. Only wording changed: stop here.

## 2. Watch it work

**Logger, pump or control logic:** run the real `logger.ino` on the simulated board, with the fault or case
that the change is about. A plain run comes first:

    python firmware/tools/pc_board.py "run 60000"
    python firmware/tools/pc_board.py -DENABLE_PUMP=1 -DHAS_FLOW=1 "run 1000" "type PUMP RESET" "type CTRL MANUAL" "run 1000" "type PUMP 60" "run 5000" "set amps 2.5" "run 2000"

The second one must show `pump on`, then a trip and `pump off`. `@` lines come from the board, `|` lines from
Serial. Read them, and open the files of the card in `out/pc_board/board/`. For several starts in a row use
`Board` as in `tests/test_logger_on_pc.py`.

**A sensor, card or flash driver** (`pv_bme280`, `pv_ds18b20`, `pv_sdcard`, ...): the simulated board
replaces these files with fakes, so the run above says **nothing** about them. Compile the real driver with a
fake bus, as `tests/test_bme280_driver.py` and `tests/test_storage_drivers.py` do, and let the reads fail.

**Reports, analysis, SCADA:** run the program on made-up or replayed data and open what it wrote. Never with
`--telegram`; `scada.run` always with `--no-telegram`.

If it is a repair, show that the check fails on the old code. A check that passes both times proves nothing.

## 3. Tests and build

- `python tests/changed.py` once, after the last edit. If something fails, repair it and run only that again.
- Firmware: the build that `changed.py` names. It compiles five versions of the logger and takes many
  minutes. It needs `arduino-cli`, which is on the laptop. Not there: write "not built" in the report.

Don't repeat a check that passed unless something it covers has changed. After 3 failed repairs of the same
problem, stop and report. Never change a check to make it pass.

## 4. Report

Verdict first, in plain words. Then:

| | |
|---|---|
| **Seen working** | what ran, and the line or number that shows it |
| **Not checked** | every step that was left out, and why |
| **Only the real board can show** | the points below that this change touches, each with its section in `firmware/BRINGUP.md` |

What the PC can never show: real timing, wiring and voltages, real sensor values, what the real card, flash
and clock chip do in a fault, the pump's real current and flow, noise, heat, the radio. A build that compiles
has not run. If the change touches one of these, the verdict is "ready for the bench check", never "works".
