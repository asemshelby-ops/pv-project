# Hybrid v2 on Sandia PSEL 2020 — Physics Ablation, Local Re-Calibration, Physics-Informed GRU, Stacking

**Date:** `2026-12-02` · **Branch:** `hybrid-v2` · **Pre-registration:** [PREREGISTRATION.md](PREREGISTRATION.md) §13, frozen in `afb4262` before any experiment ran. *Note (2026-12-06): on the merge into `main` that section was renumbered §14; every "§13" below means §14 of the merged file (numbering erratum there).*
**Runs:** A `bebd619`, B `e3dc9b6`, C `e3f026c`, D `02854e7`. **Source of every result number below:** `docs/hybrid_v2_sandia/exp_{a,b,c,d}_*_summary.json`.

**Status: SECONDARY RESEARCH, test split reused. `NASIM-GBT v1.0` stays frozen.** `main`, tag `nasim-v1.0`, `nasim-v1-freeze`, `bench-v1`, `models/nasim_v1.0/`, `firmware/` and `export/c/generated/` were not touched. Nothing here was exported to C or flashed.

Data (from §13.1): Sandia PSEL, Albuquerque, 2020, 1-min, January excluded, zero wind at inference. Tuning on `val` (`2020-02-01`–`2020-07-16`, 167 days). One evaluation on `test` (`2020-07-17`–`2020-12-31`, 168 days, 591 spikes, **103 wind-lull** = `non_irradiance`). The test split was already used in §§7–12, so every test number here is secondary.

---

## Plain-language summary for the supervisor

1. We tried four ways to improve our spike detector (v1.0) on the US Sandia data; under the rule we fixed before running them, **none qualifies**, so v1.0 stays the official model for Makkah.
2. The physics inputs in v1.0 are useful: removing all of them lowers wind-lull detection from 90.3 % to 86.4 % at the same false-alarm rate, and the drop is statistically clear.
3. Re-fitting the panel's thermal constants to the Sandia site made the temperature model fit better (error 3.57 → 2.87 °C) but did not make the detector better or faster to train.
4. The neural-network options (C and D) detect more wind-lull spikes when trained on 5½ months (up to 97 %), but with only 14 days of local data they get much worse than v1.0, and that small-data case is our real situation in Makkah.
5. All of this is a re-analysis of data we had already looked at, from one site with 1-minute data, so it does not replace the Makkah field test.

---

## Pre-registered decision rule (§13.4, quoted verbatim)

> A `v2` candidate is promoted as a **positive `v2` candidate** if and only if ALL THREE conditions hold simultaneously:
> 1. **Strictly beats `NASIM-GBT v1.0` on wind-lull recall at matched `<= 0.20 FA/day`:** paired 95% CI for `candidate minus NASIM-GBT v1.0` wind-lull recall lies **strictly `> 0`** (using the conservative two-stage day+seed 95% CI where 5 seeds apply) at exact `test`-matched `<= 0.20 FA/day`, AND also at `val`-calibrated `<= 0.20 FA/day` while maintaining achieved `test FA/day <= 0.20`.
> 2. **Not worse than `NASIM-GBT v1.0` at `N = 14` days (cold-start):** on the exact `N = 14` day cold-start subsets (`1` chronological prefix + `5` random subsets `100..104`), keeps achieved `test FA/day <= 0.20` (both prefix and 5-random median) AND does not fall more than `2.0 pp` (`~2 / 103` spikes) below cold-start `NASIM-GBT` wind-lull recall on either `val`-calibrated `0.20 FA/day` (prefix & random median) or exact `test`-matched `<= 0.20 FA/day` (prefix & random median).
> 3. **ESP32-feasible `[ESTIMATE]` = `Yes`** under §13.3 item 6.
>
> **Otherwise, the candidate MUST be reported as a negative result** in `docs/HYBRID_V2_SANDIA.md`, and `NASIM-GBT v1.0` remains the frozen official model without modifying thresholds, splits, or criteria.

§13.3 item 6 gate: estimated flash `<= 256 KiB`, scratch RAM `<= 32 KiB`, inference `<= 50 ms`, zero wind input.

---

## Summary table — all candidates vs `NASIM-GBT v1.0` (Sandia 2020 test, 103 wind-lull spikes)

Each cell is **val-cal / test-matched**. *Val-cal* = the threshold chosen on `val` for ≤ 0.20 FA/day, applied unchanged to `test`. *Test-matched* = the threshold set on `test` so that FA/day ≤ 0.20. 5-seed models show the mean over seeds 0–4; FA/day max over seeds is in brackets. The paired Δ is the **candidate minus v1.0**, 95 % CI from a whole-day bootstrap (`n = 2000`, `seed = 0`); 5-seed models use the two-stage day+seed CI. The N = 14 column shows wind-lull recall on the cold-start subsets as **prefix / random-median**, first val-cal and then test-matched. Prefix values for 5-seed models are the mean over seeds.

| Model | Wind-lull recall (%) | Achieved test FA/day | Paired Δ wind-lull recall vs v1.0, pp [95 % CI] | N = 14 wind-lull recall (%) | ESP32 cost `[ESTIMATE]` (params · flash · ops/inference · latency) | Feasible |
|---|---:|---:|---|---|---|:-:|
| **`NASIM-GBT v1.0`** (= A1, 10 feat.) | **77.7 / 90.3** | 0.060 / 0.190 | reference | vc 68.9 / 72.8 · tm 86.4 / 86.4 | 1,406 · **37.24 KiB measured** · 281 · 0.026 ms | Yes |
| A2: no `cusum_d/S` (8 feat.) | 77.7 / 89.3 | 0.060 / 0.185 | +0.0 [−4.0, +3.9] / −1.0 [−3.1, +0.0] | vc 43.7 / 62.1 · tm 77.7 / 84.5 | 1,414 · 37.46 KiB · 266 · 0.025 ms | Yes |
| A3: no physics (7 feat.) | 78.6 / 86.4 | 0.077 / 0.190 | +1.0 [−4.1, +6.5] / **−3.9 [−7.7, −0.9]** | vc 80.6 / 67.0 · tm 82.5 / 81.6 | 1,380 · 36.55 KiB · 266 · 0.025 ms | Yes |
| B: re-fitted physics (`u0, u1, C`; `v_cal`) | 79.6 / 90.3 | 0.077 / 0.196 | +1.9 [−1.7, +6.4] / +0.0 [−2.8, +2.8] | vc 77.7 / 72.8 · tm 86.4 / 83.5 | 1,410 · 37.26 KiB · 281 · 0.026 ms | Yes |
| *GRU raw 5-ch (reference, not a §13 candidate; 5 seeds)* | *95.3 / 97.5* | *0.129 [0.155] / 0.188 [0.196]* | *+17.7 [+10.3, +26.9] / +7.2 [+1.9, +13.5]* | *vc 64.1 / 60.2 · tm 56.9 / 82.5* | *5,761 · 28.54 KiB · 84,864 · 4.06 ms* | *Yes* |
| C: physics-informed GRU (6-ch; 5 seeds) | 92.0 / 95.9 | 0.135 [0.155] / 0.177 [0.196] | +14.4 [+6.9, +23.4] / +5.6 [**−0.004**, +12.0] | vc 73.8 / 22.3 · tm 62.7 / 51.5 | 5,857 · 28.93 KiB · 86,996 · 4.15 ms | Yes |
| D: stacking (10 feat. + OOF GRU → GBT; 5 seeds) | 94.8 / 97.3 | 0.104 [0.125] / 0.188 [0.196] | +17.1 [+9.6, +25.8] / +7.0 [+2.0, +12.8] | vc 55.7 / 68.9 · tm 88.9 / 76.7 | 7,177 · 66.05 KiB · 85,145 · 4.09 ms | Yes |

Cost notes. Only v1.0's flash is measured; it is the Xtensa `.text` of the frozen model. A2, A3 and B are scaled from it. The GRU and D figures assume a hand-written float32 C99 GRU runtime that does not exist in the firmware yet (scratch RAM 2.34 KiB for the 5-ch GRU and D, 2.38 KiB for C). D also needs the 50-tree m2cgen GBT beside the GRU. D's cost is for seed 0; across seeds it is 7,163–7,205 params and 65.68–66.79 KiB. Every value passes the §13.3 gate.

![Hybrid v2 summary, real data, Sandia 2020](hybrid_v2_sandia/fig1_hybrid_v2_summary.png)
*Figure 1 — real data, Sandia 2020, SECONDARY (test reused). (A) Paired Δ wind-lull recall vs v1.0 with 95 % CIs (day+seed for 5-seed models); a model can pass Criterion 1 only if both of its bars lie entirely to the right of 0. (B) Wind-lull recall at val-cal ≤ 0.20 FA/day vs local training days N (random-subset median; 167 d = full val); the dotted red line marks the N = 14 gate. D was run only at N = 14 and 167, so its line between them is not data. (C) Test-matched wind-lull recall vs estimated operations per inference. v1.0 and B coincide at 281 ops / 90.3 %, and the raw GRU sits under D.*

### Secondary metrics (§13.3 items 1–5)

| Model | Overall recall (%) | Paired Δ overall recall, pp [95 % CI] | Paired Δ FA/day [95 % CI] | Alarm→peak median, min (all / wind-lull) | Rise still to come, median % (all / wind-lull) |
|---|---:|---|---|---|---|
| v1.0 (A1) | 91.7 / 95.8 | reference | reference | 8.0/5.5 · 9.0/6.0 | 53.7/33.7 · 59.9/34.9 |
| A2 | 91.5 / 95.6 | −0.2 [−1.2, +1.0] / −0.2 [−0.8, +0.4] | +0.000 [+0.000, +0.000] / −0.006 [−0.036, +0.024] | 8.0/5.5 · 9.0/6.0 | 53.4/33.7 · 59.3/36.1 |
| A3 | 91.9 / 95.4 | +0.2 [−0.9, +1.3] / −0.3 [−1.3, +0.5] | +0.018 [+0.000, +0.048] / +0.000 [−0.030, +0.030] | 8.0/6.0 · 9.0/6.0 | 54.6/33.5 · 58.2/35.1 |
| B | 92.7 / 95.9 | +1.0 [+0.0, +2.2] / +0.2 [−0.4, +0.8] | +0.018 [+0.000, +0.042] / +0.006 [−0.018, +0.030] | 8.0/6.5 · 9.0/6.0 | 55.5/34.1 · 59.6/35.4 |
| *GRU raw 5-ch* | *97.2 / 98.4* | *+5.5 [+3.4, +7.9] / +2.6 [+0.9, +4.4]* | *+0.069 [+0.017, +0.124] / −0.002 [−0.073, +0.064]* | *9.0/6.4 · 9.0/6.3* | *61.6/36.5 · 64.1/38.7* |
| C | 95.8 / 97.8 | +4.1 [+2.2, +6.3] / +2.1 [+0.4, +3.9] | +0.075 [+0.023, +0.129] / −0.013 [−0.081, +0.057] | 8.6/6.2 · 9.0/6.3 | 57.4/34.7 · 60.2/35.6 |
| D | 97.3 / 99.0 | +5.6 [+3.5, +7.9] / +3.2 [+1.6, +5.0] | +0.044 [−0.000, +0.090] / −0.002 [−0.065, +0.061] | 8.8/6.4 · 9.0/6.4 | 61.2/37.7 · 65.0/40.4 |

Cells are val-cal / test-matched. In the timing columns the val-cal pair comes first and the test-matched pair second. 5-seed timing values are the mean of the per-seed medians. IQRs are in the JSON files.

---

## Verdicts under §13.4

Criterion 2 reference: cold-start `NASIM-GBT` at N = 14, wind-lull recall **68.9 / 72.8 %** val-cal (prefix / random-median, FA/day 0.042 / 0.083) and **86.4 / 86.4 %** test-matched. Exp A's own A1 run and the Exp B learning curve give identical values. Pass = each of the four values ≥ reference − 2.0 pp, and both FA/day ≤ 0.20.

| Candidate | C1: Δ wind-lull CI > 0 at test-matched AND val-cal (with test FA/day ≤ 0.20) | C2: N = 14 (FA/day prefix / rand; Δ vs reference, pp: vc-prefix, vc-rand, tm-prefix, tm-rand) | C3: ESP32 | **Verdict** |
|---|---|---|---|---|
| **A2** | **Fail.** tm [−3.1, +0.0]; vc [−4.0, +3.9] | **Fail.** 0.036 / 0.071 ok; −25.2, −10.7, −8.7, −1.9 | Pass | **Negative** |
| **A3** | **Fail.** tm [−7.7, −0.9] (significantly *worse*); vc [−4.1, +6.5] | **Fail.** 0.143 / 0.089 ok; +11.7, −5.8, −3.9, −4.9 | Pass | **Negative** |
| **B** | **Fail.** tm [−2.8, +2.8]; vc [−1.7, +6.4] | **Fail.** 0.077 / 0.083 ok; +8.7, +0.0, +0.0, **−2.9** (tm random median 83.5 vs 86.4 %, i.e. 3 of 103 spikes) | Pass | **Negative** |
| **C** | **Fail.** tm day+seed CI [−0.004, +12.0] is not strictly > 0 (2/5 seeds individually > 0); vc [+6.9, +23.4] with FA/day 0.135 (max 0.155) would pass alone | **Fail.** prefix FA/day **0.716** (max 2.774) > 0.20; +4.9, −50.5, −23.7, −35.0 | Pass | **Negative** |
| **D** | **Pass.** tm [+2.0, +12.8]; vc [+9.6, +25.8] with FA/day 0.104 (max 0.125); 5/5 seeds > 0 in both modes | **Fail.** 0.046 / 0.089 ok; **−13.2, −3.9**, +2.5, **−9.7** | Pass | **Negative** |
| *GRU raw 5-ch (reference only)* | *Pass (tm [+1.9, +13.5]; vc [+10.3, +26.9], FA/day 0.129)* | *Fail: prefix FA/day 0.283 > 0.20; −4.9, −12.6, −29.5, −3.9* | *Pass* | *(not a candidate)* |

**Outcome: no positive v2 candidate.** All four pre-registered candidates (A2, A3, B, C) and D are reported as negative results. `NASIM-GBT v1.0` remains the frozen official model, and no thresholds, splits or criteria were changed. The binding constraint is Criterion 2, the cold-start condition, which every candidate fails. Only D also passes Criterion 1.

---

## Findings by experiment

### A — Physics ablation (`analysis/sandia_hybrid_v2_ablation.py`)
- A1 reproduces frozen v1.0 exactly (`v1_reproduction_max_abs_dp = 0.0`).
- The physics features carry little split gain on 167 days: `excess_per_g` 2.39 %, `cusum_d` 0.24 %, `cusum_S` 0.52 %; `rise_5m` 39.33 % and `rise_2m` 30.08 % dominate. Removing all three (A3) still costs −3.9 pp [−7.7, −0.9] test-matched wind-lull recall (86.4 vs 90.3 %). Removing only `cusum_d/S` (A2) gives −1.0 pp [−3.1, +0.0].
- At N = 14 the residuals matter more. A2's val-cal prefix wind-lull recall falls to 43.7 % (v1.0: 68.9 %).

### B — Locally re-fitted physics (`analysis/sandia_hybrid_v2_recal.py`)
- Fitted Sandia constants, each with its replay RMSE as fitted vs Makkah placeholder:

  | N (prefix days) | `u0` | `u1` | `C` (kJ/K) | `v_cal` (m/s) | τ at `v_cal` (min) | RMSE fitted vs placeholder (°C) |
  |---:|---:|---:|---:|---:|---:|---|
  | 7 | 19.97 | 7.61 | 23.6 | 2.70 | 15.0 | 3.32 vs 3.73 |
  | 14 | 21.80 | 6.72 | 21.7 | 2.66 | 14.1 | 3.33 vs 3.76 |
  | 30 | 23.32 | 6.02 | 18.9 | 2.53 | 12.6 | 3.14 vs 3.58 |
  | 167 | 24.75 | 5.05 | 18.7 | 2.71 | 12.5 | 2.87 vs 3.57 |

- A better thermal fit does not give a better detector. On full val, test-matched wind-lull recall is identical to v1.0 (90.3 %, Δ +0.0 [−2.8, +2.8]). The two sensitivity variants also tie: fixed `v = 1.5 m/s` gives 90.3 %, Δ +0.0 [−7.4, +6.8], and the wind-free 2-parameter fit (`u0`, `C`) gives 90.3 %, Δ +0.0 [−2.7, +2.8].
- Cold start, random-median val-cal wind-lull recall, B vs frozen-Makkah `NASIM-GBT`:
  - N = 7: 45.6 vs 30.1 %; B's prefix FA/day is 0.637.
  - N = 14: 72.8 vs 72.8 %.
  - N = 30: 69.9 vs 78.6 %.
  
  Re-fitting the physics does not shorten the cold start.

### C — Physics-informed GRU (`analysis/sandia_hybrid_v2_gru.py`)
- Adding `cusum_d` as a sixth channel does not help the GRU. Paired against the 5-ch raw GRU (day+seed CI):
  - wind-lull recall −3.3 pp [−9.0, +1.2] val-cal and −1.6 pp [−5.2, +1.5] test-matched;
  - overall recall −1.4 pp [−2.8, −0.1] val-cal.
- Over the five seeds, test-matched wind-lull recall ranges 93.2–98.1 %.
- At N = 14 the model is unstable. The winter prefix gives mean FA/day 0.716 (max 2.774), and random-median val-cal wind-lull recall is 22.3 %. At N = 30 that recall is 54.4 % (5-ch raw GRU: 68.0 %).

### D — Stacking (`analysis/sandia_hybrid_v2_stacking.py`)
- The meta-GBT puts 91.72–93.93 % of its split gain on `gru_score`, so it behaves essentially as the GRU.
- D vs the raw 5-ch GRU from the same run is not significant:
  - +0.6 pp [−1.7, +3.3] test-matched wind-lull recall;
  - +1.9 pp [−1.3, +6.2] val-cal wind-lull recall.
- At N = 14 the 5 prefix seeds range 11.7–80.6 % val-cal wind-lull recall (mean 55.7 %). This, together with the random-median test-matched 76.7 %, is why D fails Criterion 2.
- Reproducibility caveat: D retrained its base GRUs. Their test probabilities are not identical to the earlier 5-seed GRU run; the max |Δp| per seed is 0.197, 0.097, 0.162, 0.049 and 0.056 (`raw_gru_p_test_parity_max_diff`). The D-vs-raw-GRU comparison above uses D's own base GRUs.

---

## Limitations

1. **Single site.** All results come from one Sandia array in Albuquerque. Its fitted thermal mass (`C` = 18.7 kJ/K on 167 days) and wind regime differ from our 100 W module in Makkah. Nothing here transfers to Makkah without the §11 field evaluation.
2. **Test split reused.** The Sandia test window was already evaluated in §§7–12, so every CI and verdict above is secondary, not a blind confirmation. A negative verdict is still informative, but a positive one would only have been a hypothesis.
3. **1-minute data.** The Sandia data are 1-min averages, whereas our logger samples every 10 s. Alarm-to-peak times are quantised to whole minutes, `persist = 2` means a 2-minute confirmation lag, and sub-minute irradiance ramps are smoothed.
4. **Makkah parameters.** v1.0, A, C and D compute `cusum_d/S` with the frozen Makkah placeholder thermal constants (literature placeholders, not measured on our module). Experiment B shows that these fit Sandia worse (replay RMSE 3.57 vs 2.87 °C fitted) but that refitting does not change detection. The constants for our own module remain unmeasured.
5. **Cost figures are estimates.** Only v1.0's flash is measured. The GRU-based options assume a float32 GRU runtime that has not been written or compiled for the ESP32.
6. **N = 14 comparison.** For 5-seed models the prefix value is a seed mean, compared with a single-seed v1.0 prefix. The random-subset medians use seed 0 for every model, as §13.2 specifies.

---

## Reproducibility

```bash
.venv/Scripts/python -m analysis.sandia_hybrid_v2_ablation             # Exp A
.venv/Scripts/python -m analysis.sandia_hybrid_v2_recal                # Exp B
.venv/Scripts/python -m analysis.sandia_hybrid_v2_gru --workers 5      # Exp C
.venv/Scripts/python -m analysis.sandia_hybrid_v2_stacking --workers 5 # Exp D
.venv/Scripts/python -m analysis.sandia_hybrid_v2_figures              # Figure 1 (reads the four JSONs only)
.venv/Scripts/python -m pytest tests/test_sandia_hybrid_v2_*.py
```
