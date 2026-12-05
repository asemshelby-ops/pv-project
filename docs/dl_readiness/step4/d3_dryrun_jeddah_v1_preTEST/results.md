# dl.score_all — jeddah_v1_preTEST

Run 20261205-173230 · commit `a9049f6` · resolution 5 min · label source: **temperature-rise rule (prereg §2, D1 at 1 min)**

> Label source = the temperature-rise rule. The threshold rule is (close to) a copy of the label definition (5 min: the same 3 °C / 10 min rise; 1 min: endpoint rise vs rise above the 10-min minimum), so its recall is partly by construction.

TEST: **locked**

Folds (whole days, chronological): fit 181 days (2022-06-03 … 2022-11-30), tune 54 days (2022-12-01 … 2023-01-23), val 55 days (2023-01-24 … 2023-03-19), test 73 days (2023-03-20 … 2023-05-31)

Data contract: required_columns: PASS; resolution: ACCEPTED; length: PASS; spikes: PASS; flat Tm runs ≥ 60 min: 73

Rows marked * are not pre-registered for Step 4 (reference only). Delay = rise start → first alarm, median over detected spikes only. Matched = secondary: best recall at FA/day ≤ 0.10 with the threshold swept on that fold itself. The tune fold is the selection fold (optimistic). Verdict rule as pre-registered (H4): A beats B needs the CI above 0 AND A's FA/day ≤ 0.20 on that fold; B beats A needs only the CI below 0, so read the FA/day column too.

## tune fold (54 days) — selection fold

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 95.5 % | 0.000 | 10.0 | 95.5 % | — |
| CUSUM | 76.9 % | 0.148 | 10.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 95.5 % | 0.000 | 10.0 | 95.5 % | — |
| NASIM-GBT | 95.5 % | 0.000 | 10.0 | 95.5 % | 8.7 |
| GRU s0 | 59.3 % | 0.185 | 10.0 | 48.9 % | 21.4 |
| GRU s1 | 59.3 % | 0.185 | 10.0 | 54.9 % | 21.4 |
| GRU s2 | 55.2 % | 0.148 | 10.0 | 42.2 % | 21.4 |
| 1D-CNN s0 | 48.1 % | 0.185 | 10.0 | 0.0 % | 26.7 |
| 1D-CNN s1 | 57.1 % | 0.185 | 10.0 | 42.9 % | 26.7 |
| 1D-CNN s2 | 46.3 % | 0.148 | 10.0 | 38.4 % | 26.7 |
| NASIM-GBT default settings (reference) * | 95.5 % | 0.000 | 10.0 | 95.5 % | 8.7 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -18.7 pp (-23.8 to -14.1) | 0.148 / 0.000 | NASIM-GBT beats CUSUM |
| GRU − NASIM-GBT | -37.6 pp (-44.9 to -30.7) | 0.173 / 0.000 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -45.0 pp (-52.7 to -37.7) | 0.173 / 0.000 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule (10 min, 3.0 °C): no difference shown |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule re-tuned (D2 method): no difference shown |

## val fold (55 days)

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 94.4 % | 0.000 | 10.0 | 94.4 % | — |
| CUSUM | 73.5 % | 0.182 | 10.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 94.4 % | 0.000 | 10.0 | 94.4 % | — |
| NASIM-GBT | 94.4 % | 0.000 | 10.0 | 94.4 % | 8.7 |
| GRU s0 | 52.2 % | 0.200 | 10.0 | 29.3 % | 21.4 |
| GRU s1 | 51.0 % | 0.182 | 10.0 | 39.0 % | 21.4 |
| GRU s2 | 46.6 % | 0.109 | 10.0 | 33.3 % | 21.4 |
| 1D-CNN s0 | 34.1 % | 0.091 | 10.0 | 36.1 % | 26.7 |
| 1D-CNN s1 | 42.6 % | 0.127 | 10.0 | 38.2 % | 26.7 |
| 1D-CNN s2 | 32.1 % | 0.091 | 10.0 | 37.3 % | 26.7 |
| NASIM-GBT default settings (reference) * | 94.4 % | 0.000 | 10.0 | 94.4 % | 8.7 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -20.9 pp (-26.7 to -15.7) | 0.182 / 0.000 | NASIM-GBT beats CUSUM |
| GRU − NASIM-GBT | -44.4 pp (-51.9 to -37.2) | 0.164 / 0.000 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -58.1 pp (-66.0 to -50.1) | 0.103 / 0.000 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule (10 min, 3.0 °C): no difference shown |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule re-tuned (D2 method): no difference shown |

Better DL model by tune fold (H4): **GRU**. H4 is decided on the TEST fold only; folds other than TEST are descriptive.
