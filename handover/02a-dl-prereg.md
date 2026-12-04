# Handover 02a — DL readiness, Step 2a: pre-registration and adapter fixes

Date: 2026-12-05. Branch `dl-readiness` (pushed to `origin/dl-readiness`).

## Pre-registration

**`docs/DL_READINESS_PREREG.md` committed alone as `466a18f580aa0286d6ac87ca9c0f4e120f163881`**,
before any Step 2 number existed, and pushed immediately (remote timestamp).

## What was done

1. Adapter fixes (commit `764b612`):
   - Length / spike minimum is now a warning: shorter data are ingested and the report says
     "WARNING: below provisional minimum …, see Step 3b" (also on stderr).
   - Stuck-sensor flag for any site: daytime runs of identical `Tm` ≥ 60 min without a gap are
     reported (runs, rows, spikes whose window touches them), never removed. Villa 1: 165 runs,
     2,718 rows; villa 2: 125 runs, 1,918 rows — exactly the rows the Jeddah study removed;
     0 spikes touched. Sandia: none.
   - `--tz` accepts a zone name if it has one UTC offset over the data period:
     `--tz Asia/Riyadh` works (= +3 h); a zone with daylight saving (`America/Denver`) is
     refused. Files without offsets and without `--tz` are still refused.
   - Tests: 7 in `tests/test_dl_ingest.py`, all pass.
2. Pre-registration (above): splits, models, 8-trial budget, metrics, H2.1, H2.2 (GRU with
   wind, exploratory, validation only), 3a, 3b, H4 and the decision rule.

## Check: "Jeddah 9 months" (from `docs/jeddah_transfer/frozen_val_selections.json`)

- The Jeddah file covers 2022-06-03 … 2024-06-03: **732 complete days** (both villas).
- **9 months = the training period only**: TRAIN 2022-06-03 … 2023-02-28 = 271 days of villa 1.
  The GRU was fitted on the first 216 of them (to 2023-01-04), early-stopped on the last 55,
  and its threshold chosen on VAL (2023-03-01 … 05-31, 92 days).
- **The 14.6 % was measured on the TEST year** (2023-06-01 … 2024-06-03, villa 1 + villa 2,
  ~369 days each, 2,467 spikes) and it is the **wind-lull recall**, mean of seeds 0/1/2
  (12.4 / 20.2 / 11.1 %). The GRU's recall on all spikes was 37.4 %. NASIM's 92 % is also the
  wind-lull recall (all spikes 93.3 %). Summaries that compare "14.6 %" with another model's
  all-spike recall mix two metrics.
- That GRU had no class weighting, no tuning, and its best epochs were 22–24 of a 25-epoch cap
  (still improving); inputs `Tm, Ta, G, wind`, 30-min window. The new protocol fixes all four.

## Decisions [LEAD 2026-12-05]

No wind for any model in the primary comparison; one exploratory GRU-with-wind run; reuse the
causal 1D-CNN; minimum length as a warning; pre-registration before Step 2.

## Files changed

`dl/ingest.py`, `tests/test_dl_ingest.py`, `docs/DL_DATA_CONTRACT.md`,
`docs/DL_READINESS_PREREG.md`, this file, `.claude/napkin.md`.

## Open questions

- 64 KB ESP32 size budget is an estimate; the real budget is set by the firmware's free RAM.
- Sandia day folds in Step 3a at 1 min need a 1-min scorer: `jeddah_transfer.score` assumes
  5-min rows for observed hours; to be handled in Step 3 without changing the frozen code.

## Exact next step

Step 2 (lead said continue): `dl/baselines.py` implementing prereg §3–§6 for H2.1 and H2.2 on
the Jeddah villa 1 and Sandia 5-min report folds; results to `docs/dl_readiness/step2/`.
