# dl.score_all — jeddah_v1

Run 20261205-164817 · commit `ab1c25a` · resolution 5 min · label source: **temperature-rise rule (prereg §2, D1 at 1 min)**

> Label source = the temperature-rise rule. The threshold rule is (close to) a copy of the label definition (5 min: the same 3 °C / 10 min rise; 1 min: endpoint rise vs rise above the 10-min minimum), so its recall is partly by construction.

TEST: **locked**

Folds (whole days, chronological): fit 216 days (2022-06-03 … 2023-01-04), tune 55 days (2023-01-05 … 2023-02-28), val 92 days (2023-03-01 … 2023-05-31), test 369 days (2023-06-01 … 2024-06-03)

Data contract: required_columns: PASS; resolution: ACCEPTED; length: PASS; spikes: PASS; flat Tm runs ≥ 60 min: 165

Rows marked * are not pre-registered for Step 4 (reference only). Delay = rise start → first alarm, median over detected spikes only. Matched = secondary: best recall at FA/day ≤ 0.10 with the threshold swept on that fold itself. The tune fold is the selection fold (optimistic). Verdict rule as pre-registered (H4): A beats B needs the CI above 0 AND A's FA/day ≤ 0.20 on that fold; B beats A needs only the CI below 0, so read the FA/day column too.

## tune fold (55 days) — selection fold

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 94.3 % | 0.000 | 10.0 | 94.3 % | — |
| CUSUM | 80.3 % | 0.182 | 10.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 94.3 % | 0.000 | 10.0 | 94.3 % | — |
| NASIM-GBT | 94.3 % | 0.000 | 10.0 | 94.3 % | 10.1 |
| GRU s0 | 72.0 % | 0.182 | 10.0 | 59.1 % | 21.4 |
| GRU s1 | 69.7 % | 0.164 | 10.0 | 61.4 % | 21.4 |
| GRU s2 | 69.7 % | 0.109 | 10.0 | 60.2 % | 21.4 |
| 1D-CNN s0 | 68.6 % | 0.164 | 10.0 | 58.3 % | 14.9 |
| 1D-CNN s1 | 64.8 % | 0.182 | 10.0 | 58.3 % | 14.9 |
| 1D-CNN s2 | 68.6 % | 0.182 | 10.0 | 56.4 % | 14.9 |
| NASIM-GBT default settings (reference) * | 94.3 % | 0.000 | 10.0 | 94.3 % | 10.1 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -14.0 pp (-18.5 to -9.6) | 0.182 / 0.000 | NASIM-GBT beats CUSUM |
| GRU − NASIM-GBT | -23.9 pp (-29.7 to -18.4) | 0.152 / 0.000 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -27.0 pp (-32.7 to -21.7) | 0.176 / 0.000 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule (10 min, 3.0 °C): no difference shown |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule re-tuned (D2 method): no difference shown |

## val fold (92 days)

| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |
|---|---|---|---|---|---|
| Threshold rule (10 min, 3.0 °C) | 94.8 % | 0.000 | 10.0 | 94.8 % | — |
| CUSUM | 80.5 % | 0.413 | 10.0 | — | — |
| Threshold rule re-tuned (D2 method) * | 94.8 % | 0.000 | 10.0 | 94.8 % | — |
| NASIM-GBT | 94.8 % | 0.000 | 10.0 | 95.3 % | 10.1 |
| GRU s0 | 66.7 % | 0.435 | 10.0 | 44.3 % | 21.4 |
| GRU s1 | 69.5 % | 0.467 | 10.0 | 46.4 % | 21.4 |
| GRU s2 | 66.9 % | 0.402 | 10.0 | 40.4 % | 21.4 |
| 1D-CNN s0 | 65.1 % | 0.315 | 10.0 | 52.1 % | 14.9 |
| 1D-CNN s1 | 63.3 % | 0.370 | 10.0 | 32.6 % | 14.9 |
| 1D-CNN s2 | 63.8 % | 0.337 | 10.0 | 47.7 % | 14.9 |
| NASIM-GBT default settings (reference) * | 94.8 % | 0.000 | 10.0 | 95.3 % | 10.1 |

| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |
|---|---|---|---|
| CUSUM − NASIM-GBT | -14.3 pp (-18.3 to -10.6) | 0.413 / 0.000 | NASIM-GBT beats CUSUM |
| GRU − NASIM-GBT | -27.1 pp (-32.7 to -21.9) | 0.435 / 0.000 | NASIM-GBT beats GRU |
| 1D-CNN − NASIM-GBT | -30.7 pp (-36.0 to -25.8) | 0.341 / 0.000 | NASIM-GBT beats 1D-CNN |
| NASIM-GBT default settings (reference) − NASIM-GBT * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT default settings (reference) vs NASIM-GBT: no difference shown |
| NASIM-GBT − Threshold rule (10 min, 3.0 °C) | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule (10 min, 3.0 °C): no difference shown |
| NASIM-GBT − Threshold rule re-tuned (D2 method) * | +0.0 pp (+0.0 to +0.0) | 0.000 / 0.000 | NASIM-GBT vs Threshold rule re-tuned (D2 method): no difference shown |

Better DL model by tune fold (H4): **GRU**. H4 is decided on the TEST fold only; folds other than TEST are descriptive.
