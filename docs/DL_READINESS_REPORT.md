# Deep learning vs NASIM for PV thermal-spike detection — readiness report

Date: 2026-12-05. Branch `dl-readiness`. For the supervisor and the paper.
Every number below is copied from a committed results file named next to it; the only new
numbers are the observed Step 2 differences of deviation D4 (`docs/dl_readiness/step2_D4/`),
shown next to the pre-registered ones. Revised 2026-12-05 after the independent audit
(`handover/06-neon-fixes.md`). **All numbers are validation-only** (no locked TEST day of Sandia or Jeddah was used).

## 1. Question and the rules we fixed in advance

Can a deep-learning detector (a GRU or a 1D-CNN) find module-temperature spikes better than
NASIM-GBT, our small tree model for the ESP32? To stop anyone from saying deep learning was set
up to lose, the test was pre-registered before any number existed
(`docs/DL_READINESS_PREREG.md`, commit `466a18f`, with deviations D1–D3 each committed before
its run): every model sees the same inputs (no wind), the same whole-day chronological splits,
the same budget of 8 tuning trials, class weighting, early stopping on tuning days only, 3 seeds
for each DL model, and the same operating point (highest recall with ≤ 0.20 false alarms per
day on tuning days).

**The verdict rule is asymmetric, as pre-registered** (`docs/DL_READINESS_PREREG.md` §6
Step 4 and D3 §3; code `dl/score_all.py:190-199`). "DL beats NASIM" needs the lower 95 % bound
of the recall difference > 0 **and** DL's FA/day ≤ 0.20. "NASIM beats DL" needs only the upper
bound < 0, and "rule beats NASIM" likewise has **no false-alarm condition**. So a detector over
the 0.20 budget can still "beat" another: on Sandia 1 min (validation days) NASIM "beats" the
GRU with NASIM at 0.357 FA/day and the GRU at 0.050
(`docs/dl_readiness/step4/repro_sandia/results.md`), and the rule "beats" NASIM with the rule at
0.208 FA/day (same file; NASIM 0.357) or 0.280
(`docs/dl_readiness/step4/d3_dryrun_sandia_preTEST/results.md`, NASIM 0.080). The
rule is not changed; every comparison below therefore shows **both sides' FA/day**.

Differences are given as "observed X pp (bootstrap mean Y pp, 95 % CI a to b)" (deviation D4):
the observed value is the difference on the scored days themselves; Step 2's pre-registered
output was the bootstrap mean, kept next to it. Steps 3–4 (D1, D2, Step 4) stored the observed
value only, so only it is shown there. The `TEST_EVALUATED.json` in `docs/jeddah_transfer/`
comes from the earlier `jeddah-transfer` study (commit `1e69def`), not from this one; no
dl_readiness TEST marker exists.

## 2. Answer 1 — Does deep learning beat NASIM? No, on both sites (FA/day NASIM / better DL: Jeddah 0.000 / 0.435, Sandia 0.150 / 0.170).

`docs/dl_readiness/step2/results.md` (5-min data, validation days):

| Detector (recall at FA/day) | Jeddah (92 days) | Sandia (34 days) |
|---|---|---|
| Threshold rule (3 °C / 10 min, no training) | 94.8 % at 0.000 | 97.1 % at 0.000 |
| NASIM-GBT | 94.8 % at 0.000 | 96.2 % at 0.150 |
| GRU (mean of 3 seeds) | 67.7 % at 0.435 | 80.8 % at 0.220 |
| 1D-CNN (mean of 3 seeds) | 64.1 % at 0.341 | 68.9 % at 0.170 |

Differences: observed (D4, `docs/dl_readiness/step2_D4/`; the bootstrap means and intervals
there are identical to the committed Step 2 files), bootstrap mean (pre-registered), 95 % CI,
and FA/day of A / B:

| A − B | Jeddah | Sandia |
|---|---|---|
| Better DL − NASIM (H2.1) | GRU: observed −27.1 pp (bootstrap mean −27.1 pp, 95 % CI −32.7 to −21.9); FA/day 0.435 / 0.000 | 1D-CNN: observed −27.2 pp (bootstrap mean −27.4 pp, 95 % CI −34.3 to −21.3); FA/day 0.170 / 0.150 |
| GRU+wind − GRU (exploratory) | observed −4.9 pp (bootstrap mean −4.9 pp, −7.5 to −2.4); FA/day 0.344 / 0.435 | observed −9.9 pp (bootstrap mean −10.1 pp, −16.9 to −4.9); FA/day 0.100 / 0.220 |

So NASIM beats the better DL model on both sites (upper bound < 0); on Sandia both are within
the 0.20 budget (NASIM 0.150, 1D-CNN 0.170 FA/day), on Jeddah only NASIM is (0.000 vs GRU 0.435). Giving the GRU wind did not help (exploratory).
The fair protocol roughly doubled the old GRU on the same Jeddah days (33–37 %, seeds 32.6 /
37.2 / 34.1 %, `docs/jeddah_transfer/frozen_val_selections.json` → 67–70 %, seeds 66.7 / 69.5 /
66.9 %, `docs/dl_readiness/step2/results.md`), but it is still about 27 pp below NASIM.

**Read with care — the label is inside the inputs.** At 5 min the threshold rule *is* the label
("rise ≥ 3 °C in 10 min", `analysis/jeddah_transfer.py:70`), and the same quantity, `rise_10m`,
is one of NASIM-GBT's 10 input features (list `detect/features.py:23-27`, `rise_10m` at line 24;
order `analysis/sandia_transfer.py:44`; computed at `analysis/jeddah_transfer.py:159` at 5 min and
`analysis/sandia_transfer.py:313` at 1 min). The DL models get it too, as 1 of 13 channels. So the
untrained rule ties NASIM at 5 min partly by construction (Jeddah 94.8 % vs 94.8 %, both at
0.000 FA/day; Sandia 97.1 % at 0.000 vs 96.2 % at 0.150), and NASIM itself partly learns the
label rule from that one feature. What this table shows is that a tree model isolates one crisp
feature far better than the DL models on these data (NASIM 94.8–96.2 % at 0.000–0.150 FA/day,
DL 64.1–80.8 % at 0.170–0.435), not that NASIM has learned more physics.

## 3. Answer 2 — Is it the amount of data or the resolution? Mainly the amount of data.

`docs/dl_readiness/step3/results.md`, section 3a (Sandia, D1 run): going from 5-min to 1-min
data costs the GRU 30.5 pp (observed −30.5, −42.5 to −20.8) and NASIM 34.6 pp (observed −34.6,
−43.0 to −28.0) — the 1-min task is harder for both, so resolution is not what separates them.
Cutting training from 106 to 14 days costs the GRU 26.9 pp (observed +26.9, +20.4 to +34.9) but
NASIM only 4.5 pp (observed +4.5, +2.7 to +6.6). (The
pre-registered reading rule calls the two GRU effects "not separable", because their intervals
overlap; the comparison with NASIM is what separates them.)

Learning curve (same file, section 3b, Jeddah, 5 min): NASIM reaches 94.5 % with 14 training
days and 0 false alarms per day from 60 days; the GRU climbs from 37.0 % (7 days) to 72.4 %
(90 days) and stays at 66–67 % at 180–216 days, always above the false-alarm budget (the three
7-day GRU runs stopped at the 60-epoch cap, `docs/dl_readiness/step3/learning_curve_runs.csv`;
from 14 days on they stopped early, best epoch 7–30). **The GRU
never comes within 5 pp of NASIM, up to 216 training days** (figure
`docs/dl_readiness/step3/fig_learning_curve.png`).

## 4. Answer 3 — NASIM vs the simple threshold rule at 1 min

`docs/dl_readiness/step3/results.md`, sections 3a and "D2: 1-min re-tune" (Sandia, 1 min):

- **Primary result (D1-corrected, 5-min settings; named primary in prereg D2 item 6):** the
  literal pre-registered run is invalid (NASIM 0.0 %, training/scoring mismatch, deviation D1;
  kept in the same file). In the D1 run, with its 5-min settings, NASIM finds 27.7 pp fewer spikes
  than the rule "temperature rose ≥ 3.0 °C in 10 min" (observed −27.7 pp, −38.1 to −18.9),
  NASIM at 0.178 FA/day, the rule at 0.208 (over the budget; the "rule beats NASIM" verdict has
  no FA condition, §1).
- **After equal re-tuning of both (D2):** NASIM − re-tuned rule = **observed +6.7 pp (−1.4 to
  +15.0): no detectable difference**, but NASIM gets there with 0.357 false alarms per day (over
  the 0.20 budget) against the rule's 0.119. The untuned rule (89.2 % at 0.208 FA/day) still
  finds 17.9 pp more than re-tuned NASIM (71.3 % at 0.357): observed −17.9 pp (−25.5 to −11.1).
- **Why the rule looks so good:** the spike label is "the temperature is ≥ 3.0 °C above its
  10-min minimum". The rule is "the temperature is ≥ 3.0 °C (re-tuned: 3.5 °C) above its value
  10 min ago" on the same signal, so it is a slightly stricter copy of the label. Its recall is
  partly by construction, as at 5 min, where the rule *is* the label. NASIM is not free of this
  either: the rule's quantity, `rise_10m`, is one of its 10 input features at both resolutions
  (§2), so NASIM partly learns the label rule. The learned models alarm 3.7–4.7 min earlier
  (median delay from the rise start, detected spikes only, D2 table: NASIM 5.0 min, GRU 4.3 min
  with 5-min settings and 5.3 min re-tuned, rule 9.0 min), but find fewer spikes.

## 5. Threshold drift across seasons

The alarm threshold is chosen on the tuning days; on the later days the false alarms change.
From `docs/dl_readiness/step4/repro_jeddah_v1/results.md` and
`docs/dl_readiness/step4/repro_sandia/results.md`, false alarms per day, tuning days →
validation days. The Jeddah rows reproduce Step 2 exactly, and the Sandia NASIM-GBT and GRU rows
reproduce D2 exactly; the Sandia 1-min 1D-CNN and CUSUM rows are new in Step 4 (no earlier
number; `handover/04-dl-score-all.md`):

| Model | Jeddah 5 min (Jan–Feb → Mar–May) | Sandia 1 min (May–Jun → Jun–Jul) |
|---|---|---|
| NASIM-GBT | 0.000 → 0.000 | 0.185 → 0.357 |
| GRU, seeds 0 / 1 / 2 | 0.182 / 0.164 / 0.109 → 0.435 / 0.467 / 0.402 | 0.111 / 0.148 / 0.111 → 0.030 / 0.089 / 0.030 |
| 1D-CNN, seeds 0 / 1 / 2 | 0.164 / 0.182 / 0.182 → 0.315 / 0.370 / 0.337 | 0.111 / 0.111 / 0.185 → 0.327 / 0.059 / 0.208 |
| CUSUM | 0.182 → 0.413 | 0.185 → 0.178 |

CUSUM here is the increment CUSUM on the module temperature, S = max(0, S + ΔTm − κ)
(`analysis/jeddah_transfer.py:184-185` → `analysis/sandia_transfer.py:346-366`); it does not use
the Faiman thermal model, although prereg §3 describes it so (erratum E1 in the prereg). The
Faiman residual enters NASIM-GBT and the DL models only through the features `cusum_d` and
`cusum_S`.

The drift goes both ways, and it is large: a model that meets the budget on its tuning days can
double its false alarms a few weeks later. This is why D3 adds a validation fold for new data:
the report shows days the threshold was not chosen on.

## 6. What would change the conclusion

1. **At least one year of 1-min data from our own module in Makkah.** All numbers here are from
   two other sites (Jeddah houses, Sandia), mostly at 5 min; one year covers every season's
   threshold drift.
2. **Labels that do not come from the temperature rule.** As long as the label is the 3 °C /
   10 min rise, the rule wins partly by construction (Sandia 1 min, D1: rule 89.2 % at 0.208 FA/day,
   NASIM 61.5 % at 0.178, `docs/dl_readiness/step3/results.md`). Bench marker-button presses or the start
   times of controlled spikes (shade mesh, windbreak) can be passed with `--labels`; only then
   does "AI beats a rule" become a fair question. It is needed for NASIM too: the label quantity
   `rise_10m` is one of NASIM's inputs, so with temperature-rule labels NASIM partly learns the
   label rule (§2).

## 7. How to run it on the supervisor's data

```
python -m dl.ingest --src <folder with the files> --out out/dl_readiness/<name>.parquet --tz Asia/Riyadh --lat <deg> --lon <deg>
python -m dl.score_all --data out/dl_readiness/<name>.parquet            # TEST locked: reports the validation days
python -m dl.score_all --data out/dl_readiness/<name>.parquet --unlock-test   # once, on a clean commit: the H4 verdict
```

Add `--labels <csv with start[,end]>` to both `dl.score_all` runs if independent spike labels
exist. The data contract (columns, 1-min preferred / 5-min accepted, time zone, gaps) is in
`docs/DL_DATA_CONTRACT.md`. The split is 50 % fit / 15 % tune / 15 % validation / 20 % TEST of
complete days (D3, `docs/DL_READINESS_PREREG.md` §6b). The unlock is recorded in `out/dl_readiness/<name>/TEST_EVALUATED.json`; a
second unlock needs `--force` and is reported as a deviation.

## 8. Limitations

- Validation folds are small (Sandia 34 days, Jeddah 92 days, `docs/dl_readiness/step2/results.md`),
  so the intervals are wide.
- The 95 % intervals resample whole days (day-block bootstrap, 2,000 draws, seed 0; prereg §3) with the 3 trained
  DL seeds held fixed. They do **not** include seed-to-seed variance (up to 22.1 pp: Sandia
  Step 2 1D-CNN seeds 79.8 / 57.7 / 69.2 %, `docs/dl_readiness/step2/results.md`), threshold-
  tuning variance, or autocorrelation across several days (weather spells), so they are likely
  too narrow, especially for the DL models.
- The pre-registered 1-min run had a training/scoring mismatch (D1); the D1 and D2 numbers are
  labelled deviations, and the pre-registered numbers are kept next to them.
- NASIM's size is a node-count proxy (float32 bytes of thresholds, feature and child indices
  and leaf values), not C code size or RAM. It counts only the trees kept after early stopping:
  LightGBM 4.7.0 rolls the booster back to its best iteration, so the 20 rounds trained after it
  are **not** included (`trees == best_iteration` in every trial of
  `docs/dl_readiness/step2/*.json`). Example: 0.8 KB for the re-tuned 1-min model
  (`docs/dl_readiness/step4/repro_sandia/results.md`). The 64 KB ESP32 budget (prereg §5.6) is an
  estimate, not measured on the board.
- `--labels` is tested only by unit tests, not end to end on real labels; with start times only,
  each spike window is assumed to last 30 min (`dl/score_all.py:41`).
- Jeddah's "wind" is an assumed channel; it only enters the exploratory GRU-with-wind run.
