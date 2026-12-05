# dl.score_all — sandia

Run 20261205-165307 · commit `ab1c25a` · resolution 1 min · label source: **temperature-rise rule (prereg §2, D1 at 1 min)**

> Label source = the temperature-rise rule. The threshold rule is (close to) a copy of the label definition (5 min: the same 3 °C / 10 min rise; 1 min: endpoint rise vs rise above the 10-min minimum), so its recall is partly by construction.

TEST: **locked**

Folds (whole days, chronological): fit 106 days (2020-02-01 … 2020-05-16), tune 27 days (2020-05-17 … 2020-06-12), val 34 days (2020-06-13 … 2020-07-16), test 168 days (2020-07-17 … 2020-12-31)

Data contract: required_columns: PASS; resolution: PREFERRED; length: PASS; spikes: PASS; flat Tm runs ≥ 60 min: 0

Rows marked * are not pre-registered for Step 4 (reference only). Delay = rise start → first alarm, median over detected spikes only. Matched = secondary: best recall at FA/day ≤ 0.10 with the threshold swept on that fold itself. The tune fold is the selection fold (optimistic). Verdict rule as pre-registered (H4): A beats B needs the CI above 0 AND A's FA/day ≤ 0.20 on that fold; B beats A needs only the CI below 0, so read the FA/day column too.

## tune fold (27 days) — selection fold

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 84.5 % | 0.259 | 9.0 | 58.0 % | — |
| CUSUM | 68.5 % | 0.185 | 5.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 58.0 % | 0.074 | 9.0 | 58.0 % | — |
| NASIM-GBT | 70.7 % | 0.185 | 5.0 | 45.9 % | 0.8 |
| GRU s0 | 55.8 % | 0.111 | 5.0 | 50.8 % | 9.9 |
| GRU s1 | 50.8 % | 0.148 | 5.0 | 48.6 % | 9.9 |
| GRU s2 | 37.0 % | 0.111 | 4.0 | 28.2 % | 9.9 |
| 1D-CNN s0 | 54.7 % | 0.111 | 5.0 | 37.6 % | 14.9 |
| 1D-CNN s1 | 47.5 % | 0.111 | 4.0 | 33.1 % | 14.9 |
| 1D-CNN s2 | 53.0 % | 0.185 | 4.5 | 16.6 % | 14.9 |
| NASIM-GBT default settings (reference) * | 61.9 % | 0.185 | 5.0 | 57.5 % | 4.9 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -2.2 pp (-9.1 to +3.3) | 0.185 / 0.185 | CUSUM vs NASIM-GBT: no difference shown |
| GRU − NASIM-GBT | -22.8 pp (-31.3 to -16.1) | 0.123 / 0.185 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -19.0 pp (-26.2 to -13.1) | 0.136 / 0.185 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | -8.8 pp (-14.1 to -4.8) | 0.185 / 0.185 | NASIM-GBT beats NASIM-GBT default settings (reference) |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | -13.8 pp (-23.3 to -6.7) | 0.185 / 0.259 | Threshold rule (10 min, 3.0 °C) beats NASIM-GBT |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +12.7 pp (+6.1 to +18.8) | 0.185 / 0.074 | NASIM-GBT beats Threshold rule re-tuned (D2 method) |

## val fold (34 days)

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 89.2 % | 0.208 | 9.0 | 62.6 % | — |
| CUSUM | 77.9 % | 0.178 | 6.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 64.6 % | 0.119 | 9.0 | 62.6 % | — |
| NASIM-GBT | 71.3 % | 0.357 | 5.0 | 52.3 % | 0.8 |
| GRU s0 | 49.7 % | 0.030 | 5.0 | 53.8 % | 9.9 |
| GRU s1 | 45.6 % | 0.089 | 5.0 | 45.6 % | 9.9 |
| GRU s2 | 39.0 % | 0.030 | 6.0 | 39.0 % | 9.9 |
| 1D-CNN s0 | 52.8 % | 0.327 | 5.0 | 40.5 % | 14.9 |
| 1D-CNN s1 | 46.2 % | 0.059 | 5.0 | 46.2 % | 14.9 |
| 1D-CNN s2 | 52.3 % | 0.208 | 5.0 | 40.5 % | 14.9 |
| NASIM-GBT default settings (reference) * | 61.0 % | 0.178 | 5.0 | 53.8 % | 4.9 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | +6.7 pp (-0.5 to +13.6) | 0.178 / 0.357 | CUSUM vs NASIM-GBT: no difference shown |
| GRU − NASIM-GBT | -26.5 pp (-33.5 to -20.3) | 0.050 / 0.357 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -20.9 pp (-28.9 to -14.0) | 0.198 / 0.357 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | -10.3 pp (-16.1 to -5.3) | 0.178 / 0.357 | NASIM-GBT beats NASIM-GBT default settings (reference) |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | -17.9 pp (-25.5 to -11.1) | 0.357 / 0.208 | Threshold rule (10 min, 3.0 °C) beats NASIM-GBT |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +6.7 pp (-1.4 to +15.0) | 0.357 / 0.119 | NASIM-GBT vs Threshold rule re-tuned (D2 method): no difference shown |

Better DL model by tune fold (H4): **GRU**. H4 is decided on the TEST fold only; folds other than TEST are descriptive.
