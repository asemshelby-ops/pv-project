# Deep learning vs NASIM for PV thermal-spike detection — readiness report

Date: 2026-12-05. Branch `dl-readiness`. For the supervisor and the paper.
Every number below is copied from a committed results file named next to it; nothing is new
here. **All numbers are validation-only** (no locked TEST day of Sandia or Jeddah was used).

## 1. Question and the rules we fixed in advance

Can a deep-learning detector (a GRU or a 1D-CNN) find module-temperature spikes better than
NASIM-GBT, our small tree model for the ESP32? To stop anyone from saying deep learning was set
up to lose, the test was pre-registered before any number existed
(`docs/DL_READINESS_PREREG.md`, commit `466a18f`, with deviations D1–D3 each committed before
its run): every model sees the same inputs (no wind), the same whole-day chronological splits,
the same budget of 8 tuning trials, class weighting, early stopping on tuning days only, 3 seeds
for each DL model, and the same operating point (highest recall with ≤ 0.20 false alarms per
day on tuning days). A model "beats" NASIM only if the 95 % interval of the recall difference
is above 0 **and** it stays within 0.20 false alarms per day; the false-alarm rates of both
sides are always shown next to the verdict.

## 2. Answer 1 — Does deep learning beat NASIM? No, on both sites.

`docs/dl_readiness/step2/results.md` (5-min data, validation days):

| Site | NASIM-GBT | GRU (3 seeds) | 1D-CNN (3 seeds) | Better DL − NASIM (95 % CI) |
|---|---|---|---|---|
| Jeddah (92 days) | 94.8 % at 0.000 FA/day | 67.7 % at 0.435 | 64.1 % at 0.341 | GRU −27.1 pp (−32.7 to −21.9) |
| Sandia (34 days) | 96.2 % at 0.150 | 80.8 % at 0.220 | 68.9 % at 0.170 | 1D-CNN −27.4 pp (−34.3 to −21.3) |

Giving the GRU wind did not help (exploratory): −4.9 pp on Jeddah, −10.1 pp on Sandia (same file).
The fair protocol roughly doubled the old GRU on the same Jeddah days (33–37 % → 67–70 %,
`handover/02-dl-fair-baselines.md`), but it is still about 27 pp below NASIM.

## 3. Answer 2 — Is it the amount of data or the resolution? Mainly the amount of data.

`docs/dl_readiness/step3/results.md`, section 3a (Sandia, D1 run): going from 5-min to 1-min
data costs the GRU 30.5 pp (−42.5 to −20.8) and NASIM 34.6 pp (−43.0 to −28.0) — the 1-min task
is harder for both, so resolution is not what separates them. Cutting training from 106 to 14
days costs the GRU 26.9 pp (+20.4 to +34.9) but NASIM only 4.5 pp (+2.7 to +6.6). (The
pre-registered reading rule calls the two GRU effects "not separable", because their intervals
overlap; the comparison with NASIM is what separates them.)

Learning curve (same file, section 3b, Jeddah, 5 min): NASIM reaches 94.5 % with 14 training
days and 0 false alarms per day from 60 days; the GRU climbs from 37.0 % (7 days) to 72.4 %
(90 days) and stays at 66–67 % at 180–216 days, always above the false-alarm budget. **The GRU
never comes within 5 pp of NASIM, up to 216 training days** (figure
`docs/dl_readiness/step3/fig_learning_curve.png`).

## 4. Answer 3 — NASIM vs the simple threshold rule at 1 min

`docs/dl_readiness/step3/results.md`, sections 3a and "D2: 1-min re-tune" (Sandia, 1 min):

- **Primary pre-registered result:** with its 5-min settings, NASIM finds 27.7 pp fewer spikes
  than the rule "temperature rose ≥ 3.0 °C in 10 min" (−38.1 to −18.9).
- **After equal re-tuning of both (D2):** NASIM − re-tuned rule = **+6.7 pp (−1.4 to +15.0): no
  detectable difference**, but NASIM gets there with 0.357 false alarms per day (over the 0.20
  budget) against the rule's 0.119. The untuned rule (89.2 %) still finds 17.9 pp more than
  re-tuned NASIM.
- **Why the rule looks so good:** the spike label is "the temperature is ≥ 3.0 °C above its
  10-min minimum". The rule is "the temperature is ≥ 3.0 °C (re-tuned: 3.5 °C) above its value
  10 min ago" on the same signal, so it is a slightly stricter copy of the label. Its recall is
  partly by construction, as at 5 min, where the rule *is* the label. The learned models alarm
  about 4 min earlier (delay 5.0 vs 9.0 min, detected spikes only), but find fewer spikes.

## 5. Threshold drift across seasons

The alarm threshold is chosen on the tuning days; on the later days the false alarms change.
From `docs/dl_readiness/step4/repro_jeddah_v1/results.md` and
`docs/dl_readiness/step4/repro_sandia/results.md` (identical to Step 2 and D2), false alarms per
day, tuning days → validation days:

| Model | Jeddah 5 min (Jan–Feb → Mar–May) | Sandia 1 min (May–Jun → Jun–Jul) |
|---|---|---|
| NASIM-GBT | 0.000 → 0.000 | 0.185 → 0.357 |
| GRU, seeds 0 / 1 / 2 | 0.182 / 0.164 / 0.109 → 0.435 / 0.467 / 0.402 | 0.111 / 0.148 / 0.111 → 0.030 / 0.089 / 0.030 |
| 1D-CNN, seeds 0 / 1 / 2 | 0.164 / 0.182 / 0.182 → 0.315 / 0.370 / 0.337 | 0.111 / 0.111 / 0.185 → 0.327 / 0.059 / 0.208 |
| CUSUM | 0.182 → 0.413 | 0.185 → 0.178 |

The drift goes both ways, and it is large: a model that meets the budget on its tuning days can
double its false alarms a few weeks later. This is why D3 adds a validation fold for new data:
the report shows days the threshold was not chosen on.

## 6. What would change the conclusion

1. **At least one year of 1-min data from our own module in Makkah.** All numbers here are from
   two other sites (Jeddah houses, Sandia), mostly at 5 min; one year covers every season's
   threshold drift.
2. **Labels that do not come from the temperature rule.** As long as the label is the 3 °C /
   10 min rise, the rule wins partly by construction. Bench marker-button presses or the start
   times of controlled spikes (shade mesh, windbreak) can be passed with `--labels`; only then
   does "AI beats a rule" become a fair question.

## 7. How to run it on the supervisor's data

```
python -m dl.ingest --src <folder with the files> --out out/dl_readiness/<name>.parquet --tz Asia/Riyadh --lat <deg> --lon <deg>
python -m dl.score_all --data out/dl_readiness/<name>.parquet            # TEST locked: reports the validation days
python -m dl.score_all --data out/dl_readiness/<name>.parquet --unlock-test   # once, on a clean commit: the H4 verdict
```

Add `--labels <csv with start[,end]>` to both `dl.score_all` runs if independent spike labels
exist. The data contract (columns, 1-min preferred / 5-min accepted, time zone, gaps) is in
`docs/DL_DATA_CONTRACT.md`. The split is 50 % fit / 15 % tune / 15 % validation / 20 % TEST of
complete days (D3). The unlock is recorded in `out/dl_readiness/<name>/TEST_EVALUATED.json`; a
second unlock needs `--force` and is reported as a deviation.

## 8. Limitations

- Validation folds are small (Sandia 34 days, Jeddah 92 days), so the intervals are wide.
- The pre-registered 1-min run had a training/scoring mismatch (D1); the D1 and D2 numbers are
  labelled deviations, and the pre-registered numbers are kept next to them.
- NASIM's size is a proxy: all trees in the booster, including the 20 rounds trained after the
  best iteration (e.g. 0.8 KB for the re-tuned 1-min model). The 64 KB ESP32 budget is an
  estimate, not measured on the board.
- `--labels` is tested only by unit tests, not end to end on real labels; with start times only,
  each spike window is assumed to last 30 min.
- Jeddah's "wind" is an assumed channel; it only enters the exploratory GRU-with-wind run.
