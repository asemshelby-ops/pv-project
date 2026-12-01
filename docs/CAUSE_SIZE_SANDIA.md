# Alarm-Time Spike Cause Classification and Size/Duration Prediction — Sandia PSEL 2020

**Date:** `2026-12-02`  
**Branch:** `nasim-cause-size` (created from `nasim-real-train` commit `9a0ef17`)  
**Pre-registration:** Frozen prior to modeling in [docs/PREREGISTRATION.md](PREREGISTRATION.md) §9 (commit `37d0055`).  
**Data status:** All models, tables, parity runs, and figures use **real outdoor PV field measurements (Sandia National Laboratories PSEL, Albuquerque, NM, calendar year 2020; DOI `10.21948/2204673`)**. **Zero wind measurements are used as model inputs** (wind is used strictly for offline physical characterization of non-irradiance events). No hardware was flashed.

---

## Executive Summary

When real-trained `NASIM-GBT` fires an alarm at its low-false-alarm operating point (`p ≥ 0.81`, `persist = 2`, `0.060 FA/day` on `test`), can tiny ESP32-compatible models running **at alarm time without a wind sensor** tell a spray controller *(a) why* the spike is happening and *(b) how big* it will get?

- **(a) Cause classification (`Cause-GBT`, 75 depth-3 trees, zero wind input) — STRONG PASS (§9.6):**
  - On the `542` held-out test alarms (`80` wind-lull `non_irradiance`, `384` `irradiance`, `78` `mixed`), **`Cause-GBT`** achieves **`0.784` balanced accuracy** (`95% CI: 0.737–0.824`), **`82.7%` overall accuracy**, and **`95.6%` binary accuracy** separating wind-lull spikes from irradiance-involved spikes — beating the pre-registered **`dG/dt` (`dg_2m`) baseline (`0.564` balanced accuracy, `53.5%` accuracy, `71.0%` binary)** by **`+22.0 pp` (`95% CI: +15.7 to +27.6 pp`)**.
  - Against the **best simple rule** — the 2-threshold **10-min POA rise (`g_rise_10m`, `30 / 270 W/m²`, tuned strictly on `val` like the others; `0.742` balanced accuracy)** — `Cause-GBT` adds a **statistically significant but modest `+4.1 pp` balanced accuracy (`95% CI: +1.1 to +7.3 pp`)**, **`+9.6 pp` overall accuracy (`+6.8 to +12.4 pp`)**, and **`+6.5 pp` macro F1 (`+3.9 to +9.2 pp`)**. For binary wind-lull vs irradiance-involved separation alone, the two are **statistically tied** (`95.6%` vs `95.2%`, paired **`+0.4 pp`, `95% CI: −0.4 to +1.3 pp`**); `Cause-GBT`'s added value is mainly separating pure `irradiance` from `mixed` spikes (`+13.8 pp` irradiance recall, cutting irradiance → mixed errors from `104` to `50`).
  - Crucially, `Cause-GBT` makes almost **zero extreme swaps** (`0 / 80` wind-lull spikes misclassified as pure irradiance; only `4 / 384 = 1.0%` irradiance spikes misclassified as wind-lull), achieving **`88.9%` precision** on wind-lull alarms vs **`32.6%`** for `dG/dt`.
- **(b) Remaining temperature rise (`Size-GBT`, 30 depth-3 L1 trees) — MODERATE PASS (§9.6; useful for coarse tiering):**
  - Overall `test` MAE = **`3.34 °C`** (`95% CI: 2.96–3.78 °C`, Spearman $\rho = 0.473$), significantly beating both **`val median` (`3.76 °C`, paired `−0.42 °C [−0.58, −0.26]`)** and **`Linear rise_2m (L1)` (`3.63 °C`, paired `−0.29 °C [−0.42, −0.16]`)**.
  - On **wind-lull spikes (`n = 80`)**, MAE drops to **`2.22 °C`** (vs `2.65` / `2.62 °C`), and cause-stratified split-conformal **approximate 80% prediction intervals** reach **`76.3%` coverage** at **`3.01 °C` median width** — **`3.4×` sharper** than the `val median` baseline (`10.27 °C`). Overall approximate 80% PI coverage is **`72.0%`** (`55.1%` on `mixed`) — systematically below nominal 80% due to seasonal shift from the `val` to `test` months (§3.3).
- **(c) Minutes until peak (`Time-GBT`, 30 depth-3 L1 trees) — NEGATIVE RESULT (removed from firmware build):**
  - **No better than the validation median; controller uses fixed short spray pulses instead.** Overall `test` MAE = **`9.21 min`** (`8.07–10.56 min`), barely moving past `val median` (`9.51 min`, paired `−0.31 min [−0.56, −0.07]`, **`−3.2%`**) and `Linear rise_2m` (`9.54 min`, `−0.34 min`), with wide **`18.2 min`** approximate 80% intervals (`75.1%` coverage) and weak ranking ($\rho = 0.280$).
  - On **irradiance spikes (`n = 384`, 71% of alarms)**, `Time-GBT` (`6.70 min`) is **slightly worse than `val median` (`6.48 min`)** ($\rho = 0.116$) — reflecting the physical fact that future cloud/wind cessation is unobservable at alarm time. On wind-lull spikes (`n = 80`), it improves modestly (`9.73` vs `10.80 min`, `78.8%` coverage, `13.5 min` width, $\rho = 0.520$). Because this does not justify variable open-loop spray scheduling, **`Time-GBT` (model, bridge hook, and PI constants) has been removed from the ESP32 firmware build**; its training code, test metrics, and figures remain documented here as a negative result.
- **(d) Combined ESP32 fit (3 deployed models: `NASIM-GBT` + `Cause-GBT` + `Size-GBT`; compile-only, no flashing):**
  - The **three deployed models** (`NASIM-GBT` + `Cause-GBT` + `Size-GBT` + 6 Size-GBT approximate 80% PI constants; **no `Time-GBT`**) compile live inside `firmware/logger` for `esp32:esp32:esp32wrover` with **`0` own warnings**, using **`596,218 B` flash (`45%` of `1,310,720 B`, `+36,364 B` over detector-only, `10,524 B` saved by dropping `Time-GBT`, `55%` free)** and **`36,032 B` static RAM (`10%`, exact `0 B` extra RAM)**.
  - Across all **`120,947`** held-out test samples (`911` alarms), PC-vs-C parity shows **`0` alarm mismatches and `0` cause flips** in both **`double` (`0.0` exact error across all 18 features, Cause, Size, and approximate 80% PIs)** and **`float` (`cause max |Δp| = 1.58 × 10⁻⁷`, `size max diff = 1.38 × 10⁻⁶ °C`)**.

---

## 1. Frozen Protocol, Alarm Stream, and Zero-Wind Features (§9)

- **Split (identical to `docs/REAL_TRAIN_SANDIA.md`):**
  - **`val` (`2020-02-01`–`2020-07-16`, `167` days):** Leak-free 5-fold blocked whole-day OOF `NASIM-GBT` alarms (`p_oof ≥ 0.81`, `persist = 2`, `silence = 10 min`) detected **`1,049` valid spikes** (`251` `non_irradiance`, `666` `irradiance`, `132` `mixed`, plus `33` FAs and `238` neutral minor rises). All model selection (5-fold blocked whole-day OOF CV), baseline thresholds, linear fits, and conformal 80% residual quantiles were frozen strictly on these `1,049` `val` alarms.
  - **`test` (`2020-07-17`–`2020-12-31`, `168` days, evaluated once per task):** Frozen `val`-trained `NASIM-GBT` (`p ≥ 0.81`, `persist = 2`) detected **`542` valid spikes** (**`80` `non_irradiance`**, **`384` `irradiance`**, **`78` `mixed`**, plus `10` FAs and `181` neutral). Unit of analysis is the **first alarm** per detected spike (`start <= t_alarm <= end + 2 min`).
- **18 strictly causal, zero-wind ESP32 features (`analysis/sandia_cause_size.py:build_alarm_features_1min`):**
  - Existing 10 `NASIM-GBT` features (`f[0..9]`): `rise_2m`, `rise_5m`, `rise_10m`, `g_change_2m`, `g_range_10m`, `kc`, `cos_zenith`, `excess_per_g`, `cusum_d`, `cusum_S`.
  - 8 zero-wind features read from the **same** 10-min `T` and `G` ring buffers (`f[10..17]`, `0 B` extra ring RAM): `g_now`, `dg_2m`, `dg_5m`, `dg_10m`, `g_rise_10m = G[k] - min(G[k-10..k])`, `g_drop_10m = max(G[k-10..k]) - G[k]`, `t_excess = T[k] - Ta[k]`, `accel_2m_5m = rise_2m - 0.4 * rise_5m`. Verified by unit test to be strictly causal and bit-identical under arbitrary wind perturbation.

---

## 2. Alarm-Time Cause Classification Results (`test`, `n = 542`)

### 2.1 Held-Out Test Metrics (95% Whole-Day Bootstrap CIs, `n = 2000`)

| Model (`val`-frozen configuration) | **Balanced acc. (95% CI)** | Paired vs `dG/dt` (95% CI) | Paired vs `g_rise_10m` (95% CI) | Overall acc. | Macro F1 | **Wind-lull (`non_irr`) rec / prec / F1** | `irradiance` rec / prec / F1 | `mixed` rec / prec / F1 | Binary wind-lull acc. |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`Cause-GBT` (`25 × 3` trees, `balanced`)** | **0.784** (0.737–0.824) | **+22.0 pp (+15.7 to +27.6)** | **+4.1 pp (+1.1 to +7.3)** | **0.827** | **0.762** | **0.800 / 0.889 / 0.842** | **0.859 / 0.943 / 0.899** | **0.692 / 0.450 / 0.545** | **0.956** |
| `Best simple rule: 10-min g_rise_10m` (`30 / 270 W/m²`) | 0.742 (0.692–0.790) | +17.8 pp (+12.0 to +23.3) | *(ref)* | 0.731 | 0.697 | 0.763 / 0.897 / 0.824 | 0.721 / 0.945 / 0.818 | 0.744 / 0.320 / 0.448 | 0.952 |
| `dG/dt baseline (dg_2m)` (`10 / 50 W/m²`) | 0.564 (0.519–0.615) | *(ref)* | — | 0.535 | 0.458 | 0.900 / **0.326** / 0.478 | 0.510 / 0.887 / 0.648 | 0.282 / 0.220 / 0.247 | 0.710 |

### 2.2 Held-Out Test 3×3 Confusion Matrices (`n = 542`; rows = true, cols = predicted)

| True cause (`n`) | `Cause-GBT`: pred `non_irr` | pred `irrad.` | pred `mixed` | | `g_rise_10m` rule: pred `non_irr` | pred `irrad.` | pred `mixed` | | `dG/dt` (`dg_2m`): pred `non_irr` | pred `irrad.` | pred `mixed` |
|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|---:|
| **`non_irradiance` (`80`)** | **64 (80.0%)** | **0 (0.0%)** | 16 (20.0%) | | 61 (76.3%) | 0 (0.0%) | 19 (23.8%) | | 72 (90.0%) | 1 (1.3%) | 7 (8.8%) |
| **`irradiance` (`384`)** | **4 (1.0%)** | **330 (85.9%)** | 50 (13.0%) | | 3 (0.8%) | 277 (72.1%) | **104 (27.1%)** | | **117 (30.5%)** | 196 (51.0%) | 71 (18.5%) |
| **`mixed` (`78`)** | 4 (5.1%) | 20 (25.6%) | **54 (69.2%)** | | 4 (5.1%) | 16 (20.5%) | 58 (74.4%) | | 32 (41.0%) | 24 (30.8%) | 22 (28.2%) |

### 2.3 Paired Comparison: `Cause-GBT` vs Best Simple Rule (`g_rise_10m`, Tuned on `val` Only)

To test how much the 75-tree `Cause-GBT` actually adds over the strongest 1-feature rule from the same alarm-time feature set, we compare `Cause-GBT` directly against the 2-threshold `g_rise_10m` rule (`non_irradiance` if `g_rise_10m ≤ 30 W/m²`, `mixed` if `30 < g_rise_10m < 270 W/m²`, `irradiance` if `g_rise_10m ≥ 270 W/m²`), whose thresholds were grid-tuned strictly on `val` (`val` OOF balanced accuracy `0.816`) exactly like `dg_2m` and `Cause-GBT`:

| Metric (`test`, `n = 542` alarms) | `Cause-GBT` | `g_rise_10m` rule (`val`-tuned) | **Paired diff (`Cause-GBT − g_rise_10m`)** | **95% day-bootstrap CI (`n = 2000`)** | CI excludes 0? |
|---|---:|---:|---:|---:|:---:|
| **Balanced accuracy** | **0.784** | 0.742 | **+4.1 pp** (`+0.041`) | **+1.1 to +7.3 pp** | **Yes** |
| **Overall accuracy** | **0.827** | 0.731 | **+9.6 pp** (`+0.096`) | **+6.8 to +12.4 pp** | **Yes** |
| **Macro F1** | **0.762** | 0.697 | **+6.5 pp** (`+0.065`) | **+3.9 to +9.2 pp** | **Yes** |
| `irradiance` recall | **0.859** | 0.721 | **+13.8 pp** (`+0.138`) | **+10.4 to +17.5 pp** | **Yes** |
| Wind-lull (`non_irradiance`) recall | **0.800** | 0.763 | +3.8 pp (`+0.038`) | 0.0 to +8.5 pp | No *(lower bound 0.0)* |
| `mixed` recall | 0.692 | **0.744** | −5.1 pp (`−0.051`) | −12.3 to +2.6 pp | No |
| **Binary wind-lull vs irradiance-involved acc.** | **0.956** | **0.952** | **+0.4 pp** (`+0.004`) | **−0.4 to +1.3 pp** | **No *(tie)*** |

**Plainly stated — what `Cause-GBT` adds over the `g_rise_10m` rule:**
- Most of the `+22.0 pp` leap over `dG/dt` (`dg_2m`) comes simply from switching the lookback window from 2 minutes to 10 minutes (`g_rise_10m` alone delivers **`+17.8 pp`**, `0.564 → 0.742`), because a module's ~`6 min` thermal lag means cloud-edge irradiance jumps have often plateaued by alarm time (`dg_2m ≤ 10 W/m²`), causing `dg_2m` to mislabel `117 / 384` (`30.5%`) of irradiance spikes as wind lulls.
- On top of `g_rise_10m`, **`Cause-GBT` adds a real but modest `+4.1 pp` balanced accuracy (`95% CI: +1.1 to +7.3 pp`), `+9.6 pp` overall accuracy (`+6.8 to +12.4 pp`), and `+6.5 pp` macro F1 (`+3.9 to +9.2 pp`)** by combining `g_rise_10m` (`4,531` gain, `80` splits) with `g_range_10m` (`1,871`), `rise_10m` (`612`), `g_now` (`306`), `dg_10m` (`290`), and `t_excess` (`226`).
- **Practically:** if a controller only needs the **binary** flag *"wind-lull vs irradiance-involved"*, the two-line `g_rise_10m ≤ 30 W/m²` threshold is **statistically indistinguishable from `Cause-GBT`** (`95.2%` vs `95.6%`, paired diff `+0.4 pp [−0.4 to +1.3 pp]`, `0` wind-lull → irradiance errors in both) and costs essentially zero flash. `Cause-GBT` earns its `25.8 KiB` of flash specifically when the controller wants **clean 3-way separation between pure `irradiance` and `mixed` spikes**: it cuts `irradiance → mixed` mistakes in half (`50` vs `104` out of `384`, **`+13.8 pp`** irradiance recall [`+10.4 to +17.5 pp`]), raising `mixed` precision from `32.0%` to `45.0%`, at the cost of a non-significant `−5.1 pp` dip in `mixed` recall (`−12.3 to +2.6 pp`). On the `10` unmatched test false alarms, `Cause-GBT` predicted `3` `non_irradiance`, `4` `irradiance`, `3` `mixed`.

![Alarm-time spike cause confusion matrices and metric comparison with 95% CIs (real data, Sandia 2020)](cause_size_sandia/fig1_cause_confusion_and_metrics.png)  
*Figure 1 — real data, Sandia 2020: Held-out test 3×3 confusion matrices for `Cause-GBT` (left, `0` wind-lull → irradiance errors) vs the `dG/dt` (`dg_2m`) baseline (center, `117` irradiance spikes mislabelled as wind-lull), and metric comparison with 95% whole-day bootstrap CIs (right).*

---

## 3. Alarm-Time Size and Duration Prediction Results (`test`, `n = 542`)

### 3.1 Remaining Temperature Rise to Peak (`remaining_rise_C`, °C) — Split by Cause

`Size-GBT` selected `30` depth-3 L1 trees (`val` OOF MAE `2.54 °C`). Top features by gain: `dg_5m` (`580`), `t_excess` (`562`), `g_range_10m` (`310`), `g_change_2m` (`269`), `dg_10m` (`245`), `kc` (`245`) — directly capturing thermal headroom (a cool module emerging from a deep cloud shadow has far more rise left than an already hot module in a steady-sun wind lull).

| True cause (`n`) | Model | **MAE °C (95% CI)** | Paired ΔMAE vs `val med` (95% CI) | Paired ΔMAE vs `Lin L1` (95% CI) | **Approx. 80% PI coverage (95% CI)** | **Approx. 80% PI width (°C)** | Spearman $\rho$ | Med. true / pred (°C) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`all` (`542`)** | **`Size-GBT` (approx. cause-PI)** | **3.34** (2.96–3.78) | **−0.42 (−0.58 to −0.26)** | **−0.29 (−0.42 to −0.16)** | **72.0%** (67.6–76.1%) | **9.19** | **0.473** | 3.45 / 3.74 |
| `all` (`542`) | `Linear rise_2m (L1)` | 3.63 (3.20–4.11) | — | — | 79.3% (75.7–82.8%) | 9.77 | 0.185 | 3.45 / 2.48 |
| `all` (`542`) | `val median (2.57 °C)` | 3.76 (3.33–4.24) | — | — | 78.4% (74.8–81.7%) | 10.27 | — | 3.45 / 2.57 |
| **`non_irr` (`80`)** | **`Size-GBT` (approx. cause-PI)** | **2.22** (1.52–3.25) | **−0.42 (−0.69 to −0.15)** | **−0.40 (−0.65 to −0.16)** | **76.3%** (67.1–84.1%) | **3.01** | **0.397** | 1.58 / 1.25 |
| `non_irr` (`80`) | `Linear rise_2m (L1)` | 2.62 (1.84–3.80) | — | — | 90.0% (82.1–96.1%) | 9.25 | −0.200 | 1.58 / 1.89 |
| `non_irr` (`80`) | `val median (2.57 °C)` | 2.65 (1.93–3.72) | — | — | 76.3% (66.7–85.9%) | 10.27 | — | 1.58 / 2.57 |
| **`irradiance` (`384`)** | **`Size-GBT` (approx. cause-PI)** | **2.91** (2.63–3.20) | **−0.28 (−0.48 to −0.07)** | −0.08 (−0.23 to +0.09) | **74.5%** (69.5–79.5%) | **9.19** | **0.365** | 3.63 / 4.19 |
| `irradiance` (`384`) | `Linear rise_2m (L1)` | 2.98 (2.69–3.30) | — | — | 81.3% (77.6–85.0%) | 9.77 | 0.249 | 3.63 / 2.76 |
| `irradiance` (`384`) | `val median (2.57 °C)` | 3.19 (2.87–3.53) | — | — | 83.1% (79.1–86.9%) | 10.27 | — | 3.63 / 2.57 |
| **`mixed` (`78`)** | **`Size-GBT` (approx. cause-PI)** | **6.62** (5.06–8.28) | **−1.09 (−1.50 to −0.67)** | **−1.22 (−1.70 to −0.75)** | **55.1%** (44.3–66.7%) | **10.41** | **0.613** | 6.39 / 4.33 |
| `mixed` (`78`) | `Linear rise_2m (L1)` | 7.84 (5.98–9.75) | — | — | 59.0% (48.2–70.1%) | 9.23 | 0.209 | 6.39 / 1.88 |
| `mixed` (`78`) | `val median (2.57 °C)` | 7.71 (5.93–9.56) | — | — | 57.7% (47.0–68.8%) | 10.27 | — | 6.39 / 2.57 |

*(Notes: Global-conformal approximate 80% PIs gave `69.2%` overall / `91.3%` over-coverage on wind lulls at `7.07 °C` width vs `76.3%` at `3.01 °C` for cause-conformal approximate PIs — showing `Cause-GBT` sharpens uncertainty intervals by `2.3–3.4×` on wind lulls. OLS sensitivity on `rise_2m` gave `3.58 °C` overall MAE and `3.18 °C` on wind lulls. On the `10` test false alarms, `Size-GBT` predicted a lower median remaining rise of `2.65 °C` vs `3.74 °C` on true spikes.)*

### 3.2 Minutes Until Peak (`time_to_peak_min`, min) — Negative Result (Excluded from Firmware)

> **Negative result:** `Time-GBT` is practically **no better than the validation median; the controller uses fixed short spray pulses instead**, and `Time-GBT` has been removed from the ESP32 firmware build. Its full training and held-out test evaluation are retained below for transparency.

`Time-GBT` selected `30` depth-3 L1 trees (`val` OOF MAE `7.10 min`). Top features by gain: `t_excess` (`610`), `kc` (`213`), `g_drop_10m` (`169`), `rise_5m` (`168`), `rise_10m` (`159`).

| True cause (`n`) | Model | **MAE min (95% CI)** | Paired ΔMAE vs `val med` (95% CI) | Paired ΔMAE vs `Lin L1` (95% CI) | **Approx. 80% PI coverage (95% CI)** | **Approx. 80% PI width (min)** | Spearman $\rho$ | Med. true / pred (min) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`all` (`542`)** | **`Time-GBT` (approx. cause-PI)** | **9.21** (8.07–10.56) | **−0.31 (−0.56 to −0.07)** | **−0.34 (−0.59 to −0.10)** | **75.1%** (71.1–78.9%) | **18.2** | 0.280 | 8.0 / 8.2 |
| `all` (`542`) | `Linear rise_2m (L1)` | 9.54 (8.31–11.02) | — | — | 76.6% (72.9–80.0%) | 21.1 | −0.093 | 8.0 / 6.9 |
| `all` (`542`) | `val median (7.0 min)` | 9.51 (8.30–10.99) | — | — | 79.9% (75.7–83.6%) | 21.0 | — | 8.0 / 7.0 |
| **`non_irr` (`80`)** | **`Time-GBT` (approx. cause-PI)** | **9.73** (6.65–14.29) | **−1.07 (−1.76 to −0.40)** | **−1.09 (−1.79 to −0.45)** | **78.8%** (68.8–87.0%) | **13.5** | **0.520** | 5.5 / 5.1 |
| `non_irr` (`80`) | `Linear rise_2m (L1)` | 10.82 (7.50–15.78) | — | — | 70.0% (57.9–80.4%) | 21.1 | −0.255 | 5.5 / 6.8 |
| `non_irr` (`80`) | `val median (7.0 min)` | 10.80 (7.52–15.72) | — | — | 71.3% (60.0–80.9%) | 21.0 | — | 5.5 / 7.0 |
| **`irradiance` (`384`)** | **`Time-GBT` (approx. cause-PI)** | **6.70** (6.00–7.46) | **+0.21 (−0.03 to +0.44)** *(worse)* | **+0.19 (−0.04 to +0.41)** *(worse)* | **76.8%** (72.6–80.8%) | **18.2** | **0.116** | 8.0 / 8.4 |
| `irradiance` (`384`) | `Linear rise_2m (L1)` | 6.50 (5.79–7.30) | — | — | 83.3% (79.6–86.8%) | 21.1 | −0.042 | 8.0 / 7.0 |
| `irradiance` (`384`) | `val median (7.0 min)` | **6.48** (5.76–7.29) | — | — | 87.8% (84.2–90.8%) | 21.0 | — | 8.0 / 7.0 |
| **`mixed` (`78`)** | **`Time-GBT` (approx. cause-PI)** | **21.03** (15.67–27.20) | **−2.08 (−2.95 to −1.20)** | **−2.17 (−3.09 to −1.26)** | **62.8%** (50.6–74.4%) | **38.9** | 0.298 | 19.0 / 10.0 |
| `mixed` (`78`) | `Linear rise_2m (L1)` | 23.20 (17.45–29.67) | — | — | 50.0% (37.3–63.2%) | 21.1 | 0.065 | 19.0 / 6.8 |
| `mixed` (`78`) | `val median (7.0 min)` | 23.10 (17.37–29.57) | — | — | 50.0% (37.3–63.2%) | 21.0 | — | 19.0 / 7.0 |

### 3.3 Approximate 80% Prediction Intervals and Seasonal Under-Coverage

Although the pre-registered split-conformal intervals target `80%` coverage on `val`, they systematically **under-cover on the held-out `test` split**: for `Size-GBT`, empirical coverage is **`72.0%` (`~72%`) overall** (`95% CI: 67.6–76.1%`, strictly below `80%`), **`76.3%` (`~76%`) on wind-lull**, **`74.5%` on irradiance**, and **`55.1%` (`~55%`) on `mixed`** spikes (with a parallel pattern for `Time-GBT`: `75.1%` overall, `78.8%` wind-lull, `76.8%` irradiance, `62.8%` mixed). This shortfall is likely driven by the **seasonal shift from the spring/early-summer validation months (`Feb 1 – Jul 16`) to the late-summer/autumn/winter test months (`Jul 17 – Dec 31`)**: test alarms experience larger remaining temperature climbs than validation alarms (median `3.45 °C` vs `2.57 °C` overall, and `6.39 °C` / `19.0 min` on autumn `mixed` climbs), breaking the exchangeability assumption required for exact finite-sample conformal coverage. Because fixed validation-calibrated residual quantiles cannot guarantee exact `80%` coverage across seasons, **all 80% prediction intervals in this report and in the firmware header are labeled "approximate"** and should be treated as coarse uncertainty bounds rather than exact coverage guarantees until recalibrated over a full multi-season dataset or updated with online adaptive conformal quantiles.

![MAE and approximate 80% prediction interval coverage/width split by cause for remaining rise and time to peak (real data, Sandia 2020)](cause_size_sandia/fig2_size_and_duration_by_cause.png)  
*Figure 2 — real data, Sandia 2020: Held-out test MAE with 95% CIs (left column) and approximate 80% prediction interval coverage with median GBT interval widths `w` (right column) split by true cause for remaining rise (top) and minutes until peak (bottom). Cause-conformal approximate 80% intervals shrink wind-lull size uncertainty to `3.0 °C` (`76.3%` coverage), but systematically under-cover on test (`72.0%` overall, `55.1%` on autumn `mixed` spikes) due to the seasonal shift from `val` to `test` months.*

---

## 4. What a Spray Controller Could — and Should NOT — Do With These Predictions

Following §9.6, we translate the held-out test evidence honestly into concrete controller design guidance:

| Controller decision | Supported by Sandia 2020 evidence? | Evidence-backed rule & water-saving rationale |
|---|---|---|
| **1. Separate wind-lull vs cloud-edge alarms without a wind sensor** | **YES (strong)** — `Cause-GBT`: `95.6%` binary acc., `0.784` bal. acc.; `g_rise_10m` rule alone: `95.2%` binary acc., `0.742` bal. acc. | Both `Cause-GBT` and the 1-feature `g_rise_10m ≤ 30 W/m²` rule cleanly separate steady-sun wind lulls (modest `1.6 °C` median remaining rise, shorter duration) from irradiance-involved spikes (`0` wind-lull → irradiance swaps in both). Use the zero-flash `g_rise_10m` rule if only a binary wind-lull flag is needed; use `Cause-GBT` (`+4.1 pp` bal. acc., `+9.6 pp` overall acc.) when distinguishing pure `irradiance` from `mixed` climbs matters. |
| **2. Coarse 2- or 3-tier spray dosing (`skip/light` vs `standard` vs `heavy`)** | **YES (coarse tiers only)** — `Size-GBT` $\rho = 0.473$, `2.22 °C` wind-lull MAE, `3.01 °C` wind-lull approx. 80% PI width, lower scores on false alarms (`2.65` vs `3.74 °C`) | Use `(predicted_cause, size_pred_gbt)` for coarse dosing: e.g., **light pulse** when `cause == non_irradiance` and `rem_hat < 2.0 °C` (saving water on brief wind lulls and suppressing weak false alarms), **standard pulse** for `2.0–5.0 °C`, and **stronger pulse / earlier second check** when `rem_hat >= 5.0 °C` (large cloud recovery or mixed climb). Do **not** assume sub-degree accuracy (`MAE = 2.9–3.3 °C` on irradiance) or exact 80% PI coverage (intervals are approximate, §3.3). |
| **3. Open-loop variable spray duration scheduled from `Time-GBT`** | **NO — NEGATIVE RESULT (removed from firmware)** — practically no better than the validation median (`9.21` vs `9.51 min`, `−3.2%`), **worse than median on irradiance (`6.70` vs `6.48 min`)**, `18.2 min` approx. 80% PI width | Because future cloud return and wind-gust arrival cannot be observed at alarm time, `Time-GBT` cannot reliably schedule a 5-min vs 20-min open-loop spray. **Controller uses fixed short closed-loop spray pulses** (e.g., `CTRL_SPRAY_S` in `firmware/logger`) and re-evaluates module temperature afterward. `Time-GBT` has been removed from the firmware build (saving `10,524 B` of flash). |

---

## 5. Combined C Export, ESP32 Logger Fit (3 Deployed Models), and PC-vs-C Parity (Compile-Only, No Flashing)

The three deployed models (`NASIM-GBT` + `Cause-GBT` + `Size-GBT`) plus the 6 Size-GBT approximate 80% split-conformal PI constants were exported via `m2cgen 0.10.0` into `out/cause_size_sandia/export_c/esp32_inc/` (`Time-GBT`, its bridge hook, and its PI constants are excluded from `esp32_inc/` and from the ESP32 sketch; tracked `export/c/generated/*` and `firmware/logger/*` remain untouched) and wired live into an isolated copy of `firmware/logger` inside `ctrlAlarm()` so Xtensa `--gc-sections` could not strip a single byte.

### 5.1 Model Structure & Live ESP32 Xtensa Footprint (`esp32:esp32:esp32wrover`, `esp32:esp32@3.3.8`)

| Component | Trees / Splits / Leaves | C source (B) | x86-64 `-Os` `double` / `float` (B) | **ESP32 Xtensa `.text` (B)** | **Xtensa `.data` / `.bss` (B)** |
|---|---:|---:|---:|---:|---:|
| `NASIM-GBT` detector (`nasim_model.c.o`) | 50 / 678 / 728 | 99,635 | 29,340 / 23,820 | **38,137** | **0 / 0** |
| `Cause-GBT` (`nasim_cause_model.c.o`) | 75 / 489 / 564 | 68,264 | 21,452 / 17,180 | **25,807** | **0 / 0** |
| `Size-GBT` (`nasim_size_model.c.o`) | 30 / 188 / 218 | 26,199 | 8,476 / 6,748 | **10,663** | **0 / 0** |
| Feature bridge + 6 Size PI constants (`bridge.c.o`) | — | 705 *(header)* | — | **804** | **0 / 0** |
| **`Time-GBT` *(negative result — excluded from firmware)*** | *(30 / 201 / 231)* | *(PC-only: 27,641)* | *(8,780 / 7,084)* | **0 *(removed)*** | **0 / 0** |
| **All 3 deployed ML models + bridge combined** | **155 / 1,355 / 1,510** | **194,803** | **59,268 / 47,748** | **75,411 (73.6 KiB)** | **0 / 0** |
| **Full `firmware/logger` sketch (compile-only)** | — | — | — | **596,218 B (`45%` of 1,310,720 B)** | **36,032 B RAM (`10%`, `+0 B`)** |

- **Compiler warnings (`--warnings all`, project files):** **`0` own warnings** (`714,502 B` = `55%` app flash and `291,648 B` = `90%` static DRAM remain free). Removing `Time-GBT` trimmed **`10,524 B`** of flash relative to the 4-model prototype (`606,742 B → 596,218 B`, `46% → 45%`).

### 5.2 End-to-End 1-Minute PC-vs-C Parity Across All `120,947` Held-Out Test Rows (`911` Alarms)

| C Precision (`gcc 16.2.0 -O2`) | Valid rows | Max diff across all 18 features | Detector `max |Δp|` / mismatches | **`Cause-GBT` `max |Δp|` / class flips** | **`Size-GBT` `max |Δ°C|` (point / PI)** | *`Time-GBT` PC-only `max |Δm|` (point / PI)* |
|---|---:|---:|---:|---:|---:|---:|
| **`double`** | 119,226 | **`0.0`** *(all 18)* | `1.11e-16` / **0** | **`0.0` / 0** | **`0.0` / `0.0`** | *`0.0` / `0.0`* |
| **`float`** *(ESP32 FPU)* | 119,226 | `2.19e-3` (`cusum_S`) | `1.76e-07` / **0** | **`1.58e-07` / 0** | **`1.38e-06` / `1.63e-06`** | *`4.58e-06` / `5.89e-06`* |

![Predicted vs observed remaining rise, time to peak, and combined ESP32 flash footprint (real data, Sandia 2020)](cause_size_sandia/fig3_predicted_vs_actual_and_esp32.png)  
*Figure 3 — real data, Sandia 2020: Held-out test scatter of predicted vs observed remaining rise (`Size-GBT`, left, $\rho = 0.473$) and minutes until peak (`Time-GBT`, center, $\rho = 0.280$, negative result excluded from firmware), plus the exact ESP32-WROVER Xtensa flash footprint of the three deployed models compiled live into `firmware/logger` (right: `582 / 1,280 KiB = 45%`, `596,218 B`, `0 B` extra static RAM).*

---

## 6. Limitations

1. **Same site (`val` and `test` both at Sandia PSEL):** Models were trained on Feb–Jul 2020 and tested on Jul–Dec 2020 at the same array. As [docs/TRANSFER_SANDIA.md](TRANSFER_SANDIA.md) proved for the detector, site-trained GBTs cannot be assumed to transfer zero-shot to another site without local field training data.
2. **Albuquerque is not Makkah; Panasonic HIT rack is not a 100 W mono c-Si stand:** Albuquerque (`35.05° N`, `1660 m`, `35°` tilt, semi-arid with spring winds and July monsoon) and its utility-scale `325 W` Panasonic HIT multi-row rack differ substantially from Makkah (`21.42° N`, `277 m`, `20°` tilt, hot-dry desert) and a single `100 W` mono c-Si module on a rooftop stand.
3. **1-minute averages vs 10-second sampling:** One-minute averaging quantizes `time_to_peak_min` to 1-min increments and smooths sub-minute cloud ramps (`dg_2m`, `g_range_10m`). At 10-second resolution in Makkah, alarm-time `dG/dt` and early thermal acceleration (`accel_2m_5m`) will resolve faster transients, though the physical lag of `~6 min` still favors 10-min POA history (`g_rise_10m`).
4. **Seasonal shift causes approximate 80% PI under-coverage on `test`:** Held-out `test` spikes (`Jul 17 – Dec 31`) had larger remaining temperature rises than `val` spikes (`Feb 1 – Jul 16`; overall median `3.45 °C` vs `2.57 °C`, and `6.39 °C` / `19.0 min` on autumn `mixed` climbs), causing `Size-GBT`'s split-conformal intervals to under-cover across the board (`72.0%` overall, `76.3%` wind-lull, `74.5%` irradiance, `55.1%` mixed; §3.3). Accordingly, all 80% intervals are labeled **"approximate"**; multi-year training data or online adaptive conformal updates are needed for calibrated multi-season coverage.
5. **Offline cause labels have a small edge case:** As documented in [docs/TRANSFER_SANDIA.md](TRANSFER_SANDIA.md) §2.2, `4.5%` of `non_irradiance` spikes are long morning climbs with rising POA; labels were kept frozen to match the pre-registered labeller.
6. **Irreducible physical horizon limit on peak duration:** Even with perfect sensors, an alarm-time model without sky cameras or wind forecasts cannot know when a cloud will return or a wind lull will break 15 minutes later — setting a hard physical floor on `time_to_peak_min` predictability.

---

## 7. Reproducibility

With `tmod_sample_data.nc` (DOI `10.21948/2204673`) in `data/external/sandia/` and frozen Step 2 detector artifacts from `python -m analysis.sandia_real_train --stage train`:

```bash
python -m analysis.sandia_cause_size --stage cause    # Step 2: Cause-GBT + dG/dt & g_rise_10m baselines -> out/cause_size_sandia/
python -m analysis.sandia_cause_size --stage reg      # Step 3: Size-GBT, Time-GBT + baselines + approx. 80% PIs
python -m analysis.sandia_cause_size_export           # Step 4: 3-model firmware C export, PC-vs-C parity & ESP32 compile check
python -m analysis.sandia_cause_size_figures          # Step 5: 300 dpi figures ("real data, Sandia 2020") -> docs/cause_size_sandia/
```
