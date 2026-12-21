# 13 - Campaign 1 readiness dry run (branch `claude/determined-cerf-b7syvm`)

Date: 2026-12-20. Claude Code cloud session. All data in this step is SYNTHETIC.

## Goal and "Done when"
Check the whole chain is ready for the first outdoor days: logger file -> SCADA historian ->
alarms (NO_DATA included) -> pvlib baseline -> daily report PDF, on a good day and on bad
days. Telegram OFF, no secrets, default firmware build unchanged.
Done when: `python -m pytest tests/test_campaign_dryrun.py -q` passes (23 tests) and
`python -m analysis.campaign_dryrun` runs all five scenarios with no stage crashing.

## What was done
- `analysis/campaign_dryrun.py` (new). The files are written by the firmware's own C code
  (`pv_log_logic.c` + `pv_store_logic.c`, compiled through `firmware/tools/logger_sim.py`),
  so the header, column order, CRLF line ends, version line, boot events, LittleFS ring
  and torn writes are the firmware's, not a copy. The physics (clear-sky POA, two clouds,
  a 25-min wind lull at 14:20, Faiman + 6.3-min lag, PWM controller V/I) and the detector
  values are a stand-in, labelled SYNTHETIC.
- Scenarios: `good`; `missing_hour` (power off 11:30-12:30 local, POWERON boot);
  `stuck85` (T3 at 85.0 for 90 min, the whole bus at 85.0 for one row); `corrupt` (torn
  write, 0xFF line, 512 NULs before a row, damaged date, damaged T1); `midnight` (card out
  23:50-00:20 UTC across the UTC day change, task-watchdog reboot at 00:00:10 UTC).
- Each scenario goes through: SCADA serial ingest with the PC clock following the data
  (NO_DATA checked as `run_serial` does), SCADA folder ingest on a card copy growing in
  37,123-byte chunks, `analysis.ingest.read_logger`, `twin.pvlib_baseline`, and the daily
  report from the folder and from the historian (`telegram=False`).
  Also run by hand: `scada.run --folder ... --no-telegram` (live) and `--replay` on the
  corrupt card; both served the page and the API.

## Results (after the fixes)
| Scenario | SCADA serial | SCADA folder | analysis | report | alarms seen |
|---|---|---|---|---|---|
| good | 8640 | 8640 | 8640 | GOOD | detector only |
| missing_hour | 8280 | 8280 | 8280 | PROBLEM | NO_DATA raised 60 s into the gap, cleared at 12:30 |
| stuck85 | 8640 | 8640 | 8640 | PROBLEM (T1-T5 bad) | TEMP_SENTINEL, PROBE_FAULT; T max 53.6 |
| corrupt | 8640 | 8637 (4 bad lines) | 8639 | CHECK | SD_ERROR |
| midnight | 8640 | 8640 | 8640 | CHECK | SD_OUTAGE, SD_ERROR |

## Bugs found and fixed (one test each in tests/test_campaign_dryrun.py)
1. SCADA stored DS18B20 85.0 / -127.0 as temperatures (module 85 degC on the HMI, no alarm).
   Now NULL + `ds_sentinel` bits + `TEMP_SENTINEL` (prio 1). Shared constant
   `data.schema.DS18B20_SENTINELS_C` (analysis/ingest.py uses it too).
2. SCADA ignored `probe_flag`. Now stored, `PROBE_FAULT` (prio 2) names the bits.
3. A torn line cut to an older format's width (14/16/21/41.. fields) was stored as a row and
   then won (INSERT OR IGNORE) over the full row the logger writes again. A line shorter than
   its file's header is now bad. Longer rows under an old header still load (existing test).
4. `scada.replay.load` crashed with UnicodeDecodeError on 0xFF bytes. Now `errors="replace"`.
5. NUL bytes before a row lost the row in the SCADA and its RTC time in the analysis. Both
   now drop NULs first.
6. The historian kept no `bat_V`, `T_encl`, `probe_flag`: the report from `--db` could not
   check battery or box. Added as tags (older historians get the columns, empty); the report's
   note lists only the columns that are really missing.
Files: scada/ingest.py, scada/model.py, scada/replay.py, analysis/ingest.py,
analysis/daily_report.py, data/schema.py, docs/scada/tag-list.md (regenerated). No file
under firmware/ changed.

## Decisions and why
- Rows with a damaged cell or date stay dropped in the SCADA (existing test
  `test_comments_repeated_headers_and_broken_lines_are_not_rows` requires it); the offline
  analysis keeps them with the cell empty. Documented in known-issues, not changed.
- New alarms follow the TEMP_FAIL pattern (sensor group, priority 1/2), so they reach
  Telegram in live mode like TEMP_FAIL does.

## Tests
- `tests/test_campaign_dryrun.py`: 23 passed. Against the code before the fixes: 18 failed,
  5 passed (missing hour, midnight, file format: no bug there).
- Full suite before: 859 passed, 3 skipped, 1 failed (`test_sandia_transfer.py::
  test_frozen_c_model_matches_compiled_c_bit_for_bit`, already failing before this step).
  Full suite after: 883 passed, 3 skipped, 2 failed: the same Sandia C-model failure, and
  `test_daily_report.py::test_the_historian_gives_the_same_day_as_the_files`, which asserted
  the old limit ("Battery" = na because the historian had no bat_V). That line now asserts the
  stricter thing the test is named for: the historian's battery check equals the files' one
  (not na). After that edit: test_daily_report + SCADA + dry-run tests 69 passed.

## Still risky for real outdoor data
See docs/known-issues.md "Campaign 1 dry run". Short: one masked probe blinds the detectors
that need all five; the labeller can merge a cloud rise with a lull rise; SCADA vs analysis
row counts differ on damaged cells; serial ingest never tried with the board; every threshold
is [ASSUMPTION]; the detector values are a stand-in.

## Follow-up 2026-12-21: bad probes (decision Asim)
- Rule: a probe is bad when empty (failed read, 85 / -127 sentinel) or flagged by `probe_flag`
  (DEV or STUCK bit). Offline detectors use the mean of the good probes while >= 3 of T1..T5
  are good (`config.MIN_GOOD_PROBES = 3`); fewer -> the row is skipped (the usual
  DET_RESET_AFTER_FAILS bridging applies). Usable rows with < 5 good: `probe_degraded = 1`.
- Code: `analysis/ingest.py` (`good_probes`, `n_good_probes`, `probe_degraded`, segment rule,
  `detector_frame` empties flagged probes; `drop_probe_flagged` kept unchanged for
  `control/analyze.py`'s own filter), `analysis/daily_report.py` (`detector_rows`; T1-T5 check
  note, PDF line, Telegram line), `config.py`.
- stuck85 dry run: before, 540 rows lost to the detectors; now 540 degraded rows, 1 stopped
  row (the whole-bus glitch, bridged), one detector run all day.
- Tests: `tests/test_degraded_probes.py` (6, 7 incl. the batch-B one fail on the old code);
  `tests/test_batch_b.py::test_pc_ingest_keeps_probe_flagged_rows_as_degraded_...` replaces the
  old "flagged rows are dropped" assertions (the rule it checked was changed by this decision).
  `tests/test_audit_ingest_sentinels.py`: one masked probe now leaves the row usable and
  degraded; the "split after five" test masks 3 probes (2 good) to keep testing the split, and
  checks that 5 rows with one masked probe do NOT split.
- NOT changed: the ESP32 on-board detectors still need all five probes (`logger.ino`), and the
  SCADA HMI's T_module still averages every value present. Parity gap in known-issues.

## Open questions
- Change the firmware's on-board detectors to the same 3-of-5 rule (keeps PC/board parity)?
- Run the dry run on Windows (the team PC) once: `.venv\Scripts\python -m analysis.campaign_dryrun`
  (needs gcc on PATH, as the firmware tests do).

## Exact next step
On the first real logged day, run `python -m scada.run --folder <card copy> --no-telegram` and
`python -m analysis.daily_report --data <card copy>` and compare row counts with this table.
