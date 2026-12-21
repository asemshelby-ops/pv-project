# 14 - ESP32 detectors on the good probes (branch `claude/board-probe-rule-1797858188`)

Date: 2026-12-22. Claude Code cloud session. Stacked on PR #6 (`claude/determined-cerf-b7syvm`,
still open on GitHub when this branch was cut): it needs PR #6's PC rule (`config.MIN_GOOD_PROBES`).
Nothing was flashed.

## Goal and "Done when"
The board's on-board detectors follow the PC's bad-probe rule of 2026-12-21; SCADA masks T6/T7
sentinels and its module-temperature tile uses only the good probes.
Done when: `python -m pytest tests/test_board_probe_rule.py tests/test_scada_good_probes.py -q`
passes and `python firmware/build_all.py logger` compiles every logger build with 0 own warnings.

## What was done
- Rule (board = PC): a probe is bad when empty, 85 / -127 degC, or flagged (DEV / STUCK bit) in
  the row's `probe_flag`; detectors use the mean of the good T1..T5 when >= `MIN_GOOD_PROBES` (3)
  are good, else the row gets no detector output (`ST_DET_SKIPPED`, the usual 5-row reset).
- `firmware/libraries/PvDaq/src/pv_probe_logic.c/.h`: `probe_is_sentinel`, `probe_detector_inputs`
  (bad probe -> NAN, returns the good count). `pv_config.h`: `constexpr int MIN_GOOD_PROBES = 3`.
- `firmware/logger/logger.ino`: detector input from `probe_detector_inputs`; `complete` needs
  `n_good >= MIN_GOOD_PROBES`. `rowPanelMeanT()` (controller gates, Wi-Fi status page) uses the
  same rule: mean of the good probes, NAN with < 3 (before: NAN if any probe empty, 85 counted).
- `export/c/nasim.c`: one `back_mean()` for features, threshold and CUSUM: mean of the non-NaN
  values (same loop and division as before with 5 values -> bit-identical).
- `detect/features.py` `back_mean()` used by `features.py`, `threshold`/`baselines`, `cusum`,
  `cusum_inc`: the PC streaming detectors had the same gap (`sum(t)/len(t)` = NaN on a masked
  probe after PR #6). Uses built-in `sum()` as before (Python >= 3.12 sums with compensation),
  so results with 5 probes are unchanged bit for bit.
- SCADA: `T6` (tank water) and `T7` are now tags (kept in the historian); 85 / -127 stored empty
  with `ds_sentinel` bits 5 / 6 -> `TEMP_SENTINEL` names them. `model.t_module` (tile, charts,
  alarm texts) and the Grafana copy (`influx_bridge`) = mean of the good probes; a display value,
  shown with 1-2 good probes too, empty only with none.
- Docs: decisions.md, known-issues.md, scada/README.md, tag-list.md (46 tags), BRINGUP §17 row 5b
  (bench check), config.py / analysis/ingest.py comments.

## Firmware build (arduino-cli 1.3.1, esp32:esp32 3.3.8, libraries pinned in sketch.yaml)
| Build | Before (22d7fdb) | After | Change |
|---|---|---|---|
| logger (default) | 560,282 B flash / 36,968 B RAM | 560,566 B / 36,968 B | +284 B flash, RAM same |
| logger_pump | 578,337 | 578,597 | +260 |
| logger_pump_float | 582,181 | 582,449 | +268 |
| logger_wifi | 1,393,370 | 1,393,642 | +272 |
| logger_bucket | 578,513 | 578,781 | +268 |
| nasim_replay | 349,772 | 349,836 | +64 |
All OK, 0 own warnings (4 library warnings, as before). Sizes from the Linux toolchain here;
earlier notes (560,346 B) were from the Windows PC.

## Tests
- `tests/test_board_probe_rule.py` (12): constant board = PC; `probe_detector_inputs` cases and a
  2000-row random cross-check against `analysis.ingest.good_probes`; `back_mean` bit-identical with
  5 values; **stuck-at-85 day: board (C logic via ctypes + logger.ino's row loop mirrored) and PC
  (read_logger -> detector_frame -> stream) give the same rows, p, alarm bits and features on all
  4,319 rows, incl. the 540 degraded rows; 1 row stopped on both sides**; the Python detectors
  (threshold, CUSUM, features) agree with the C ones on that day.
- `tests/test_scada_good_probes.py` (10).
- Full suite: 913 passed, 3 skipped, 1 failed (the Sandia C-model test, failing before this step too).

## Decisions and why
- The board's row loop (`complete` / in_window / det_fails) cannot run on the PC; the test mirrors
  it line by line (`board_outputs`). Everything else is the firmware's own C.
- The SCADA tile shows a mean with 1-2 good probes (existing tests and the request: "average only
  the good probes"); the board's `rowPanelMeanT` keeps the >= 3 rule because it gates the pump.

## Open questions
- On the board: run BRINGUP §17 row 5b once the logger is on the bench.
- The probe cross-check's own median still counts 85 / -127 as values (known-issues).

## Exact next step
Merge PR #6, retarget this PR to `main`, then run BRINGUP §17 row 5b on the bench.
