# Exploratory Follow-Up — NREL System 4 (1-min): 3-Seed DL Ensembles & Causal Rolling Thresholds

Date: 2026-12-07 (reproducible script & wording audit 2026-12-10). **EXPLORATORY (validation fold only: 104 days, Apr–Jul 2016; TEST 140 days stays LOCKED).**
Reproducible script: `python -m dl.exploratory_ensemble_drift`.
Uses the winning model hyperparameters and frozen thresholds from `docs/dl_readiness/nrel_sys4_1min/results.md` (commit `edd2b4a`, selected on `fit`/`tune` only). **Optimism caveat:** the rolling-threshold hyperparameters (`window ∈ {30, 60}`, `cap ∈ {0.15, 0.20}`) and secondary `matched FA ≤ 0.10` operating points were evaluated on `val`, so the highlighted rolling and matched rows are exploratory and not pre-registered.
Summary JSON: `out/dl_readiness/nrel_sys4_1min/exploratory/exploratory_summary.json`.

## 1. Validation results (104 days, Apr–Jul 2016)

| Detector | Threshold | Val Recall | Val FA/day | Wind-lull Recall | Delay (min) | Matched Recall `FA ≤ 0.10` |
|---|---|---:|---:|---:|---:|---:|
| NASIM-GBT (frozen winter thr) | 0.92 | 79.3 % | 0.645 | 67.9 % | 5.0 | 61.2 % |
| 1D-CNN s0 / s1 / s2 (frozen) | 0.96–0.97 | 77.9 / 80.0 / 65.9 % | 0.366 / 0.423 / 0.241 | 67.1 / 71.1 / 46.4 % | 5.0 | 63.9 / 58.5 / 51.1 % |
| **1D-CNN 3-seed ensemble (frozen)** | 0.95 | **79.0 %** | **0.385** | **68.8 %** | **5.0** | **62.4 %** |
| GRU 3-seed ensemble (frozen) | 0.94 | 75.5 % | 0.462 | 59.5 % | 5.0 | 54.2 % |
| **NASIM + 1D-CNN-ens (frozen)** | 0.92 | **79.4 %** | 0.645 | 68.2 % | 5.0 | **65.1 %** |
| NASIM-GBT + roll30 (cap 0.20) | 0.92..0.96 | 68.1 % | 0.212 | 50.4 % | 5.0 | — |
| **NASIM-GBT + roll30 (cap 0.15)** | **0.93..0.96** | **67.7 %** | **0.192** | **50.1 %** | **5.0** | — |
| NASIM-GBT + roll60 (cap 0.15) | 0.93..0.96 | 65.9 % | 0.192 | 47.5 % | 5.0 | — |
| 1D-CNN-ens + roll30 (cap 0.20) | 0.94..0.98 | 71.3 % | 0.289 | 55.4 % | 5.0 | — |
| **1D-CNN-ens + roll30 (cap 0.15)** | **0.95..0.98** | **69.2 %** | **0.212** | **53.1 %** | **5.0** | — |
| GRU-ens + roll30 (cap 0.15) | 0.93..0.98 | 66.0 % | 0.231 | 43.1 % | 5.0 | — |
| **NASIM+CNN-ens + roll30 (cap 0.15)** | **0.94..0.97** | **68.2 %** | **0.154** | **50.4 %** | **5.0** | — |

*Rolling threshold (`roll30`): strictly causal — every 7 days, selects `thr` from `P_GRID_DENSE` on the trailing 30 strictly past days (`tune + val[:t]`) to maximize recall subject to `FA/day ≤ cap`, and applies it only to the next 7 unseen days.*

## 2. Day-block bootstrap 95% CIs (val fold)

| Comparison A − B | Recall diff (95 % CI) | FA/day A / B | ΔFA/day |
|---|---|---|---:|
| 1D-CNN 3-seed ens (frozen) − NASIM-GBT (frozen) | **−0.3 pp** (−2.1 to +1.8) | **0.385 / 0.645** | **−0.260** |
| GRU 3-seed ens (frozen) − NASIM-GBT (frozen) | −3.7 pp (−5.6 to −1.8) | 0.462 / 0.645 | −0.183 |
| NASIM + 1D-CNN-ens (frozen) − NASIM-GBT (frozen) | +0.2 pp (−1.2 to +1.7) | 0.645 / 0.645 | 0.000 |
| NASIM-GBT + roll30 (cap 0.15) − NASIM-GBT (frozen) | −11.6 pp (−13.6 to −9.5) | **0.192 / 0.645** | **−0.452** |
| 1D-CNN-ens + roll30 (cap 0.15) − NASIM-GBT + roll30 (cap 0.15) | +1.5 pp (−0.6 to +3.7) | 0.212 / 0.192 | +0.019 |
| NASIM+CNN-ens + roll30 (cap 0.15) − NASIM-GBT + roll30 (cap 0.15) | +0.5 pp (−1.1 to +2.1) | **0.154 / 0.192** | **−0.038** |

## 3. Takeaways

1. **Ensembling removes 1D-CNN's validation recall deficit and cuts false alarms 40%, but exceeds the ESP32 budget:** Averaging 3 1D-CNN seeds ties NASIM-GBT on recall (`79.0%` vs `79.3%`, CI `−2.1…+1.8 pp`) with **−0.260 fewer FA/day** (`0.385` vs `0.645`) and removes the `14.1 pp` single-seed spread (`65.9%–80.0%`). However, a 3-seed CNN ensemble is `~80 KB` (float32 weight proxy, above the `64 KB [EST]` ESP32 budget).
2. **Offline rolling-threshold simulation reduces seasonal FA drift, but is NOT directly deployable on the ESP32 as written:** Updating NASIM-GBT's scalar threshold weekly (`0.92 → 0.96`) from trailing 30 past days (`cap 0.15`, chosen after inspecting `val` where `cap 0.20` gave `0.212 FA/day`) lowers summer FA/day by **70%** (`0.645 → 0.192`) at **67.7% recall** and **5.0 min** delay. **Two critical caveats prevent direct rig deployment:** (a) *label circularity* — computing trailing `FA/day` works here only because the temperature-rise rule supplies labels automatically, whereas independent marker-button labels are not available weekly on an autonomous ESP32; and (b) *spray-cooling feedback* — once active spraying cools the module on a true alarm, the 3 °C rise is suppressed, so a hindsight rule-based self-labeler would misclassify cooled true spikes as false alarms and drift the threshold upward.
3. **Hybrid NASIM + 1D-CNN-ens shows no statistically significant gain over NASIM-GBT on `val`:** With frozen thresholds, the hybrid matches NASIM-GBT's false-alarm rate (`0.645` vs `0.645 FA/day`, Δ `0.000`) and recall (`79.4%` vs `79.3%`, `+0.2 pp`, CI `−1.2…+1.7 pp`). With `roll30 (cap 0.15)`, both its recall difference (`+0.5 pp`, CI `−1.1…+2.1 pp`) and FA/day difference (`−0.038`, CI `−0.106…+0.029`) cross zero. Its higher `65.1%` vs `61.2%` figure comes solely from the `val`-tuned secondary matched-FA column, at a combined model-size proxy of `~91 KB` (`10.8 + ~80 KB`, well above the `64 KB [EST]` ESP32 budget).

![Frozen winter threshold vs causal 30-day rolling threshold on NREL System 4](fig_exploratory_drift.png)
