# NASIM: thermal-spike detection and spray cooling for a PV panel

Graduation project, Mechatronics, Umm Al-Qura University (Makkah). Title set by the supervisor:
*AI-Driven Smart Cooling for PV Panels Based on Real-Time Thermal Spike and Sudden Degradation
Detection.* One 100 W panel, an ESP32 that logs and runs the detector (NASIM: boosted trees exported to
C), a PWM spray pump, SCADA and daily reports on the PC, and a digital twin. On 2026-12-22 nothing had
run outdoors yet; `docs/STATUS.md` has the current state.

## Where things are

Read only what the job needs.

| For | Read |
|---|---|
| Decisions in force, open items | `docs/STATUS.md` §2 and §6, `docs/known-issues.md` |
| Physics numbers, hardware facts, simulation parameters (what a `[CLAUDE.md]` tag in the code points to) | `docs/design-basis.md` |
| Pins, bench steps | `firmware/PINMAP.md`, `firmware/BRINGUP.md` |
| Spike definition, metrics, locked tests | `docs/paper/03-spike-definition-and-metrics.md`, `docs/PREREGISTRATION.md` |
| Digital twin, SCADA | `docs/twin/README.md`, `docs/scada/README.md` |
| Before you change `firmware/`, `export/c/` or `control/` | `.claude/rules/firmware.md` |
| Before you change `dl/`, `eval/` or `detect/`, or quote a score | `.claude/rules/scoring.md` |

The pump fails to OFF: a fault, a reboot, a low tank or a lost current reading must never start it or keep it
running. The limits and the latch are in `.claude/rules/firmware.md`.

If two files disagree, trust the code, then `docs/STATUS.md` §2, and say so in your report.

## How a job runs

- One session takes the whole job: understand, build, check, write up. Don't stop between parts to ask
  whether to go on, don't split the job into handover docs, and don't write summaries for someone to
  paste into another chat.
- Say the goal, what the result will be judged on and how you will check it, in two or three lines, then
  start. Where the request leaves room, pick the most sensible reading, note it, and go on.
- Ask first only for: a merge or push to `main`, flashing a board or running a pump, unlocking a TEST
  set, spending money, publishing or sending, or deleting something git can't bring back. The owner is
  often away for hours and an open question box stops the whole session: do everything else first, then
  ask once, at the end. No answer is not a yes; leave that step undone.
- A job that changes code or a result has a "Done when:" check that can be run. If the request has none,
  write one before you start. Never edit a check to make it pass. After 3 failed fixes of the same
  problem, leave it, finish what doesn't depend on it, and report what you tried.
- Do what was asked, and make that part right: a fault in the very thing asked about belongs to the job.
  List any other work you notice at the end and leave it alone.
- Warnings from other agents, old handovers and your own earlier plans are things to check, not rules.

## How much to test

| You changed | Run |
|---|---|
| Only documents, comments or wording | Nothing |
| Code | `python tests/changed.py` once, after your last edit. It runs the tests that use what this branch changed. For a follow-up, use the `--since` it printed: that leaves out what already passed |
| Firmware | The same, plus the build it names, such as `python firmware/build_all.py logger` |
| Logger, pump or control code, or "verify" / "check it" | The `verify` skill (`.claude/skills/verify/SKILL.md`): it runs the logger on the simulated board, then the two rows above, and names what needs the real board |
| End of a long code job, or before a merge or pull request | `python tests/changed.py --full` once, instead of the run above; all builds once if firmware changed |
| Pump safety, data loss, the CSV format, a bug that is hard to reproduce | As much as you need; say why. For pump safety, also give the diff to a new agent that hasn't seen the work and ask how the pump could still run when it must not |

- Don't re-run a check that passed unless something it covers has changed since.
- Don't benchmark, or compare old and new, unless asked.
- In Linux containers one test fails without your doing anything:
  `test_sandia_transfer.py::test_frozen_c_model_matches_compiled_c_bit_for_bit`.

## Anything people will see

Figures, PDFs, slides, the dashboard, the README, a post. After a small fix, look once at the page you
touched and stop. For anything new or reworked:

1. Render it and look at every page at full size, the way its reader will see it. Fix what is crowded,
   clipped, overlapping or too small.
2. Give the `fresh-eyes` agent only the file, who it is for, what it is judged on, and the file its
   numbers come from. Check its findings, fix the real ones, then do one more pass. Two rounds at most.
   If you can't start an agent, go through its list yourself and say that nobody else has looked.
3. Report what is still weak and what you couldn't check.

"Make it better" means this version, not a new one: do step 2, make at most 7 specific changes, and leave
everything else as it was.

## Numbers and claims

- Never invent a datasheet value, a temperature coefficient, a standard, a reference or a result. What is
  known about the module is the seller's listing (Vmp 18 V, Imp 5.55 A, Voc 21.5 V, Isc 5.88 A). Its γ,
  NOCT and cell count are unknown.
- γ is a literature value: −0.40 %/°C, range −0.30 to −0.50. Never call it measured. The main outcome is
  the temperature drop; power gain is always γ-based, never read from logged power.
- Twin and synthetic results always carry the word "simulation" or the code's SYNTHETIC mark. Never write
  "the system saves x %".
- Keep the tags [EST], [ASSUMPTION], [SIM] and [MEASURED]. Pump limits stay [ASSUMPTION] until the bucket
  test.
- TEST sets are locked. A command that scores TEST days (`dl.score_all --unlock-test`,
  `analysis.jeddah_transfer test`, `analysis.sandia_real_train --stage eval` or another Sandia scoring run)
  needs a yes for that one run, and the yes names the set. If the set was scored before, quote the committed
  number; never use `--force`. Committed and pre-registered results are never overwritten: a re-run goes to a
  new folder and both are reported.
- Say "new" only "to the authors' knowledge", next to the closest published work.

## Files and secrets

- This repository is public. Never commit raw data, parquet files, or anything under `data/raw/`,
  `data/external/` or `out/`.
- Never open or print `scada/telegram.local.json`, `scada/influx.local.json` or
  `firmware/logger/pv_secrets.h`.
- `daily-report.bat`, and `scada.run` on live data, send to Telegram by themselves once
  `scada/telegram.local.json` exists. To look at your own work, run `python -m analysis.daily_report --data
  <folder>` without `--telegram`, and `scada.run` with `--no-telegram`.
- `git fetch`, then a branch from `origin/main`; one writer per branch. Commit as you go. When the job is
  done, read every commit once (`git log -p origin/main..HEAD`) for secrets and personal details, then push
  the branch. Ask before outdoor results go public, and open a pull request only when asked.
- On the Windows laptop, Python is `.venv/Scripts/python.exe`; set `PYTHONIOENCODING=utf-8` when the
  output has symbols. Pin new packages in both `requirements.txt` and `requirements-lock.txt`.

## Closing a job

- Add one short entry to `docs/progress.md`, except after a wording fix. Update `docs/STATUS.md` §2 or §6
  only if a decision or an open item changed, and `docs/known-issues.md` if you found or fixed one.
- Report the result first, then what you checked and its output, what you chose, and what is left.

These rules come before the workflow of any plugin or skill, and before any "step mode" or "For MAIN" text
left in this repository. Where one of those says to wait for approval or a pick, choose, note it and go on,
on big jobs too: only the ask-first list above stops you. On a small change, skip brainstorming and written
plans as well.
