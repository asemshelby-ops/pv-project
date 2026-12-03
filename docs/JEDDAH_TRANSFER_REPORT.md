# Western Region (Jeddah) cross-site test — report (row B only)

Date: 2026-12-03. Branch `jeddah-transfer` (from `origin/nasim-v1-freeze`, tag `nasim-v1.0`).
Plan: `docs/PREREGISTRATION.md` §13.

| Step | Commit |
|---|---|
| Pre-registration (before the workbook was opened) | `1ad64dfbb60d3f649ee07dc0a290724d92d2f76b` |
| Code + frozen TRAIN/VAL selections (before TEST was scored) | `b5bdcf1` |
| TEST scored once (18:38:46, 46 s after `b5bdcf1`) | marker `docs/jeddah_transfer/TEST_EVALUATED.json` |

The marker's `frozen_code_commit` is `1ad64df`: it is the HEAD at the time of the fit, when the
code was still uncommitted; the same code was committed as `b5bdcf1` before TEST was scored.

**What was run:** row B (NASIM-GBT trained on Jeddah villa 1 TRAIN → Jeddah TEST), its
learning curve (full retrain), CUSUM tuned on Jeddah VAL, the GRU (3 seeds).
**Run after the primary result (same day, instruction of the project lead):** a second look at
the Jeddah TEST year with the §13.6 per-event scoring rule; rows A and C; the cell "row B →
Sandia TEST"; the 14-day threshold recalibration of the row A model; H2 and H3. These used the
Sandia file found in this checkout. They are in **§8** and are marked "run after the primary
result" wherever they appear. They are not pre-registered blind results: H1 was already known,
the Sandia TEST half was already used in earlier studies (§7–§10 of the pre-registration), and
the choices listed in §8.1 were made after the primary result. H1, the frozen selections,
`results.json` and the pre-registered design are unchanged (the section was only renumbered
§12 → §13).

All numbers are measured on public data from two house roofs in Jeddah. They say nothing
about our own module in Makkah.

## 1. Read this first: two things that limit what the result means

1. **NASIM-GBT equals the 3 °C / 10 min threshold rule here.** At 5-min sampling the label is
   "Tm rose ≥ 3 °C in 10 min", and that 10-min rise is one of NASIM's ten inputs. The threshold
   rule, which *is* the label, reaches the same recall as NASIM with zero false alarms
   (table 3). So H1 shows that a model given the label's own input beats a 2-parameter CUSUM;
   it does not show that NASIM detects a spike earlier or better than the simplest rule.
   Alarm-to-peak lead time is 20 min for both.
2. **Scoring deviation found after the TEST run (not corrected, TEST not re-scored).**
   §13.6 says each event is detected by the first alarm inside its own window. The committed
   code gives an alarm that lies inside two overlapping event windows to the earlier event
   only. A second rise that starts within the previous event's window is then counted as
   missed. Checked on VAL rows only: the threshold rule scores 94.8 % with the code and
   100 % with the rule as written; all 20 "missed" VAL events are of this kind. The same
   scorer is applied to every detector, so every recall below is understated by a similar
   amount (ceiling ≈ 93 % instead of 100 %). The comparison NASIM − CUSUM uses the same
   events for both. The lead asked for a labelled second look with the rule as written; it is
   in §8.2, next to the original numbers, which stay the primary result.

## 2. Data summary

| | Villa 1 | Villa 2 |
|---|---|---|
| Rows read (5-min, 2022-06-03 … 2024-06-03) | 210,816 | 210,816 |
| Dropped: `G < 0` / `G > 2000` / `Tm` out of range | 0 / 0 / 0 | 0 / 0 / 0 |
| Dropped: `Ta` outside 0..55 °C | 0 | 24 |
| Dropped: `Tm` flat ≥ 60 min in daytime | 2,718 | 1,918 |
| Usable daytime rows / days | 102,671 / 732 | 103,436 / 732 |
| Whole-degree `Tm` values | 86.4 % | 86.1 % |
| Time-zone check: median (irradiance peak − solar noon) | +2.6 min (685 days) | −13.2 min (729 days) |
| Wind check: corr("Digital 2", 10-min change of Tm − Ta), G > 600 | −0.217 (40,852 rows) | −0.203 (43,456 rows) |

- Time zone UTC+3: confirmed (both medians inside ±30 min).
- Wind assumption: the correlation is negative on both roofs, so "Digital 2 = wind speed" is
  not contradicted. It is weak, and the channel is coarse (median 1.0 m/s, many zeros).
- Quantisation is 86 %, higher than the ~75 % expected. Labels were not smoothed.
- Coordinates: fallback 21.5° N, 39.2° E (paper not readable by machine; lead's decision
  2026-12-03). Sensor tilt 20° south is an assumption, used only for the clear-sky index.

**Valid spikes (rise ≥ 3 °C in 10 min, cos zenith ≥ 0.20):**

| | Days | Spikes | Wind-lull (non-irradiance) | Irradiance | Mixed |
|---|---:|---:|---:|---:|---:|
| Villa 1 TRAIN | 271 | 973 | 418 | 220 | 335 |
| Villa 1 VAL | 92 | 384 | 122 | 98 | 164 |
| Villa 1 TEST | 369 | 1,347 | 472 | 300 | 575 |
| Villa 2 TEST | 369 | 1,120 | 408 | 332 | 380 |
| Villa 1 TEST, Oct–Feb | 152 | 629 | 202 | 154 | 273 |
| Villa 2 TEST, Oct–Feb | 152 | 525 | 175 | 175 | 175 |

About 3.7 (villa 1) and 3.2 (villa 2) spikes per day. Neutral low-sun events: 1 and 13.
The cause split moves a lot with the limits on `f_G` (villa 1, all days: wind-lull 750 at
0.25/0.75, 1,012 at 1/3–2/3, 1,296 at 0.40/0.60). Wind during the "wind-lull" class: the
assumed wind fell in 47 % (villa 1) and 54 % (villa 2) of them, against 31–35 % for
irradiance spikes. "Non-irradiance" is the accurate name; "wind-lull" is not shown by this
data. Figure 1 is the largest such event: a 14 °C morning ramp with the wind channel at zero.

Sandia at 5 min (**run after the primary result**, §8): 47,804 usable 5-min rows in 2020;
fit days 2020-02-01…06-12 (133 days, 462 spikes: 75 wind-lull / 252 irradiance / 135 mixed),
validation days 06-13…07-16 (34 days, 104 spikes: 22 / 59 / 23), TEST 07-17…12-31 (168 days,
352 spikes: 42 / 198 / 112). About 2.1 spikes per day on TEST against 3.0–3.7 on the Jeddah TEST year, and
far fewer of the wind-lull class (12 % against 35–36 %).

## 3. Design matrix (wind-lull recall at the VAL-chosen ≤ 0.20 FA/day point, 95 % CI)

| Train ↓ / Test → | Jeddah TEST (villa 1 + villa 2) | Sandia TEST |
|---|---|---|
| A. Sandia only (zero-shot) | *after primary:* NASIM 42.3 % (39.2–45.3) at 0.000 FA/day vs CUSUM 54.5 % | *after primary:* NASIM 92.9 % (85.7–100) at 0.000 FA/day vs CUSUM 83.3 % (71.4–94.1) at 0.552 |
| **B. Jeddah TRAIN only** | **PRIMARY: NASIM 92.0 % (90.2–93.8) at 0.012 FA/day vs CUSUM 54.5 % (51.2–57.8) at 0.133** | *after primary:* NASIM 92.9 % (85.7–100) at 0.378 FA/day (over the budget) vs CUSUM 83.3 % at 0.552 |
| C. Sandia + Jeddah TRAIN | *after primary:* NASIM 91.8 % (90.0–93.6) at 0.014 FA/day vs CUSUM 54.5 % | *after primary:* NASIM 92.9 % (85.7–100) at 0.024 FA/day vs CUSUM 83.3 % at 0.552 |

Only the cell in bold is the pre-registered primary result. Every cell marked *after primary*
was run after H1 was known (details and limits in §8). Sandia TEST has only 42 wind-lull events,
so its intervals are wide. Figure `fig2b_matrix_after_primary.png` shows all six cells.

**Row B on Jeddah TEST.** Frozen settings: NASIM `p ≥ 0.87` (Faiman `U = 44.5 W m⁻² K⁻¹`
from TRAIN); CUSUM `κ = 0.8 °C / 5 min`, `h = 2.2 °C`. FA/day = false alarms per 12 usable
daytime hours.

| Set (events / wind-lull) | Detector | Wind-lull recall | Recall, all | FA/day | Precision | F1 | Alarm→peak, median |
|---|---|---|---|---|---|---|---|
| Villa 1 + 2 (2,467 / 880) | NASIM-GBT | 92.0 % (90.2–93.8) | 93.3 % (92.3–94.2) | 0.012 (0.004–0.025) | 99.6 % | 0.963 | 20 min |
| | CUSUM | 54.5 % (51.2–57.8) | 63.8 % (61.2–66.3) | 0.133 (0.106–0.162) | 94.3 % | 0.761 | 15 min |
| | Threshold = label | 91.8 % (90.0–93.6) | 93.3 % (92.4–94.2) | 0.000 | 100 % | 0.965 | 20 min |
| Villa 1 (1,347 / 472) | NASIM-GBT | 92.6 % (90.3–94.7) | 93.2 % (91.9–94.4) | 0.006 (0.000–0.014) | 99.8 % | 0.964 | 20 min |
| | CUSUM | 56.1 % (51.8–60.4) | 64.7 % (61.8–67.5) | 0.109 (0.078–0.142) | 95.7 % | 0.772 | 15 min |
| Villa 2 (1,120 / 408) | NASIM-GBT | 91.4 % (88.7–93.9) | 93.4 % (92.0–94.7) | 0.019 (0.006–0.036) | 99.3 % | 0.963 | 20 min |
| | CUSUM | 52.7 % (47.6–57.5) | 62.7 % (59.4–66.0) | 0.157 (0.119–0.199) | 92.5 % | 0.747 | 15 min |
| Oct–Feb, villa 1 + 2 (1,154 / 377) | NASIM-GBT | 91.8 % (89.0–94.5) | 93.6 % (92.2–94.9) | 0.017 (0.003–0.035) | 99.5 % | 0.965 | 20 min |
| | CUSUM | 55.7 % (50.4–61.0) | 68.0 % (64.4–71.4) | 0.180 (0.132–0.232) | 93.8 % | 0.789 | 15 min |
| Oct–Feb, villa 1 (629 / 202) | NASIM-GBT | 92.1 % (88.5–95.4) | 93.2 % (91.4–94.9) | 0.007 (0.000–0.021) | 99.8 % | 0.964 | 20 min |
| | CUSUM | 55.4 % (48.6–62.4) | 69.2 % (65.1–73.0) | 0.119 (0.070–0.174) | 96.2 % | 0.805 | 15 min |
| Oct–Feb, villa 2 (525 / 175) | NASIM-GBT | 91.4 % (87.6–95.2) | 94.1 % (92.1–95.9) | 0.027 (0.007–0.055) | 99.2 % | 0.966 | 20 min |
| | CUSUM | 56.0 % (48.3–63.4) | 66.7 % (62.0–71.2) | 0.240 (0.164–0.315) | 90.9 % | 0.769 | 15 min |

Recall by cause, villa 1 + 2: NASIM irradiance 94.9 %, mixed 93.3 %; CUSUM irradiance
77.5 %, mixed 63.2 %. Alarms after the peak: NASIM 0.0 %, CUSUM 1.2 %.
CUSUM on villa 2 in Oct–Feb is above the 0.20 budget on TEST (0.240); its setting came from
villa 1 VAL, as planned.

**Paired difference NASIM − CUSUM, same resampled days (2,000 day blocks, seed 0):**

| Set | Wind-lull recall | Recall, all | FA/day |
|---|---|---|---|
| Villa 1 + 2 | **+37.5 pp (+34.0 to +41.0)** | +29.5 pp (+27.0 to +32.0) | −0.121 (−0.148 to −0.095) |
| Villa 1 | +36.5 pp (+32.0 to +41.2) | +28.4 pp (+25.5 to +31.4) | −0.103 (−0.134 to −0.073) |
| Villa 2 | +38.7 pp (+33.7 to +43.9) | +30.7 pp (+27.3 to +34.0) | −0.138 (−0.176 to −0.102) |
| Oct–Feb, villa 1 + 2 | +36.1 pp (+30.7 to +41.9) | +25.6 pp (+22.3 to +29.2) | −0.163 (−0.213 to −0.118) |
| Oct–Feb, villa 1 | +36.6 pp (+29.1 to +44.2) | +24.1 pp (+20.2 to +28.2) | −0.112 (−0.162 to −0.063) |
| Oct–Feb, villa 2 | +35.5 pp (+28.2 to +43.5) | +27.4 pp (+22.9 to +32.3) | −0.213 (−0.287 to −0.143) |

## 4. Learning curve on Jeddah (full retrain, scored on Jeddah TEST, villa 1 + 2)

Each size: 5 random day-subsets of villa 1 TRAIN (seeds 100–104), own Faiman fit, threshold
chosen on VAL. All 20 subsets were trainable and met the VAL budget. Median (min–max).

| Training days | Wind-lull recall | Recall, all | FA/day on TEST |
|---:|---|---|---|
| 14 | 91.8 % (91.0–92.2) | 93.3 % (92.9–93.4) | 0.143 (0.089–0.147) |
| 30 | 91.9 % (91.8–92.2) | 93.3 % (93.1–93.4) | 0.123 (0.032–0.139) |
| 60 | 91.9 % (91.9–92.0) | 93.1 % (93.1–93.2) | 0.080 (0.069–0.137) |
| 90 | 92.2 % (91.8–92.2) | 93.2 % (93.1–93.2) | 0.082 (0.047–0.147) |
| 271 (all TRAIN) | 92.0 % | 93.3 % | 0.012 |
| CUSUM (VAL-tuned, no training) | 54.5 % | 63.8 % | 0.133 |
| GRU, all TRAIN (mean of 3 seeds) | 14.6 % | 37.4 % | 0.184 |

Recall is flat from 14 days on, for the reason in §1.1 (the model only has to find the
10-min-rise input). More days lower the false alarms, from about 0.14 to 0.01 per day.
Threshold recalibration of the row A model on 14 Jeddah days (**run after the primary
result**; same five 14-day subsets, only the alarm threshold re-chosen): wind-lull recall
43.0 % (42.3–45.5), recall on all events 53.4 % (49.5–56.0), 0.168 (0.000–0.222) FA/day on
TEST. Moving the threshold does not repair the Sandia-trained model on Jeddah; 14 days of full
retraining (table above) do.

## 5. Hypotheses

- **H1 (primary) — PASS.** Row B NASIM-GBT vs CUSUM, Jeddah TEST (villa 1 + villa 2),
  wind-lull recall at the VAL-chosen ≤ 0.20 FA/day points: **92.0 % vs 54.5 %, paired
  difference +37.5 pp, 95 % CI +34.0 to +41.0 pp** (above 0). NASIM also gave fewer false
  alarms (0.012 vs 0.133 per day). Read with §1: the same recall is reached by the
  3 °C / 10 min rule alone.
- **H2 (row A zero-shot on Jeddah, descriptive; run after the primary result).** The model
  trained only on Sandia, with its threshold from Sandia validation days, finds **42.3 %
  (39.2–45.3)** of the Jeddah wind-lull spikes and 49.5 % of all spikes, with no false alarm.
  That is **12.2 pp below CUSUM** (paired −12.2 pp, −14.1 to −10.2). With the threshold chosen
  on Jeddah VAL instead (extra, labelled): 42.6 % at 0.147 FA/day. Zero-shot transfer from
  Sandia to Jeddah does not work at 5 min; local training data are needed.
- **H3 (row B on Sandia TEST, descriptive; run after the primary result).** The Jeddah-trained
  model finds **92.9 % (85.7–100)** of the 42 Sandia wind-lull spikes and 96.6 % of all 352
  spikes, but gives **0.378 (0.276–0.486) false alarms per day**, above the 0.20 budget that
  its Jeddah-VAL threshold was meant to keep. CUSUM tuned on the 34 Sandia validation days:
  83.3 % at 0.552 FA/day, also above the budget. Paired difference in wind-lull recall
  +9.6 pp (+2.0 to +19.2). The recall carries over; the false-alarm rate does not.
- **H4 (GRU vs NASIM-GBT, descriptive).** The GRU (5,665 parameters, raw 30-min windows of
  Tm, Ta, G, wind) is far below NASIM-GBT on Jeddah TEST, villa 1 + 2: wind-lull recall
  12.4 %, 20.2 %, 11.1 % (seeds 0, 1, 2; mean 14.6 %), all-event recall 34.6–40.4 %, FA/day
  0.140–0.212. Seed 0 minus NASIM: −79.6 pp (−82.4 to −76.8). It finds irradiance spikes
  (74.5–78.8 %) and misses the others. It was trained as pre-registered (≤ 25 epochs, no
  tuning); this is not evidence that a tuned sequence model could not do better.

## 6. Limits

- **5-min data.** A 3 °C / 10 min rise is seen with only three samples; nothing shorter than
  5 min can be detected or timed. Two of the ten features collapse to the same column.
  Results do not carry over to the 1-min `nasim-v1.0` or to 10-s logging.
- **Integer sensors.** 86 % of module temperatures are whole degrees; a "3.0 °C" rise is three
  counts. Flat-line cleaning removed 1,918–2,718 daytime rows that may partly be real.
- **Label equals an input** (§1.1) and **scoring deviation** (§1.2).
- **No minor-rise class.** A CUSUM alarm on a 2.9 °C rise is a false alarm here (it was neutral
  in the Sandia work). This makes the 0.20 FA/day budget harder for CUSUM than before.
- **Wind assumption.** "Digital 2" is assumed to be wind speed; only a weak negative
  correlation supports it. Wind is not an input of NASIM, CUSUM or the labels; it is an
  input of the GRU.
- **Site geometry assumed** (coordinates fallback, tilt 20° south). It enters `kc` and the
  low-sun filter only.
- **Rooftop mount on houses**, unknown module type and mounting gap; 5-min values may be
  averages or samples (not known).
- **Jeddah ≠ Makkah.** Coastal and humid against inland and dry; other module, other mount.
  No claim about our rig follows.
- Villa 2 used the villa 1 CUSUM setting and the villa 1 model (never tuned on villa 2).
- One model seed for NASIM-GBT (deterministic, seed 0).

## 7. Files

- Code: `analysis/jeddah_ingest.py`, `analysis/jeddah_transfer.py` (`checks`, `fit`, `test`),
  `analysis/jeddah_figures.py`; `analysis/dl_models.py` unchanged from branch `dl-benchmark`.
  Tests: `tests/test_jeddah_transfer.py`.
- Frozen before TEST: `docs/jeddah_transfer/frozen_val_selections.json` (settings, seeds,
  SHA-256 of every model file). Results: `docs/jeddah_transfer/results.json`,
  `data_checks.json`, `spikes_per_month.csv`.
- Figures (`docs/figures/jeddah/`): `fig1_jeddah_spike.png`, `fig2_matrix_wind_lull_recall.png`,
  `fig3_learning_curve.png`, `fig4_spikes_per_month.png`.
- Run after the primary result: `analysis/jeddah_after.py` (5-min Sandia resampling, rows A
  and C, second look), results in `docs/jeddah_transfer/after_primary.json` and
  `sandia_spikes_per_month.csv`, figure `fig2b_matrix_after_primary.png`, Sandia panel of
  figure 4. `analysis/resample_5min.py` was not written as a separate file; the function is
  `jeddah_after.resample_5min`.
- Data: Alghamdi, Blunden, Alam, Bahaj & James, *Energies* 2025, 18(11), 2733; dataset DOI
  10.5258/SOTON/D3503, CC-BY 4.0. Raw files stay in `data/external/` (git-ignored).

## 8. Run after the primary result (not pre-registered blind results)

Everything in this section was computed on 2026-12-03 after H1 had been scored and read.
Command: `python -m analysis.jeddah_after`. It reproduces the primary numbers exactly before
writing anything (checked in the code) and does not touch `results.json`.

### 8.1 Choices made after the primary result

§13 left these open. They were fixed before the Sandia rows were scored, but after H1 was known.

1. Sandia has no separate validation split. The first 80 % of the days of its train-and-tune
   half (2020-02-01…06-12) fit the model and the Faiman U; the last 20 % (06-13…07-16, 34 days)
   choose the alarm thresholds and the Sandia CUSUM setting. TEST = 2020-07-17…12-31.
2. Sandia 5-min rows are means of the usable daytime 1-min rows of `analysis/sandia_ingest.py`
   (its own range limits, January excluded). The Jeddah cleaning limits (Ta 0…55 °C, flat Tm)
   are not applied to Sandia, because Ta below 0 °C is normal there.
3. Faiman U follows the training site: row A uses the Sandia value (36.7 W m⁻² K⁻¹) on Jeddah,
   row B the Jeddah value (44.5) on Sandia, row C each site's own value for that site's rows.
4. Row C threshold: chosen on Jeddah VAL for the Jeddah column (p ≥ 0.85) and on the Sandia
   validation days for the Sandia column (p ≥ 0.96). Row A: p ≥ 0.96 from Sandia validation.
5. Sandia CUSUM: κ = 1.0 °C / 5 min, h = 1.25 °C (0.180 FA/day on the 34 validation days).
6. All thresholds are chosen with the scorer of the primary result. The second look re-scores
   the same alarms; no setting was re-tuned for it.

### 8.2 Second look: Jeddah TEST with the §13.6 per-event rule

Same frozen models, thresholds and alarms as the primary result. Only the matching changes:
an alarm now detects every event whose window contains it. False alarms per day are unchanged
by construction. The original numbers remain the primary result.

| Set | Detector | Wind-lull recall, original scorer | Wind-lull recall, second look | Recall all, original | Recall all, second look | FA/day |
|---|---|---|---|---|---|---|
| Villa 1 + 2 | NASIM-GBT (row B) | 92.0 % (90.2–93.8) | 100 % | 93.3 % | 100 % | 0.012 |
| | CUSUM | 54.5 % (51.2–57.8) | 60.0 % (56.3–63.6) | 63.8 % | 68.5 % (65.7–71.1) | 0.133 |
| | Threshold = label | 91.8 % | 100 % | 93.3 % | 100 % | 0.000 |
| | GRU seeds 0 / 1 / 2 | 12.4 / 20.2 / 11.1 % | 13.8 / 22.2 / 12.0 % | 37.2 / 40.4 / 34.6 % | 39.5 / 42.9 / 36.5 % | 0.198 / 0.212 / 0.140 |
| Villa 1 | NASIM-GBT (row B) | 92.6 % | 100 % | 93.2 % | 100 % | 0.006 |
| | CUSUM | 56.1 % | 60.8 % (56.1–65.4) | 64.7 % | 69.3 % (66.2–72.2) | 0.109 |
| Villa 2 | NASIM-GBT (row B) | 91.4 % | 100 % | 93.4 % | 100 % | 0.019 |
| | CUSUM | 52.7 % | 59.1 % (53.8–64.0) | 62.7 % | 67.6 % (64.2–71.0) | 0.157 |
| Oct–Feb, villa 1 + 2 | NASIM-GBT (row B) | 91.8 % | 100 % | 93.6 % | 100 % | 0.017 |
| | CUSUM | 55.7 % | 62.1 % (56.2–67.8) | 68.0 % | 72.5 % (68.7–76.0) | 0.180 |
| Oct–Feb, villa 1 | NASIM-GBT (row B) / CUSUM | 92.1 % / 55.4 % | 100 % / 60.4 % (53.1–67.7) | 93.2 % / 69.2 % | 100 % / 73.4 % | 0.007 / 0.119 |
| Oct–Feb, villa 2 | NASIM-GBT (row B) / CUSUM | 91.4 % / 56.0 % | 100 % / 64.0 % (55.9–71.8) | 94.1 % / 66.7 % | 100 % / 71.4 % | 0.027 / 0.240 |

Paired difference NASIM − CUSUM in wind-lull recall:

| Set | Original scorer (primary) | Second look |
|---|---|---|
| Villa 1 + 2 (H1 cell) | +37.5 pp (+34.0 to +41.0) | +40.0 pp (+36.4 to +43.7) |
| Villa 1 | +36.5 pp (+32.0 to +41.2) | +39.2 pp (+34.6 to +43.9) |
| Villa 2 | +38.7 pp (+33.7 to +43.9) | +41.0 pp (+36.0 to +46.2) |
| Oct–Feb, villa 1 + 2 | +36.1 pp (+30.7 to +41.9) | +38.0 pp (+32.2 to +43.8) |
| Oct–Feb, villa 1 | +36.6 pp (+29.1 to +44.2) | +39.6 pp (+32.3 to +46.9) |
| Oct–Feb, villa 2 | +35.5 pp (+28.2 to +43.5) | +36.1 pp (+28.2 to +44.1) |

Reading: the H1 verdict does not depend on the scoring deviation. The second look also makes
§1.1 plain: with the rule as written, NASIM-GBT and the 3 °C / 10 min rule both reach 100 %
on every subset, because the label is the rule and the rule is one of the model's inputs. A
100 % recall here is a property of the test design at 5 min, not a performance claim.

### 8.3 Rows A and C and the Sandia column (scorer of the primary result)

Wind-lull recall and recall on all events with 95 % CI; "− CUSUM" is the paired difference in
wind-lull recall on the same resampled days.

**Jeddah TEST, villa 1 + villa 2 (2,467 events, 880 wind-lull):**

| Model | Wind-lull recall | Recall, all | FA/day | Alarm→peak | − CUSUM |
|---|---|---|---|---|---|
| A. Sandia only, threshold from Sandia validation | 42.3 % (39.2–45.3) | 49.5 % (46.5–52.3) | 0.000 | 10 min | −12.2 pp (−14.1 to −10.2) |
| A. Sandia only, threshold from Jeddah VAL (extra) | 42.6 % (39.6–45.6) | 53.0 % (49.8–56.1) | 0.147 (0.108–0.192) | 15 min | −11.9 pp (−13.9 to −9.8) |
| A. recalibrated on 14 Jeddah days (median of 5) | 43.0 % (42.3–45.5) | 53.4 % (49.5–56.0) | 0.168 (0.000–0.222) | 15 min | — |
| **B. Jeddah TRAIN only (primary)** | 92.0 % (90.2–93.8) | 93.3 % (92.3–94.2) | 0.012 (0.004–0.025) | 20 min | +37.5 pp (+34.0 to +41.0) |
| C. Sandia + Jeddah TRAIN | 91.8 % (90.0–93.6) | 93.4 % (92.4–94.3) | 0.014 (0.004–0.028) | 20 min | +37.3 pp (+33.7 to +40.8) |
| CUSUM (Jeddah VAL) | 54.5 % (51.2–57.8) | 63.8 % (61.2–66.3) | 0.133 (0.106–0.162) | 15 min | |

Row A by roof and season (wind-lull recall): villa 1 43.0 % (38.8–47.4), villa 2 41.4 %
(36.8–45.9), Oct–Feb villa 1 + 2 45.9 % (41.0–50.7); always 0.000 FA/day and always below
CUSUM. Row C equals row B within 0.5 pp on every subset (villa 1 92.6 %, villa 2 90.9 %,
Oct–Feb 91.8 %). With the per-event second look row A is 47.3 % (43.9–50.7) against CUSUM
60.0 %, row C 100 %.

**Sandia TEST (2020-07-17…12-31, 352 events, 42 wind-lull):**

| Model | Wind-lull recall | Recall, all | FA/day | Precision | − CUSUM |
|---|---|---|---|---|---|
| A. Sandia only | 92.9 % (85.7–100) | 95.5 % (93.3–97.4) | 0.000 | 100 % | +9.6 pp (+2.0 to +19.2) |
| B. Jeddah TRAIN only (H3) | 92.9 % (85.7–100) | 96.6 % (94.6–98.4) | 0.378 (0.276–0.486) | 84.4 % | +9.6 pp (+2.0 to +19.2) |
| C. Sandia + Jeddah TRAIN | 92.9 % (85.7–100) | 96.3 % (94.3–98.1) | 0.024 (0.006–0.048) | 98.8 % | +9.6 pp (+2.0 to +19.2) |
| Threshold = label | 92.9 % (85.7–100) | 96.3 % (94.3–98.1) | 0.000 | 100 % | +9.6 pp (+2.0 to +19.2) |
| CUSUM (Sandia validation days) | 83.3 % (71.4–94.1) | 91.5 % (88.1–94.5) | 0.552 (0.432–0.677) | 77.8 % | |

All four non-CUSUM rows detect the same 39 of 42 wind-lull events (the other 3 are the
overlapping-window cases of §1.2; the second look gives 100 % for all four and 90.5 % for
CUSUM). They differ only in false alarms.

### 8.4 What these added results say, and what they do not

- A model trained on Jeddah works on Jeddah, and a model trained on Sandia works on Sandia.
  Across sites the direction matters: Sandia → Jeddah loses more than half of the spikes
  (42 % wind-lull recall, below CUSUM); Jeddah → Sandia keeps the recall but gives about twice
  the allowed false alarms. Adding Sandia days to the Jeddah training set (row C) neither
  helps nor hurts on Jeddah, and removes the false alarms on Sandia.
- Recalibrating only the threshold of the Sandia model on 14 Jeddah days does not help;
  retraining on 14 Jeddah days does (§4).
- Limits specific to this section: results seen after H1; Sandia TEST reused from earlier
  studies; Sandia validation is only 34 summer days, and both the CUSUM setting and row B's
  threshold miss the 0.20 budget on Sandia TEST; 42 wind-lull events on Sandia TEST; the
  choices of §8.1 were not pre-registered; the label still equals a model input (§1.1), so the
  high recalls of rows A, B and C on their own site repeat the 3 °C / 10 min rule.

