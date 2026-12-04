# Handover 01 — DL readiness, Step 1: data contract and ingest adapter

Date: 2026-12-05. Branch `dl-readiness` (new, from local `jeddah-transfer` at `3212517`,
which is `7ce8211` + two Claude Code setup commits). Not merged anywhere.

## What was done

1. `git fetch`; created branch `dl-readiness`. No `.claude/napkin.md` existed; created it.
2. `docs/DL_DATA_CONTRACT.md`: required columns (timestamp with time zone, `Tm`, `G`, `Ta`;
   `wind`, `P` optional), resolution (1 min preferred, 5 min accepted, coarser refused),
   minimum length (60 complete days and 100 valid spikes, team choice [EST]), gap rules
   (never filled; a gap starts a new segment), unit warnings, and the check results.
3. `dl/ingest.py`: `python -m dl.ingest --src <folder|file> --out <parquet>` maps CSV / Excel /
   parquet / Sandia NetCDF to `t_local, Tm, Ta, G, wind, P`, stores site and mapping in the
   parquet metadata, and prints a data-quality report (also saved as `.report.json`).
   Spikes are counted with the existing `analysis.jeddah_transfer.label` on 5-min means;
   the Sandia file goes through the existing `analysis.sandia_ingest` loader.
4. `tests/test_dl_ingest.py`: 5 tests (time zones, refusal without `--tz`, ambiguous columns,
   5-min resampling identical to `jeddah_after.resample_5min`, folder ingest with one spike
   and parquet round trip).
5. `pyarrow==26.0.1` added to `.venv` and pinned in `requirements.txt` / `requirements-lock.txt`.

## Results (run on this laptop)

- `pytest tests/test_dl_ingest.py tests/test_jeddah_transfer.py tests/test_sandia_ingest.py`:
  26 passed.
- Jeddah villa 1: 210,816 rows, 300 s, 732 complete days, **2,704 valid spikes** (1,012 / 618 /
  1,074) = TRAIN + VAL + TEST of the Jeddah report, same cause split.
- Jeddah villa 2: 2,347 spikes, identical from the original workbook and from the cached CSV.
- Sandia: 240,692 daytime rows, 60 s, 333 complete days, **918 valid spikes** (139 / 509 / 270)
  = the 5-min Sandia counts of the Jeddah report.
- `met.csv` (weather mast) refused: no module/ambient temperature column.
- Parquet outputs: `out/dl_readiness/{jeddah_v1,jeddah_v2,jeddah_v2_cache,sandia}.parquet`
  (git-ignored).

## Decisions and why

- Spike count at 5 min for every data set: the only labeller that exists for both sites is
  the 5-min one; this keeps counts comparable and reuses frozen code. Native 1-min labelling is
  deferred to Step 3a.
- Jeddah-only cleaning (flat `Tm`, `Ta` 0…55 °C) is not in the generic adapter; it changed no
  spike count on villa 1.
- Minimum length 60 days / 100 spikes: [EST] team choice so that each chronological split has
  events; Step 3b will replace it with evidence.
- Naive timestamps require `--tz`; the adapter refuses to guess a time zone.

## Files changed

`dl/__init__.py`, `dl/ingest.py`, `tests/test_dl_ingest.py`, `docs/DL_DATA_CONTRACT.md`,
`requirements.txt`, `requirements-lock.txt`, `.claude/napkin.md`, this file.

## Open questions

1. Pre-registration: `docs/DL_READINESS_PREREG.md` must be committed before Step 2 if Step 2
   reports any TEST number. Proposed: make it the next step (2a) before the DL baselines.
2. `analysis/dl_models.py` already has `CausalConv1DNet` (and a dilated variant); Step 2 can
   use it as the 1D-CNN/TCN instead of writing a new one. Confirm.
3. The GRU in `jeddah_transfer` reads 4 channels including wind; NASIM does not use wind.
   "Same features for each model" in Step 2 needs a decision: drop wind from the GRU, or give
   NASIM the same raw channels? (Recommendation: no wind for any model, as in NASIM.)
4. Is the 60-day / 100-spike minimum acceptable to the lead, or should it wait for Step 3b?

## Exact next step

Step 2a (proposed): write and commit `docs/DL_READINESS_PREREG.md` — hypotheses, models
(threshold rule, CUSUM, NASIM-GBT, GRU, causal 1D-CNN from `analysis/dl_models.py`), equal
tuning budget (same number of trials per model), chronological whole-day splits per data set,
metrics (event recall, FA/day at the VAL-chosen ≤ 0.20 point, detection delay, size in KB,
ESP32 fit), and the decision rule. Then Step 2: the fair DL baselines on validation folds.
