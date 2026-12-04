# Handover 02 — DL readiness, Step 2: fair DL baselines (VALIDATION ONLY)

Date: 2026-12-05. Branch `dl-readiness`. Pre-registration `466a18f` (committed before any
number). Code `09fc058` (committed before the real run). Results:
`docs/dl_readiness/step2/results.md`, `jeddah.json`, `sandia.json`.
Command: `python -m dl.baselines` (8.2 min Jeddah, 5.4 min Sandia; logs in
`out/dl_readiness/logs/`). Both runs exited 0; nothing was restarted or changed.

**Every number below is on the report fold = validation only.** No TEST day was loaded.

## What was done

`dl/baselines.py` implements prereg §1–§6: Jeddah villa 1 and Sandia at 5 min; fit / tune /
report folds; threshold rule, CUSUM (κ/h grid on the tune fold), NASIM-GBT, GRU, causal 1D-CNN
(reused from `analysis/dl_models.py`) and the exploratory GRU+wind. 8 tune-fold trials per
trained model (default first, 7 random, sampler seed 0), √-class weighting, early stopping on
the tune fold (best epochs 5–20 of 60, so no model hit the cap), DL retrained with seeds 0/1/2.
Tests: `tests/test_dl_baselines.py` (windows, trial sampler) + `tests/test_dl_ingest.py`:
9 passed.

## Results (report fold, validation only)

| | Jeddah (92 days, 384 spikes) | Sandia (34 days, 104 spikes) |
|---|---|---|
| Threshold rule (= label) | 94.8 % at 0.000 FA/day | 97.1 % at 0.000 |
| CUSUM | 80.5 % at 0.413 | 76.9 % at 0.120 |
| **NASIM-GBT** | **94.8 % at 0.000** (10.1 KB) | **96.2 % at 0.150** (9.3 KB) |
| GRU, mean of 3 seeds | 67.7 % at 0.435 (21.4 KB) | 80.8 % at 0.220 (66.6 KB, too large) |
| 1D-CNN, mean of 3 seeds | 64.1 % at 0.341 (14.9 KB) | 68.9 % at 0.170 (26.7 KB) |
| GRU+wind (exploratory) | 62.8 % at 0.344 | 70.8 % at 0.100 |

Recall = all valid spikes. Wind-lull recall (non-irradiance): NASIM 95.1 % / 86.4 %; GRU 50.5 % /
51.5 %; 1D-CNN 44.8 % / 21.2 %.

- **H2.1** (better DL by tune fold vs NASIM, all-spike recall, paired day-block bootstrap):
  Jeddah — GRU chosen: **−27.1 pp (−32.7 to −21.9)**; Sandia — 1D-CNN chosen: **−27.4 pp
  (−34.3 to −21.3)**. The pre-registered prediction (NASIM ≥ DL) holds on both; both intervals
  are below 0. (On Sandia the GRU did better than the chosen CNN on the report fold, −15.2 pp,
  −21.2 to −9.9; still below NASIM.)
- **H2.2** (exploratory, GRU+wind − GRU): Jeddah −4.9 pp (−7.5 to −2.4); Sandia −10.1 pp
  (−16.9 to −4.9). Adding wind did not help the GRU on either site; it is not why the GRU is
  weak. (Jeddah wind is the assumed "Digital 2" channel.)
- **False alarms:** every DL seed met ≤ 0.20 FA/day on the tune fold but most exceed it on the
  report fold (Jeddah 0.31–0.47); NASIM stays at 0.000 / 0.150. The DL alarm threshold does not
  carry across seasons (tune Jan–Feb → report Mar–May on Jeddah).
- **Delay:** median from rise start is 10 min for every detector (= two 5-min samples), so at
  5 min this metric does not separate the models. Alarm → peak lead: 15–20 min for all.
- **ESP32 (≤ 64 KB, [EST] budget):** all fit except the Sandia GRU (hidden 64, 66.6 KB).
- The fair protocol roughly doubled the GRU on the same Jeddah VAL days compared with the old
  GRU (old: 33–37 % all-spike recall, threshold tuned on those same days; new: 67–70 %, not
  tuned on them, but at 0.40–0.47 FA/day), and it is still ~27 pp below NASIM.
- Read with the known limit: at 5 min the label equals NASIM's `rise_10m` input, and the
  threshold rule alone ties NASIM. A sequence model has to learn that rule; NASIM is given it.

## Decisions and why

- H2.1 picked the DL model by its best tune-fold trial (seed 0), as pre-registered; on Sandia
  this chose the 1D-CNN, which then did worse than the GRU on the report fold. Not changed.
- No setting was changed after the results; no re-run.

## Files changed

`dl/baselines.py`, `tests/test_dl_baselines.py`, `docs/dl_readiness/step2/*`, this file,
`.claude/napkin.md`.

## Open questions

1. Step 3a needs 1-min scoring: `jeddah_transfer.score` counts observed hours as 5-min rows.
   Plan: pass the 1-min frame through the existing 1-min Sandia tools
   (`sandia_spikes.label_1min`, `sandia_transfer.build_features_1min`, `score_1min`) rather
   than editing frozen code. Confirm.
2. Step 3b uses the Step 2 settings per model; on Jeddah that is GRU hidden 32 / head 16.
3. 64 KB budget still an estimate.

## Exact next step

Step 3 (diagnostics, validation folds only): 3a Sandia resolution (1 min vs 5 min) × amount
(all fit days vs 14 days, 3 subsets) for GRU and NASIM-GBT with Step 2 Sandia settings; 3b
Jeddah learning curve {7, 14, 30, 60, 90, 180, 216} days, GRU and NASIM-GBT, one figure.
