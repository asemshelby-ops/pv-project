# Step 3 — diagnostics (VALIDATION ONLY)

Pre-registration `466a18f`, addendum §6a `34faee8`, deviation D1 §6b `3f61c65`. Code `a9c11d4`
(+ D1 flag). Report folds are validation-only numbers; no TEST day was loaded. Settings are the
Step 2 selections, not re-tuned. 95 % intervals: day-block bootstrap (2,000 draws, seed 0).
Files: `resolution.json` (pre-registered run), `resolution_D1_minor_negative.json` (D1),
`learning_curve.json`, `learning_curve_runs.csv`, `fig_learning_curve.png`.

## 3a — Sandia: resolution × amount of data (report fold: 34 days, 2020-06-13 … 07-16)

Recall = all valid spikes at the tune-chosen point (FA/day ≤ 0.20 on the tune fold). "Matched" =
secondary analysis (§6a.3): best recall with FA/day ≤ 0.10, threshold swept on the report fold
itself. Delay = rise start → first alarm; lead = first alarm → peak (medians, detected events).
"all" = 106 fit days (GRU: mean of seeds 0–2); "14 days" = mean of 3 random 14-day subsets.

| Detector | Res. | Days | Recall (95 % CI) | Wind-lull recall | FA/day (95 % CI) | Delay, min (CI) | Lead to peak, min (CI) | Matched recall (sec.) |
|---|---|---|---|---|---|---|---|---|
| Threshold rule | 5 min | — | 97.1 % (93.6–100) | 90.9 % | 0.000 | 10 (10–10) | 15 (10–20) | 97.1 % |
| NASIM-GBT | 5 min | all | 96.2 % (92.6–99.1) | 86.4 % | 0.150 (0.030–0.271) | 10 (10–10) | 17.5 (10–22.5) | 84.6 % |
| GRU | 5 min | all | 80.8 % (74.0–87.5) | 51.5 % | 0.220 (0.070–0.406) | 10 (5–10) | 18.3 (15–24.2) | 72.8 % |
| NASIM-GBT | 5 min | 14 | 91.7 % (88.1–94.8) | 77.3 % | 0.090 | 10 | 17.5 | 91.7 % |
| GRU | 5 min | 14 | 53.8 % (45.7–61.9) | 10.6 % | 0.040 | 10 | 20.0 | 57.7 % |
| Threshold rule | 1 min | — | 89.2 % (85.7–92.9) | 89.1 % | 0.208 (0.089–0.354) | 9.0 (9–9) | 6.0 (5.0–7.0) | 62.6 % |
| **D1** NASIM-GBT | 1 min | all | 61.5 % (52.6–69.2) | 29.1 % | 0.178 (0.030–0.328) | 5.0 (5.0–6.0) | 8.0 (7.0–9.5) | 57.4 % |
| **D1** GRU | 1 min | all | 50.3 % (39.9–58.3) | 1.2 % | 0.198 (0.079–0.346) | 4.3 (3.3–4.8) | 9.0 (8.0–11.0) | 45.0 % |
| **D1** NASIM-GBT | 1 min | 14 | 57.8 % (48.1–65.6) | 8.5 % | 0.248 | 4.5 | 8.7 | 52.1 % |
| **D1** GRU | 1 min | 14 | 34.0 % (25.2–41.0) | 0.0 % | 0.089 | 3.3 | 10.5 | 36.6 % |
| *Pre-registered run* NASIM-GBT | 1 min | all | 0.0 % | 0.0 % | 0.000 | — | — | 0.5 % |
| *Pre-registered run* GRU | 1 min | all | 45.8 % (35.5–53.7) | 0.0 % | 0.109 | 4.0 | 9.3 | 39.1 % |
| *Pre-registered run* NASIM-GBT | 1 min | 14 | 44.8 % | 3.0 % | 0.079 | 5.0 | 9.0 | 41.7 % |
| *Pre-registered run* GRU | 1 min | 14 | 35.7 % | 0.0 % | 0.079 | 4.0 | 10.3 | 38.3 % |

The pre-registered 1-min rows are invalid as a comparison (deviation D1: minor rises were
neutral in training but false alarms in scoring; NASIM's tune rule then chose p = 0.999).
The 5-min rows are identical in both runs.

**Effects (D1 run, recall, paired on the same resampled days):**

| Effect | GRU | NASIM-GBT |
|---|---|---|
| Resolution = 1 min all − 5 min all | −30.5 pp (−42.5 to −20.8) | −34.6 pp (−43.0 to −28.0) |
| Amount at 5 min = all − 14 days | +26.9 pp (+20.4 to +34.9) | +4.5 pp (+2.7 to +6.6) |
| Amount at 1 min = all − 14 days | +16.2 pp (+11.2 to +20.8) | +3.8 pp (−0.6 to +8.1) |
| GRU − NASIM-GBT, all days | 5 min: −15.4 pp (−21.2 to −9.9); 1 min: −11.3 pp (−17.9 to −5.3) | |
| NASIM-GBT − threshold rule | 5 min: −1.0 pp (−3.0 to 0.0); 1 min: **−27.7 pp (−38.1 to −18.9)** | |

**Reading (pre-registered rule):** for the GRU the resolution effect (−30.5 pp) and the amount
effect (+26.9 pp) lie inside each other's intervals → **"not separable with these data"**.
Two facts the rule does not use, but which answer the question better:
1. The 1-min drop hits NASIM-GBT just as hard (−34.6 pp). It is not a GRU problem: the 1-min
   task (its own labels, ~6.7 spikes per tune day vs ~3 at 5 min) is harder for both learned
   models with these settings.
2. The amount effect is GRU-specific: 106 → 14 days costs the GRU 26.9 pp, NASIM 4.5 pp. The
   GRU–NASIM gap is −15 pp with 106 days and −38 pp with 14 days at 5 min.
So the GRU falls behind NASIM because of **the amount of data**, not because of the resolution.

**Does NASIM pull ahead of the threshold rule at 1 min? No.** At 1 min the rule (89.2 % at
0.208 FA/day, no training) beats NASIM-GBT (61.5 % at 0.178) by 27.7 pp. At matched FA ≤ 0.10
(secondary) the gap shrinks: rule 62.6 %, NASIM 57.4 %, GRU 45.0 %. Limits: NASIM's 1-min
settings come from Step 2 at 5 min (not re-tuned, as pre-registered) and its 1-min features use
the fixed v1.0 thermal parameters. The learned models alarm ~4–5 min earlier than the rule
(delay 4.3–5.0 vs 9.0 min), but only on the events they detect, which are fewer.

## 3b — Jeddah villa 1 learning curve (report fold: 92 days, 2023-03-01 … 05-31)

Median (min–max) over 3 random day subsets; 216 = all fit days (GRU: seeds 0–2; NASIM one model).
Threshold rule (no training): 94.8 % at 0.000 FA/day, matched 94.8 %.

| Days | NASIM recall | NASIM FA/day | GRU recall | GRU wind-lull | GRU FA/day | NASIM matched (sec.) | GRU matched (sec.) |
|---:|---|---|---|---|---|---|---|
| 7 | 91.4 % (90.9–93.2) | 0.326 | 37.0 % (31.5–43.8) | 9.0 % | 0.478 | 81.0 % | 20.3 % |
| 14 | 94.5 % (94.0–95.3) | 0.076 | 43.5 % (40.9–59.1) | 19.7 % | 0.391 | 94.5 % | 25.8 % |
| 30 | 94.8 % (94.5–95.1) | 0.022 | 52.9 % (48.2–58.6) | 34.4 % | 0.413 | 95.1 % | 34.9 % |
| 60 | 94.8 % (94.5–94.8) | 0.000 | 61.2 % (50.5–65.4) | 41.8 % | 0.413 | 95.1 % | 31.5 % |
| 90 | 94.8 % (94.3–94.8) | 0.000 | 72.4 % (66.9–74.5) | 54.9 % | 0.652 | 95.3 % | 37.8 % |
| 180 | 94.8 % | 0.000 | 66.4 % (62.8–74.2) | 50.8 % | 0.435 | 95.3 % | 44.3 % |
| 216 | 94.8 % | 0.000 | 66.9 % (66.7–69.5) | 48.4 % | 0.435 | 95.3 % | 44.3 % |

Figure: `fig_learning_curve.png`. The 216-day GRU seeds reproduce Step 2 exactly
(66.7 / 69.5 / 66.9 %).

**Days the GRU needs (pre-registered rule: median recall within 5 pp of NASIM-GBT at FA/day ≤ 0.20):
not reached** at any size up to 216 days. Secondary (matched FA ≤ 0.10): not reached either.
NASIM-GBT is within 0.3 pp of its plateau from 14 days and reaches 0.00 FA/day from 60 days.
The GRU's recall rises with data up to ~90 days and then flattens at 66–72 %, with FA/day above
the budget at every size.

## Label circularity at 1 min (Step 2 of the D2 task; no training)

**1-min spike label** (`analysis.sandia_spikes.label_1min` → `find_rises_1min`, `config`):
signal = mean of the back-sheet sensors, **not smoothed** (median 1, mean 1). A rise is found at
sample *i* when **T[i] − min(T over the last 10 min, i.e. samples i−10 … i) ≥ 3.0 °C**
(`SPIKE_WINDOW_MIN = 10`, `SPIKE_THETA_C = 3.0`); its onset is the time of that minimum, its
peak the first sample not exceeded in the next 5 min (`SPIKE_PEAK_HOLD_MIN = 5`). It is a valid
spike if cos zenith at the onset ≥ 0.20. Rises of 2–3 °C are "minor" (ordinary negatives
under D1).

**1-min threshold rule as run in Step 3** (fixed, not tuned): alarm when
**T[k] − T[k−10] ≥ 3.0 °C** (the `rise_10m` feature, same unsmoothed signal), then 10-min
silence.

**Comparison.** Same signal, same 10-min window, same 3.0 °C. The only difference is
endpoint-minus-endpoint (rule) against current-minus-window-minimum (label). Because
T[k−10] ≥ min(T over k−10 … k), every time the rule fires the label condition is also met at
or before that sample: the rule is a slightly stricter copy of the label. It misses a spike
only when the minimum lies inside the window (endpoint difference < 3 °C while the max–min
rise ≥ 3 °C), or through the 10-min silence and the scorer's windows. **So the rule's advantage
over NASIM at 1 min is partly by construction, as at 5 min** (where the label *is* the rule).
NASIM-GBT is also given `rise_10m` as one of its ten inputs at both resolutions. The tuned
window and threshold of the D2 rule are compared with the label in the D2 section below.
