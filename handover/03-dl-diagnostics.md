# Handover 03 — DL readiness, Step 3: resolution and learning curve (VALIDATION ONLY)

Date: 2026-12-05. Branch `dl-readiness` (pushed). Results: `docs/dl_readiness/step3/results.md`.

## Commits, in order

| Commit | What |
|---|---|
| `34faee8` | Prereg addendum §6a (lead's additions: threshold rule, 1-min timing CIs, secondary matched-FA recall; 1-min tools) — before any Step 3 number |
| `a9c11d4` | `dl/diagnostics.py` + tests — before the real runs |
| `04e6081` | Pre-registered results as run (3a `resolution.json`, 3b learning curve + figure), unchanged |
| `3f61c65` | Deviation D1 (prereg §6b) + `--minor-negative` flag — before its run |
| this commit | D1 results, `results.md`, handover, napkin |

## What was done

- 3a: Sandia 5 min vs 1 min × 106 vs 14 fit days; threshold rule, NASIM-GBT, GRU; Step 2
  settings; report fold 34 days. Run time 8.3 min (pre-registered) + 8.6 min (D1).
- 3b: Jeddah villa 1, {7, 14, 30, 60, 90, 180, 216} training days × 3 subsets; NASIM-GBT, GRU,
  threshold rule; report fold 92 days. 5.8 min.
- Tests: `tests/test_dl_diagnostics.py` (2) + Steps 1–2 tests: 11 passed.

## Deviation D1 (found in the pre-registered 3a run)

The 1-min NASIM trained on all 106 days scored 0 % recall while the same model on 14 days
scored 45 %. Cause: my addendum §6a.4 trained 1-min models with minor rises (2–3 °C) neutral
but scored alarms on them as false alarms. At p ≥ 0.95, 1.44 FA/day under the parity scorer vs
0.07 with minor rises neutral (tune fold: 181 spikes, 172 minor rises). D1 makes minor rises
ordinary negatives in 1-min training (as at 5 min). Documented in the prereg before its run;
both runs reported. The 5-min rows are identical in both runs.

## Key results (validation only)

- **3a (D1):** GRU recall drops 30.5 pp from 5 to 1 min; NASIM drops 34.6 pp — the 1-min task
  is harder for both. Cutting 106 → 14 days costs the GRU 26.9 pp and NASIM 4.5 pp. The
  pre-registered reading rule says "not separable" (intervals overlap); the extra comparison
  says the GRU's gap to NASIM comes from **amount of data**, not resolution
  (gap −15 pp at 106 days, −38 pp at 14 days, both 5 min).
- **NASIM vs threshold rule at 1 min:** the rule wins, 89.2 % vs 61.5 % (−27.7 pp, −38.1 to
  −18.9); matched FA ≤ 0.10 (secondary): 62.6 % vs 57.4 % vs GRU 45.0 %. NASIM does not pull
  ahead at 1 min with 5-min-tuned settings and fixed v1.0 thermal parameters.
- **1-min timing:** delay from rise start: rule 9.0 min, NASIM 5.0, GRU 4.3; lead to peak:
  rule 6.0, NASIM 8.0, GRU 9.0 min (detected events only).
- **3b:** NASIM 91 % at 7 days, 94.5–94.8 % from 14 days, 0 FA/day from 60 days. GRU 37 % at
  7 days → 72 % at 90 days → 66–67 % at 180–216 days, FA/day 0.39–0.65 at every size.
  **Days the GRU needs to come within 5 pp of NASIM: not reached** (primary and matched).

## Decisions and why

- D1 run added (bug in my own addendum, documented before running the fix); the pre-registered
  run is kept and shown.
- 1-min NASIM was not re-tuned (pre-registered: Step 2 settings); stated as a limit.

## Files changed

`dl/diagnostics.py`, `tests/test_dl_diagnostics.py`, `docs/DL_READINESS_PREREG.md` (§6a, §6b),
`docs/dl_readiness/step3/*`, this file, `.claude/napkin.md`.

## Open questions

1. Should NASIM be re-tuned at 1 min (8 trials on the 1-min tune fold) before the supervisor's
   data arrive? If their data are 1-min, Step 4 re-tunes everything anyway (prereg H4).
2. The 1-min threshold rule beats NASIM by 28 pp here; for the paper that is the more
   important finding than DL vs NASIM.
3. The Sandia GRU (hidden 64) is 66.6 KB, just over the estimated 64 KB budget.

## Exact next step

Step 4: `python -m dl.score_all --data <parquet>` — threshold rule, CUSUM, NASIM-GBT, GRU,
1D-CNN on the prereg §1 split for new data (60/20/20 % of complete days), 8-trial budget each,
TEST scored once with a marker file; writes `out/dl_readiness/<dataset>/results.md` + figures.
Needs a 1-min path (reuse the D1 1-min arm) and a 5-min path (Step 2).
