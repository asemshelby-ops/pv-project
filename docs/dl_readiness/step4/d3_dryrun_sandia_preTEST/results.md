# dl.score_all — sandia_preTEST

Run 20261205-173629 · commit `a9049f6` · resolution 1 min · label source: **temperature-rise rule (prereg §2, D1 at 1 min)**

> Label source = the temperature-rise rule. The threshold rule is (close to) a copy of the label definition (5 min: the same 3 °C / 10 min rise; 1 min: endpoint rise vs rise above the 10-min minimum), so its recall is partly by construction.

TEST: **locked**

Folds (whole days, chronological): fit 82 days (2020-02-01 … 2020-04-23), tune 25 days (2020-04-24 … 2020-05-18), val 25 days (2020-05-19 … 2020-06-12), test 33 days (2020-06-13 … 2020-07-16)

Data contract: required_columns: PASS; resolution: PREFERRED; length: PASS; spikes: PASS; flat Tm runs ≥ 60 min: 0

Rows marked * are not pre-registered for Step 4 (reference only). Delay = rise start → first alarm, median over detected spikes only. Matched = secondary: best recall at FA/day ≤ 0.10 with the threshold swept on that fold itself. The tune fold is the selection fold (optimistic). Verdict rule as pre-registered (H4): A beats B needs the CI above 0 AND A's FA/day ≤ 0.20 on that fold; B beats A needs only the CI below 0, so read the FA/day column too.

## tune fold (25 days) — selection fold

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 87.0 % | 0.160 | 9.0 | 46.1 % | — |
| CUSUM | 70.8 % | 0.200 | 7.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 87.0 % | 0.160 | 9.0 | 46.1 % | — |
| NASIM-GBT | 58.4 % | 0.160 | 7.0 | 48.1 % | 5.8 |
| GRU s0 | 59.1 % | 0.160 | 5.0 | 53.2 % | 25.5 |
| GRU s1 | 43.5 % | 0.080 | 5.0 | 43.5 % | 25.5 |
| GRU s2 | 44.8 % | 0.160 | 4.0 | 37.7 % | 25.5 |
| 1D-CNN s0 | 60.4 % | 0.200 | 6.0 | 46.1 % | 26.7 |
| 1D-CNN s1 | 39.6 % | 0.200 | 4.0 | 24.7 % | 26.7 |
| 1D-CNN s2 | 40.9 % | 0.200 | 4.0 | 31.8 % | 26.7 |
| NASIM-GBT default settings (reference) * | 51.9 % | 0.000 | 6.5 | 51.9 % | 2.9 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | +12.3 pp (+7.5 to +17.2) | 0.200 / 0.160 | CUSUM beats NASIM-GBT |
| GRU − NASIM-GBT | -9.3 pp (-14.7 to -4.8) | 0.133 / 0.160 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -11.5 pp (-19.8 to -3.8) | 0.200 / 0.160 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | -6.5 pp (-11.6 to -2.6) | 0.000 / 0.160 | NASIM-GBT beats NASIM-GBT default settings (reference) |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | -28.6 pp (-43.2 to -16.9) | 0.160 / 0.160 | Threshold rule (10 min, 3.0 °C) beats NASIM-GBT |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | -28.6 pp (-43.2 to -16.9) | 0.160 / 0.160 | Threshold rule re-tuned (D2 method) beats NASIM-GBT |

## val fold (25 days)

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 84.5 % | 0.280 | 9.0 | 57.5 % | — |
| CUSUM | 68.4 % | 0.320 | 5.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 84.5 % | 0.280 | 9.0 | 57.5 % | — |
| NASIM-GBT | 64.4 % | 0.080 | 5.0 | 64.4 % | 5.8 |
| GRU s0 | 53.4 % | 0.440 | 5.0 | 40.8 % | 25.5 |
| GRU s1 | 43.1 % | 0.080 | 4.0 | 43.1 % | 25.5 |
| GRU s2 | 46.0 % | 0.160 | 4.0 | 40.8 % | 25.5 |
| 1D-CNN s0 | 55.7 % | 0.480 | 5.0 | 33.9 % | 26.7 |
| 1D-CNN s1 | 47.1 % | 0.280 | 3.5 | 0.0 % | 26.7 |
| 1D-CNN s2 | 44.3 % | 0.400 | 3.0 | 9.8 % | 26.7 |
| NASIM-GBT default settings (reference) * | 60.9 % | 0.080 | 5.0 | 60.9 % | 2.9 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | +4.0 pp (-3.2 to +10.1) | 0.320 / 0.080 | CUSUM vs NASIM-GBT: no difference shown |
| GRU − NASIM-GBT | -16.9 pp (-26.4 to -9.1) | 0.227 / 0.080 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -15.3 pp (-25.2 to -7.5) | 0.387 / 0.080 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | -3.4 pp (-6.5 to +0.0) | 0.080 / 0.080 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | -20.1 pp (-32.5 to -10.7) | 0.080 / 0.280 | Threshold rule (10 min, 3.0 °C) beats NASIM-GBT |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | -20.1 pp (-32.5 to -10.7) | 0.080 / 0.280 | Threshold rule re-tuned (D2 method) beats NASIM-GBT |

Better DL model by tune fold (H4): **1D-CNN**. H4 is decided on the TEST fold only; folds other than TEST are descriptive.
