# dl.score_all — nrel_sys4_1min

Run 20261207-202436 · commit `edd2b4a` · resolution 1 min · label source: **temperature-rise rule (prereg §2, D1 at 1 min)**

> Label source = the temperature-rise rule. The threshold rule is (close to) a copy of the label definition (5 min: the same 3 °C / 10 min rise; 1 min: endpoint rise vs rise above the 10-min minimum), so its recall is partly by construction.

TEST: **locked**

Folds (whole days, chronological): fit 348 days (2015-01-01 … 2015-12-30), tune 104 days (2015-12-31 … 2016-04-12), val 104 days (2016-04-13 … 2016-07-25), test 140 days (2016-07-26 … 2016-12-12)

Data contract: required_columns: PASS; resolution: PREFERRED; length: PASS; spikes: PASS; flat Tm runs ≥ 60 min: 0

Rows marked * are not pre-registered for Step 4 (reference only). Delay = rise start → first alarm, median over detected spikes only. Matched = secondary: best recall at FA/day ≤ 0.10 with the threshold swept on that fold itself. The tune fold is the selection fold (optimistic). Verdict rule as pre-registered (H4): A beats B needs the CI above 0 AND A's FA/day ≤ 0.20 on that fold; B beats A needs only the CI below 0, so read the FA/day column too.

## tune fold (104 days) — selection fold

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 84.5 % | 0.398 | 9.0 | 59.1 % | — |
| CUSUM | 77.5 % | 0.167 | 6.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 56.2 % | 0.094 | 9.0 | 59.1 % | — |
| NASIM-GBT | 77.6 % | 0.188 | 5.0 | 71.0 % | 10.8 |
| GRU s0 | 74.6 % | 0.188 | 6.0 | 58.9 % | 7.8 |
| GRU s1 | 65.2 % | 0.157 | 5.0 | 59.7 % | 7.8 |
| GRU s2 | 70.1 % | 0.167 | 5.0 | 66.1 % | 7.8 |
| 1D-CNN s0 | 78.3 % | 0.188 | 6.0 | 72.7 % | 26.7 |
| 1D-CNN s1 | 75.3 % | 0.157 | 6.0 | 71.3 % | 26.7 |
| 1D-CNN s2 | 75.5 % | 0.136 | 6.0 | 68.2 % | 26.7 |
| NASIM-GBT default settings (reference) * | 77.6 % | 0.188 | 5.0 | 71.0 % | 10.8 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -0.1 pp (-2.8 to +2.4) | 0.167 / 0.188 | CUSUM vs NASIM-GBT: no difference shown |
| GRU − NASIM-GBT | -7.6 pp (-10.5 to -4.9) | 0.171 / 0.188 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -1.2 pp (-3.4 to +0.9) | 0.160 / 0.188 | 1D-CNN vs NASIM-GBT: no difference shown |
| NASIM-GBT default settings (reference) − NASIM-GBT * | +0.0 pp (+0.0 to +0.0) | 0.188 / 0.188 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | -6.9 pp (-11.3 to -2.5) | 0.188 / 0.398 | Threshold rule (10 min, 3.0 °C) beats NASIM-GBT |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +21.4 pp (+17.9 to +24.6) | 0.188 / 0.094 | NASIM-GBT beats Threshold rule re-tuned (D2 method) |

## val fold (104 days)

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 80.6 % | 0.452 | 9.0 | 0.0 % | — |
| CUSUM | 77.0 % | 0.356 | 5.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 54.5 % | 0.260 | 9.0 | 0.0 % | — |
| NASIM-GBT | 79.3 % | 0.645 | 5.0 | 61.2 % | 10.8 |
| GRU s0 | 74.7 % | 0.366 | 5.0 | 62.6 % | 7.8 |
| GRU s1 | 71.5 % | 0.385 | 5.0 | 48.4 % | 7.8 |
| GRU s2 | 73.0 % | 0.529 | 5.0 | 51.6 % | 7.8 |
| 1D-CNN s0 | 77.9 % | 0.366 | 5.0 | 63.9 % | 26.7 |
| 1D-CNN s1 | 80.0 % | 0.423 | 5.0 | 58.5 % | 26.7 |
| 1D-CNN s2 | 65.9 % | 0.241 | 5.0 | 51.1 % | 26.7 |
| NASIM-GBT default settings (reference) * | 79.3 % | 0.645 | 5.0 | 61.2 % | 10.8 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -2.3 pp (-4.4 to -0.2) | 0.356 / 0.645 | NASIM-GBT beats CUSUM |
| GRU − NASIM-GBT | -6.2 pp (-8.0 to -4.4) | 0.427 / 0.645 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -4.7 pp (-6.3 to -3.0) | 0.343 / 0.645 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | +0.0 pp (+0.0 to +0.0) | 0.645 / 0.645 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | -1.3 pp (-4.5 to +1.9) | 0.645 / 0.452 | NASIM-GBT vs Threshold rule (10 min, 3.0 °C): no difference shown |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +24.7 pp (+21.7 to +27.7) | 0.645 / 0.260 | NASIM-GBT vs Threshold rule re-tuned (D2 method): no difference shown |

Better DL model by tune fold (H4): **1D-CNN**. H4 is decided on the TEST fold only; folds other than TEST are descriptive.
