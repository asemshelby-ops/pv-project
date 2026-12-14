# 11 - Daily data report of the campaign (branch `daily-report`, from main 91cab2f)

Date: 2026-12-14. Cloud session (project thread "Build daily Campaign 1 auto-report").

## Goal and "Done when"
Each evening of Campaign 1 the team gets one page on the day's data (completeness, gaps,
sensor checks, plots, thermal spikes) and a short Telegram message through the existing
SCADA notify. Done when: `.venv/Scripts/python -m pytest tests/test_daily_report.py -q`
passes (13 tests) and `python -m analysis.daily_report --data <folder>` writes the PDF.

## What was done
- `analysis/daily_report.py`: reads the logger day files (analysis.ingest) or the SCADA
  historian (read-only), builds the summary, renders one A4 page (PDF + PNG), writes
  summary.json / spikes.csv / telegram.txt, optionally sends message + PDF.
- `analysis/ingest.py`: the local-time + segment step of `read_logger` moved, unchanged,
  into `localise_and_segment(df)` so the historian reader uses the same rule.
- `daily-report.bat` (Windows double-click / Task Scheduler), `docs/daily-report.md`,
  `tests/test_daily_report.py`, `.gitignore` (+ `daily-report.cfg`).

## Decisions and why
- Spikes come from `analysis/events.py` (the paper's labelling), not a new rule: one
  definition of a spike in the repo.
- Telegram reuses `scada.notify.load_config` and `TelegramClient` (same bot, same chat,
  same redaction). `scada/notify.py` is NOT edited (another thread is refreshing it); only
  `sendDocument` is added, inside daily_report.py.
- Test data is never sent unless `--allow-test`, and then starts with "TEST".
- One send per day of data (`sent.json`), so a scheduler that fires twice does not spam.
- All limits are screening limits `[ASSUMPTION]`, listed in docs/daily-report.md section 3.
- Power is shown as "what the charge controller takes", never as module maximum power.

## Checks run
- tests/test_daily_report.py: 13 passed.
- Full suite on the Linux cloud machine: 835 passed, 3 skipped; `test_frozen_c_model_matches_compiled_c_bit_for_bit` builds a Windows DLL (`__declspec`) and cannot compile there (not touched by this work; run the suite once on the laptop).
- By eye: pages for a clean and a faulty synthetic day, files and historian give the same
  numbers. NOT run: on real logger data (none exists yet), on Windows, with the real bot.

## Open questions
- Which computer holds the day's data each evening (SD copy on a teammate's laptop, or the
  SCADA on the live serial link)? The scheduler line in docs/daily-report.md assumes one.
- The limits (battery 11.8 / 11.0 V, box 60 / 70 degC, 3 degC sensor deviation) should be
  revisited after the first real week.
- The historian lacks bat_V / T_encl / probe_flag / cycle_ms; add them as tags if the team
  ends up running the report from the historian.

## Exact next step
On the campaign laptop: pull `daily-report`, run `daily-report.bat` on the first real day,
compare the page with what the team saw at the rig, then create the 18:30 scheduled task.
