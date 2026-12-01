# Real-Data Training Benchmark — Sandia PSEL 2020

**Date:** `2026-12-01`  
**Branch:** `nasim-real-train` (created from `transfer-sandia` commit `0cbd541`)  
**Pre-registration:** Frozen prior to training any model in [docs/PREREGISTRATION.md](PREREGISTRATION.md) §8 (commit `96000a1`).  
**Data status:** All models, tables, parity checks, and figures below use **real outdoor PV field measurements (Sandia National Laboratories PSEL, Albuquerque, NM, calendar year 2020; DOI `10.21948/2204673`)**. Raw data remain local and uncommitted under `data/external/sandia/`. No hardware was flashed.

---

## Executive Summary & Fair Verdict

This study asks a single fair question following the negative zero-shot synthetic transfer result in [docs/TRANSFER_SANDIA.md](TRANSFER_SANDIA.md): **when trained on real outdoor data using the exact same 10 causal features, the exact same ESP32-sized 50-tree GBT limits, and an equal tuning budget for every baseline, does `NASIM-GBT` beat zero-training increment `CUSUM` on unseen months?**

- **Primary pre-registered verdict (`0.20 FA/day` budget, §8.5): YES — real-trained `NASIM-GBT` decisively beats `CUSUM`, including on wind-lull (`non_irradiance`) spikes.**
  - On the strictly held-out test split (`2020-07-17` to `2020-12-31`, `168` days, `591` valid spikes: **`103` `non_irradiance`**, `395` `irradiance`, `93` `mixed`), frozen `val`-tuned **`NASIM-GBT (p ≥ 0.81, persist = 2)`** achieves **`0.777` non-irradiance (wind-lull) recall** (`95% CI: 0.670–0.863`, `80 / 103`) vs **`0.641`** (`0.541–0.732`, `66 / 103`) for **`CUSUM (0.22 °C/min, h = 1.5 °C)`** — a paired day-bootstrap gain of **`+13.6 pp` (`95% CI: +4.5 to +22.6 pp`)**.
  - Overall recall is **`0.917`** vs **`0.843`** (paired **`+7.4 pp`**, `95% CI: +4.6 to +10.5 pp`), irradiance recall is **`0.972`** vs **`0.924`** (`+4.8 pp`, `+2.5 to +7.4 pp`), F1 is **`0.948`** vs **`0.905`** (`+4.4 pp`, `+2.5 to +6.3 pp`), and median lead time before the 3 °C crossing is **`+1.0 min`** vs **`0.0 min`**, all achieved at **slightly fewer false alarms** (`0.060` vs `0.071 FA/day`, `10` vs `12` FPs; paired `ΔFA = −0.012`, `95% CI: −0.071 to +0.042`).
  - Under even stricter false-alarm budgets, `NASIM-GBT`'s wind-lull advantage widens dramatically: **`+30.1 pp`** (`+19.6 to +40.9 pp`) at `0.10 FA/day` (`0.650` vs `0.350`) and **`+45.6 pp`** (`+34.3 to +56.0 pp`) at `0.05 FA/day` (`0.563` vs `0.107`).
- **High-recall regime (`0.50` and `1.00 FA/day` budgets): NO — `CUSUM` catches up and ties (slightly edging `NASIM-GBT` on wind lulls).**
  - At `val ≤ 0.50 FA/day`, `CUSUM (0.18, 1.4)` achieves **`0.932` wind-lull recall** (`0.966` all, `0.292 FA/day`, `F1 = 0.943`, `+1.0 min` lead) vs `NASIM-GBT (p ≥ 0.69)` **`0.913` wind-lull recall** (`0.961` all, `0.232 FA/day`, `F1 = 0.948`, `+1.0 min` lead). Paired `NASIM − CUSUM` 95% CIs cross zero (`−1.9 pp [−7.2, +3.4] pp` wind-lull; `−0.5 pp [−2.3, +1.3] pp` all). At `1.00 FA/day`, `CUSUM (0.20, 1.0)` reaches **`1.000`** (`103 / 103`) wind-lull recall vs `0.971` for `NASIM-GBT`.
- **Important comparison with `Threshold`:** At `val ≤ 0.20 FA/day`, plain `Threshold (3.1 °C)` reaches `0.816` wind-lull recall (`0.095 FA/day`, `16` FPs), modestly above `NASIM-GBT`'s `0.777` (at `0.060 FA/day`) on slow wind-lull rises — **only because `rise_10m` directly mirrors the 10-min spike definition late in the event (`−1.0 min` median lead, `9.0 min` delay vs `NASIM-GBT`'s `+1.0 min` lead, `5.0 min` delay)** while trailing `NASIM-GBT` by `11.4 pp` on irradiance spikes (`0.858` vs `0.972`).
- **Zero-shot gap closed & ESP32 deployment verified:** Real-data training rescues `NASIM-GBT` from its zero-shot collapse (`0.165 → 0.777` wind-lull recall at `val ≤ 0.20` / `0.903` at `test FA = 0.190`). The exported `50`-tree C model (`678` splits, `728` leaves, `99,678` B source) compiles cleanly into `firmware/logger` for `esp32wrover` with **`0` own warnings** (`559,854` B flash = `42%`, `36,032` B RAM = `10%`, `38,137` B Xtensa `nasim_model.c.o`) and achieves **`0` alarm mismatches across all `120,947` held-out test samples** in **both `double` (`max |dp| = 1.11 × 10⁻¹⁶`) and `float` (`max |dp| = 1.76 × 10⁻⁷`)**.

---

## 1. Frozen Protocol and Equal Tuning Effort (§8)

To guarantee a fair comparison with zero test-set leakage, the entire pipeline was separated into two sequential commits (`2885f6c` for `val`-only training/tuning, `d95d1cd` for one-shot `test` evaluation):

1. **Exact chronological split and exclusions:** January 2020 excluded (inverter off 15 Jan, RTD logging gap 20–30 Jan); daytime `06:00–18:00` MST (`12.0 h/day`); valid spikes $\ge 3.0\ ^\circ\text{C}$ within 10 min with onset $\cos\theta_z \ge 0.20$.
   - **`val` (training & tuning only):** `2020-02-01` – `2020-07-16` (`167` local days, `1,114` valid spikes: **`294` `non_irradiance`**, `677` `irradiance`, `143` `mixed`).
   - **`test` (strictly untouched until Step 3, evaluated once):** `2020-07-17` – `2020-12-31` (`168` local days, `591` valid spikes: **`103` `non_irradiance`**, `395` `irradiance`, `93` `mixed`).
2. **Same 10 features, no wind input, no new features:** `rise_2m`, `rise_5m`, `rise_10m`, `g_change_2m`, `g_range_10m`, `kc`, `cos_zenith`, `excess_per_g`, `cusum_d`, `cusum_S` at 1-minute resolution (`analysis/sandia_transfer.py:build_features_1min`). Internal Makkah thermal constants inside `cusum_d` / `cusum_S` were NOT refitted.
3. **Exact ESP32 LightGBM limits (`config.py`):** `n_estimators = 50`, `max_depth = 4`, `num_leaves = 15`, `learning_rate = 0.1`, `min_child_samples = 50`, `deterministic = True`, `seed = 0`.
4. **Leak-free 5-fold blocked whole-day OOF CV inside `val` (`33–34` contiguous days per fold):** `NASIM-GBT` swept `weighting ∈ {"sqrt", "none"}` × `persist ∈ {1, 2}` × `106` probability thresholds (`424` OOF operating points). All baselines received equal dense tuning on the exact same `167` `val` days: **`CUSUM` (`460` settings: `20` $\kappa \times 23$ $h$)**, **`Short-window slope` (`93` settings)**, **`Threshold` (`71` settings)**, and **`dG/dt` (`24` settings)**.

### 1.1 `val`-Only OOF Selection of `NASIM-GBT` Variant

| Variant (`weighting`, `persist`) | `val` OOF setting (`≤ 0.20`) | `val` OOF FA/day | `val` OOF Recall (all) | `val` OOF Recall (`non_irr`) | `val` OOF Recall (`irr`) | `val` OOF Lead (min) | `val` OOF Recall @ `0.50` (`non_irr`) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `sqrt`, `persist = 1` | `p ≥ 0.94` | 0.186 | 0.933 | 0.854 | 0.982 | +1.0 | 0.983 (0.976) |
| `sqrt`, `persist = 2` | `p ≥ 0.90` | 0.150 | 0.937 | 0.844 | 0.985 | 0.0 | 0.979 (0.952) |
| `none`, `persist = 1` | `p ≥ 0.90` | 0.144 | 0.919 | 0.827 | 0.979 | +1.0 | 0.983 (0.973) |
| **`none`, `persist = 2` *(selected)*** | **`p ≥ 0.81`** | **0.198** | **0.942** | **0.854** | **0.984** | **+1.0** | **0.978 (0.952)** |

Following §8.3, `(weighting = "none", persist = 2)` was frozen from `val` OOF, one final 50-tree `NASIM-GBT` was fit on all `167` `val` days, and all probability thresholds were frozen from the leak-free `val` OOF predictions (preventing in-sample threshold optimism).

---

## 2. Held-Out Test Results (`2020-07-17` – `2020-12-31`, `n = 591` Spikes)

### 2.1 Non-Irradiance (Wind-Lull) Highlight — Primary Decision Metric

Because `dG/dt` and irradiance-heavy rules can easily flag cloud-edge spikes (`67%` of test events) while remaining blind to wind-lull spikes (`n = 103` in `test`, `95%` accompanied by a wind drop), our primary focus is **non-irradiance (wind-lull) recall at matched false-alarm budgets**, evaluated via paired whole-day bootstrap (`n = 2000`, `seed = 0`) against equally tuned `CUSUM`:

| `val` FA budget | **`NASIM-GBT` `non_irr` recall (95% CI)** | **`CUSUM` `non_irr` recall (95% CI)** | **Paired `NASIM − CUSUM` `non_irr` (95% CI)** | `NASIM` vs `CUSUM` `test` FA/day | Paired `ΔFA/day` (95% CI) | `Threshold` `non_irr` recall (`test` FA/d, lead) |
|---:|---:|---:|---:|---:|---:|---:|
| `0.05` | **0.563** (0.455–0.663) | 0.107 (0.049–0.171) | **+45.6 pp** (+34.3 to +56.0) | 0.030 vs 0.048 | −0.018 (−0.065 to +0.024) | *none ≤ 0.05* |
| `0.10` | **0.650** (0.546–0.743) | 0.350 (0.261–0.440) | **+30.1 pp** (+19.6 to +40.9) | 0.030 vs 0.060 | −0.030 (−0.078 to +0.018) | 0.282 (0.060, −2.0 m) |
| **`0.20` *(primary)*** | **0.777** (0.670–0.863) | **0.641** (0.541–0.732) | **+13.6 pp (+4.5 to +22.6)** | **0.060 vs 0.071** | **−0.012 (−0.071 to +0.042)** | **0.816 (0.095, −1.0 m)** |
| **`0.50`** | **0.913** (0.854–0.963) | **0.932** (0.880–0.977) | **−1.9 pp (−7.2 to +3.4)** *(tie)* | **0.232 vs 0.292** | **−0.060 (−0.161 to +0.042)** | 0.951 (0.333, 0.0 m) |
| `1.00` | 0.971 (0.932–1.000) | **1.000** (1.000–1.000) | −2.9 pp (−6.8 to 0.0) | 0.566 vs 0.643 | −0.077 (−0.226 to +0.077) | 0.971 (0.786, 0.0 m) |

*Key takeaway on wind-lull spikes:* Real-trained `NASIM-GBT` exhibits a **regime split** relative to increment `CUSUM`:
1. **Strict low-FA regime (`val ≤ 0.05–0.20 FA/day`, realized `test ≤ 0.10 FA/day`):** `NASIM-GBT` significantly outperforms `CUSUM` on wind-lull spikes (`+13.6 pp` to `+45.6 pp`, every paired 95% CI strictly above 0) with lower or equal false alarms. Why? To keep `val FA/day ≤ 0.20`, `CUSUM` must raise its drift allowance to `κ = 0.22 °C/min` (`h = 1.5 °C`), which clips slower wind-lull ramps (`median max rate 0.70 °C/min`), whereas `NASIM-GBT` uses joint 2-min and 5-min rise structure (`rise_5m`, `rise_2m`) plus solar/irradiance context (`cos_zenith`, `g_change_2m`, `g_range_10m`) to distinguish genuine wind-lull heating from background fluctuations without raising a single global drift floor.
2. **Moderate/high-FA regime (`val ≥ 0.50 FA/day`, realized `test ≥ 0.23 FA/day`):** Once `CUSUM` relaxes its drift to `κ = 0.18 °C/min, h = 1.4 °C`, its simple cumulative temperature-rise integral catches `93.2%` of wind-lull spikes (and `100%` at `1.0 FA/day`), statistically tying `NASIM-GBT` (`91.3%`) with zero training required.
3. **Cause-targeted selection invariance:** Maximizing `val` `non_irradiance` recall directly (`test_matched_non_irradiance.csv`) selects the **exact same operating points** for all five detectors at `0.20`, `0.50`, and `1.00 FA/day` as overall selection; at `0.05` and `0.10 FA/day`, `NASIM-GBT` still leads `CUSUM` on wind lulls by `+41.7 pp` (`+29.7 to +52.0 pp`) and `+31.1 pp` (`+21.1 to +41.0 pp`).

### 2.2 Full Held-Out Test Comparison Across All Detectors and Causes

Primary general-purpose selector (each detector's highest-recall setting under `val FA/day ≤ budget`, frozen on `val`, scored once on `test` with 95% day-bootstrap CIs):

| `val` budget | Detector | Frozen `val` setting | `test` FA/d (95% CI) | `FP` | **`non_irr` rec (95% CI)** | `irr` rec (95% CI) | `mixed` rec | **All rec (95% CI)** | `F1` (95% CI) | Lead min (`non_irr` / all) | Delay min |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `0.10` | **`NASIM-GBT`** | **`p ≥ 0.87`** | **0.030** (0.006–0.060) | **5** | **0.650** (0.546–0.743) | **0.944** (0.918–0.967) | **0.699** | **0.854** (0.818–0.887) | **0.917** (0.895–0.937) | 0.0 / 0.0 | 6.0 |
| `0.10` | `CUSUM` | `(0.22, 2.0)` | 0.060 (0.024–0.101) | 10 | 0.350 (0.261–0.440) | 0.813 (0.768–0.853) | 0.570 | 0.694 (0.642–0.742) | 0.811 (0.776–0.842) | −2.0 / 0.0 | 6.0 |
| `0.10` | `Threshold (tuned)` | `3.85 °C` | 0.060 (0.024–0.107) | 10 | 0.282 (0.189–0.371) | 0.711 (0.660–0.754) | 0.495 | 0.602 (0.553–0.648) | 0.744 (0.705–0.778) | −3.0 / −2.0 | 9.0 |
| `0.10` | `Short-window slope` | `1.625 °C` | 0.042 (0.012–0.071) | 7 | 0.233 (0.146–0.318) | 0.701 (0.644–0.754) | 0.376 | 0.569 (0.511–0.621) | 0.719 (0.670–0.760) | +1.0 / +1.0 | 4.0 |
| `0.10` | `dG/dt` | *none ≤ 0.10* | — | — | — | — | — | — | — | — | — |
| **`0.20`** | **`NASIM-GBT`** | **`p ≥ 0.81`** | **0.060** (0.024–0.101) | **10** | **0.777** (0.670–0.863) | **0.972** (0.954–0.988) | **0.839** | **0.917** (0.887–0.943) | **0.948** (0.930–0.963) | **0.0 / +1.0** | **5.0** |
| **`0.20`** | **`CUSUM`** | **`(0.22, 1.5)`** | **0.071** (0.030–0.119) | **12** | **0.641** (0.541–0.732) | **0.924** (0.892–0.953) | **0.720** | **0.843** (0.803–0.877) | **0.905** (0.881–0.925) | **0.0 / 0.0** | **6.0** |
| `0.20` | `Threshold (tuned)` | `3.10 °C` | 0.095 (0.048–0.155) | 16 | 0.816 (0.746–0.883) | 0.858 (0.822–0.895) | 0.903 | 0.858 (0.829–0.887) | 0.910 (0.892–0.929) | −1.0 / −1.0 | 9.0 |
| `0.20` | `Short-window slope` | `1.50 °C` | 0.089 (0.042–0.143) | 15 | 0.340 (0.246–0.436) | 0.762 (0.714–0.808) | 0.409 | 0.633 (0.579–0.683) | 0.763 (0.721–0.799) | +1.0 / +1.0 | 4.0 |
| `0.20` | `dG/dt` | `525 W/m²` | 0.119 (0.065–0.179) | 20 | 0.019 (0.000–0.053) | 0.175 (0.116–0.234) | 0.043 | 0.127 (0.083–0.173) | 0.219 (0.150–0.287) | −28.5 / +1.0 | 1.0 |
| **`0.50`** | **`CUSUM`** | **`(0.18, 1.4)`** | **0.292** (0.202–0.381) | **49** | **0.932** (0.880–0.977) | **0.972** (0.955–0.988) | **0.978** | **0.966** (0.951–0.979) | **0.943** (0.928–0.956) | **+1.0 / +1.0** | **6.0** |
| **`0.50`** | **`NASIM-GBT`** | **`p ≥ 0.69`** | **0.232** (0.155–0.321) | **39** | **0.913** (0.854–0.963) | **0.982** (0.968–0.994) | **0.925** | **0.961** (0.943–0.978) | **0.948** (0.933–0.962) | **+0.5 / +1.0** | **5.0** |
| `0.50` | `Threshold (tuned)` | `2.65 °C` | 0.333 (0.238–0.429) | 56 | 0.951 (0.911–0.988) | 0.899 (0.864–0.933) | 1.000 | 0.924 (0.898–0.949) | 0.915 (0.896–0.934) | 0.0 / 0.0 | 8.0 |
| `0.50` | `Short-window slope` | `1.325 °C` | 0.250 (0.178–0.327) | 42 | 0.495 (0.397–0.589) | 0.861 (0.821–0.896) | 0.484 | 0.738 (0.691–0.781) | 0.816 (0.782–0.846) | +1.0 / +1.0 | 4.0 |
| `0.50` | `dG/dt` | `400 W/m²` | 0.256 (0.167–0.357) | 43 | 0.019 (0.000–0.053) | 0.352 (0.281–0.420) | 0.118 | 0.257 (0.200–0.312) | 0.387 (0.316–0.450) | −28.5 / +2.0 | 2.0 |
| `1.00` | `CUSUM` | `(0.20, 1.0)` | 0.643 (0.500–0.780) | 108 | **1.000** (1.000–1.000) | 0.990 (0.977–1.000) | 1.000 | **0.993** (0.984–1.000) | 0.913 (0.894–0.931) | +2.0 / +1.0 | 5.0 |
| `1.00` | `NASIM-GBT` | `p ≥ 0.55` | 0.566 (0.446–0.691) | 95 | 0.971 (0.932–1.000) | **1.000** (1.000–1.000) | 0.968 | 0.990 (0.981–0.997) | **0.921** (0.905–0.935) | +1.0 / +2.0 | 5.0 |
| `1.00` | `Threshold (tuned)` | `2.35 °C` | 0.786 (0.643–0.929) | 132 | 0.971 (0.937–1.000) | 0.909 (0.878–0.941) | 1.000 | 0.934 (0.911–0.957) | 0.866 (0.843–0.886) | +1.0 / 0.0 | 7.0 |

### 2.3 Best Validation-F1 Operating Points (Test Split)

| Detector | `val` best-F1 setting | `test` F1 (95% CI) | `test` FA/d (FP) | `test` `non_irr` rec | `test` `irr` rec | `test` all rec | Lead min | Paired `this − CUSUM` (`ΔF1`, `ΔFA/d`, `Δrec_non_irr`) |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **`NASIM-GBT`** | **`p ≥ 0.78`** | **0.951 (0.936–0.965)** | **0.107 (18)** | **0.816** | **0.980** | **0.934** | **+1.0** | ΔF1 +0.008 [−0.008, +0.024]; **ΔFA −0.185 [−0.274, −0.095]**; Δrec_non −0.117 [−0.204, −0.041] |
| **`CUSUM`** | **`(0.18, 1.4)`** | **0.943 (0.928–0.956)** | **0.292 (49)** | **0.932** | **0.972** | **0.966** | **+1.0** | *(reference)* |
| `Threshold (fixed 3.0)` | `3.0 °C` | 0.937 (0.919–0.954) | 0.095 (16) | 0.922 | 0.881 | 0.905 | 0.0 | ΔF1 −0.006 [−0.027, +0.016]; ΔFA −0.196 [−0.292, −0.107]; Δrec_non −0.010 [−0.078, +0.065] |
| `Threshold (tuned)` | `2.80 °C` | 0.932 (0.914–0.948) | 0.185 (31) | 0.951 | 0.891 | 0.919 | 0.0 | ΔF1 −0.011 [−0.031, +0.010]; ΔFA −0.107 [−0.191, −0.030]; Δrec_non +0.019 [−0.046, +0.089] |
| `Short-window slope` | `1.175 °C` | 0.831 (0.800–0.859) | 0.589 (99) | 0.709 | 0.927 | 0.831 | +1.0 | ΔF1 −0.112 [−0.143, −0.084]; ΔFA +0.298 [+0.161, +0.441]; Δrec_non −0.223 [−0.315, −0.138] |
| `dG/dt` | `150 W/m²` | 0.564 (0.517–0.604) | 1.685 (283) | 0.019 | 0.765 | 0.580 | +3.0 | ΔF1 −0.379 [−0.423, −0.339]; ΔFA +1.393 [+1.060, +1.756]; Δrec_non −0.913 [−0.963, −0.851] |

Notice the best-F1 operating point itself reveals the exact trade-off: `NASIM-GBT` achieves slightly higher F1 (`0.951` vs `0.943`) at nearly **one-third the false alarms** (`0.107` vs `0.292 FA/day`, `18` vs `49` FPs), whereas `CUSUM`'s best-F1 setting runs looser and catches `11.7 pp` more wind-lull spikes (`0.932` vs `0.816`) at `2.7×` the false-alarm rate.

### 2.4 Diagnostic Exact-Test-FAR Pareto Check & Zero-Shot vs Real-Trained Jump

Because `val` (spring, `6.7` spikes/day) has nearly double the spike density of `test` (autumn, `3.5` spikes/day), every detector's realized `test FA/day` is 30–55% below its `val FA/day`. Inspecting the diagnostic `test` Pareto envelope (strictly NOT used for selecting operating points; §8.4) confirms that `NASIM-GBT`'s advantage below `0.25 FA/day` and `CUSUM`'s crossover near `0.35–0.50 FA/day` are **genuine ranking properties at identical test FA rates**, not val-to-test calibration drift:

| Exact `test` FA envelope *(diagnostic only)* | `NASIM-GBT` *(real-trained)* `non_irr` / all (FA/d) | `CUSUM` `non_irr` / all (FA/d) | `Threshold` `non_irr` / all (FA/d, lead) | `NASIM-GBT` *(zero-shot synth.)* `non_irr` / all (FA/d) |
|---|---:|---:|---:|---:|
| `test FA/day ≤ 0.10` | **0.806 / 0.929** (0.077) | 0.748 / 0.882 (0.095) | 0.922 / 0.905 (0.095, 0.0 m) | 0.000 / 0.005 (0.000) |
| `test FA/day ≤ 0.20` | **0.903 / 0.958** (0.190) | 0.835 *(0.864 tgt)* / 0.934 (0.149) | 0.951 / 0.919 (0.185, 0.0 m) | 0.165 / 0.572 (0.125) |
| `test FA/day ≤ 0.50` | 0.961 / 0.988 (0.482) | **1.000 / 0.993** (0.488) | 0.961 / 0.927 (0.405, 0.0 m) | 0.282 / 0.712 (0.381) |

![Test-split recall and lead time vs false alarms per day, non-irradiance wind-lull spikes first (real data, Sandia 2020)](real_train_sandia/fig1_recall_at_matched_far_by_cause.png)  
*Figure 1 — real data, Sandia 2020: Test-split Pareto frontiers of recall (top row) and median lead time before 3 °C (bottom row; solid = recall ≥ 0.90, open/dotted = recall ≥ 0.70) vs test false alarms/day, highlighting **non-irradiance wind-lull spikes first** (left column), then irradiance spikes (middle) and all spikes (right). Black-outlined markers show the frozen `val ≤ 0.20 FA/day` operating points for real-trained `NASIM-GBT` (circle) and `CUSUM` (triangle). Grey dotted curve shows the zero-shot synthetic `NASIM-GBT` from `docs/TRANSFER_SANDIA.md`.*

![Paired day-bootstrap differences between real-trained NASIM-GBT and CUSUM across FA budgets (real data, Sandia 2020)](real_train_sandia/fig2_paired_diff_vs_cusum.png)  
*Figure 2 — real data, Sandia 2020: Paired whole-day bootstrap differences (`NASIM-GBT minus CUSUM`, 95% CI, `n = 2000`) across all five pre-registered `val` FA budgets (shaded band = primary `0.20 FA/day` budget). Left: non-irradiance wind-lull recall gain (`+45.6`, `+30.1`, **`+13.6 pp`** strictly > 0 at `≤ 0.20`; ties at `0.50` and `1.00`). Center: all-spike and irradiance recall gains. Right: false-alarm rate difference (`≤ 0` point estimate at every budget).*

---

## 3. What Real-Data Training Learned

Retraining on `167` real Sandia days automatically corrected the covariate-shift failure diagnosed in [docs/TRANSFER_SANDIA.md](TRANSFER_SANDIA.md) §5:

| Rank | Feature | Split gain | Gain share (%) | Splits (of 678) | Role learned on real Sandia data |
|---:|---|---:|---:|---:|---|
| 1 | `rise_5m` | 76,812.0 | **39.3%** | 82 | Primary multi-minute thermal-rise discriminator (catches both cloud edges and sustained wind lulls) |
| 2 | `rise_2m` | 58,735.5 | **30.1%** | 95 | Fast slope trigger (drives `+1 min` early warning before the 3 °C crossing) |
| 3 | `g_change_2m` | 22,450.9 | **11.5%** | 123 | Separates irradiance-step rises from steady-sun wind lulls and suppresses noisy cooling rebounds |
| 4 | `cos_zenith` | 14,531.1 | **7.4%** | 99 | Filters early-morning / low-sun radiative warming swings that cause false alarms in `CUSUM` |
| 5 | `g_range_10m` | 10,169.8 | **5.2%** | 86 | Distinguishes broken-cloud turbulence from calm clear-sky wind lulls |
| 6 | `excess_per_g` | 4,672.6 | 2.4% | 61 | Captures morning sub-ambient IR cooling and high thermal-excess states |
| 7 | `rise_10m` | 4,241.6 | 2.2% | 57 | Backstops slower rises approaching the 3 °C definition |
| 8 | `kc` | 2,214.0 | 1.1% | 39 | Clear-sky context (recalibrated automatically to Albuquerque's 1660 m altitude) |
| 9 | `cusum_S` | 1,006.1 | **0.5%** | 23 | Frozen Makkah thermal residual CUSUM — automatically down-weighted (was broken `18.7×` zero-shot) |
| 10 | `cusum_d` | 463.1 | **0.2%** | 13 | Frozen Makkah thermal residual — automatically ignored (`0.75%` gain combined with `cusum_S`) |

![Feature gain importance of the real-trained 50-tree NASIM-GBT model (real data, Sandia 2020)](real_train_sandia/fig3_feature_importance.png)  
*Figure 3 — real data, Sandia 2020: Split-gain share and split count across all 10 frozen NASIM features in the `val`-trained 50-tree model. Together, `rise_5m`, `rise_2m`, `g_change_2m`, `cos_zenith`, and `g_range_10m` account for `93.5%` of split gain, while the mismatched Makkah thermal-model residuals (`cusum_S`, `cusum_d`) drop to `0.75%` combined.*

![Held-out test day 2020-09-11 comparing real-trained NASIM-GBT against CUSUM, zero-shot NASIM-GBT, and baselines at 0.20 FA/day (real data, Sandia 2020)](real_train_sandia/fig4_example_day_real_train.png)  
*Figure 4 — real data, Sandia 2020: Held-out test day `2020-09-11` evaluated at each detector's frozen `val ≤ 0.20 FA/day` operating point (plus zero-shot synthetic `NASIM-GBT p ≥ 0.98` for contrast). Real-trained `NASIM-GBT` is the only detector to catch both morning irradiance spikes (`08:28`, `08:51`) and all three clear-sky wind-lull spikes (`09:39`, `10:29`, `11:27`) with zero false alarms; both `CUSUM (0.22, 1.5)` and `Threshold (3.1 °C)` miss the third wind-lull spike, while zero-shot `NASIM-GBT` misses two of the three.*

---

## 4. C Export, ESP32 Footprint, and PC-vs-C Parity (Compile-Only, No Flashing)

The frozen `val`-trained 50-tree `NASIM-GBT` was exported via `m2cgen 0.10.0` (`nasim_score_nowind` ABI) into an isolated directory (`out/real_train_sandia/export_c/esp32_inc/nasim_model_nowind.c`, leaving committed `export/c/generated/*` and `firmware/logger/*` untouched) and verified in three ways (`analysis/sandia_real_export.py`):

### 4.1 Model Structure and ESP32 Xtensa Footprint (`esp32:esp32:esp32wrover`, `esp32:esp32@3.3.8`)

| Artifact / Metric | Real-trained Sandia `NASIM-GBT` | Makkah synthetic baseline (`export/c/generated`) | ESP32 budget / status |
|---|---:|---:|---|
| Trees / Split nodes / Leaves | **50 / 678 / 728** | 50 / — / ≤ 750 | Within `≤ 50` trees, `≤ 750` leaves (`config.py`) |
| Generated C source (`nasim_model_nowind.c`) | **99,678 B** | 98,318 B | `+1,360 B` (`+1.4%`) |
| x86-64 `-Os` object (`double` / `float`) | **29,340 B / 23,820 B** | 27,292 B / 22,060 B | `+2,048 B` / `+1,760 B` |
| **ESP32 Xtensa `nasim_model.c.o`** (`.text` / `.data` / `.bss`) | **38,137 B / 0 B / 0 B** | 36,221 B / 0 B / 0 B | Entire tree ensemble in flash (`0 B` static RAM) |
| **Full `firmware/logger` ESP32 flash** *(compile-only)* | **559,854 B (42%)** | 558,026 B (42%) | `750,866 B` free of `1,310,720 B` partition (`+1,828 B`) |
| **Full `firmware/logger` ESP32 static RAM** *(compile-only)* | **36,032 B (10%)** | 36,032 B (10%) | **Exact `0 B` RAM overhead** (`291,648 B` free of `327,680 B`) |
| Compiler warnings (`--warnings all`, project files) | **0 own warnings** | 0 own warnings | Clean compile (no flashing performed) |

### 4.2 End-to-End 1-Minute PC-vs-C Parity on All 168 Held-Out Test Days

Running all **`120,947`** held-out Sandia test rows (`119,226` valid post-warmup rows) through a standalone C99 streaming 1-minute feature extractor, thermal step, CUSUM core, `m2cgen` `nasim_score_nowind`, and `persist = 2` / `silence = 10` alarm rule (`gcc 16.2.0 -std=c99 -O2`):

| Operating budget (`p_thr`, `persist`) | C Precision | Valid samples | Warm-up match | Max feature diff | Max `|Δp|` | Alarms Py / C | **Alarm mismatches** | `non_irr` rec Py / C | All rec Py / C | Event `F1` Py / C |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `0.20 FA/d` (`p ≥ 0.81`, `2`) | **`double`** | 119,226 | `True` | **`0.0`** *(all 10)* | **`1.11e-16`** | 911 / 911 | **0** | 0.777 / 0.777 | 0.917 / 0.917 | 0.948 / 0.948 |
| `0.20 FA/d` (`p ≥ 0.81`, `2`) | **`float`** | 119,226 | `True` | `2.66e-3` (`cusum_S`) | **`1.76e-07`** | 911 / 911 | **0** | 0.777 / 0.777 | 0.917 / 0.917 | 0.948 / 0.948 |
| `0.50 FA/d` (`p ≥ 0.69`, `2`) | **`double`** | 119,226 | `True` | **`0.0`** *(all 10)* | **`1.11e-16`** | 1,171 / 1,171 | **0** | 0.913 / 0.913 | 0.961 / 0.961 | 0.948 / 0.948 |
| `0.50 FA/d` (`p ≥ 0.69`, `2`) | **`float`** | 119,226 | `True` | `2.66e-3` (`cusum_S`) | **`1.76e-07`** | 1,171 / 1,171 | **0** | 0.913 / 0.913 | 0.961 / 0.961 | 0.948 / 0.948 |

Notably, even the single-precision **`float`** build (`-DNASIM_FLOAT -fsingle-precision-constant`, matching the ESP32 hardware FPU) achieves **zero alarm mismatches across 120,947 real samples** — a sharp contrast to the synthetic 10-s model, because real-data training down-weighted `cusum_S` (the main source of float rounding drift) to `0.5%` gain.

---

## 5. Limitations

1. **Albuquerque is not Makkah:** Sandia PSEL (`35.05° N`, `1660 m` elevation, `35°` tilt) is a high-altitude semi-arid climate featuring freezing winter mornings (`T_air` down to `−9.9 °C`), strong sky radiative cooling, spring windstorms, and July monsoon clouds. Makkah (`21.42° N`, `277 m`, `20°` tilt) is low-altitude hot-dry desert with much higher ambient temperatures, higher dust/aerosol attenuation, and different diurnal wind regimes. Showing that a 50-tree GBT beats `CUSUM` at `≤ 0.20 FA/day` in Albuquerque **does not prove transfer to Makkah** — as [docs/TRANSFER_SANDIA.md](TRANSFER_SANDIA.md) already demonstrated, a learned GBT MUST be trained on real data from the target deployment site.
2. **Panasonic HIT utility rack vs single 100 W mono c-Si rig:** Sandia monitors `325 W` Panasonic HIT heterojunction modules (`1.674 m²`, $\eta = 19.4\%$, 4 RTDs across upper/lower modules in a multi-row utility rack), whereas NASIM deploys on a single `100 W` mono c-Si module (`0.648 m²`, 5 DS18B20s on a standalone steel stand). Thermal time constants, wind sheltering, and sensor noise characteristics differ substantially.
3. **1-minute averages vs 10-second instantaneous sampling:** One-minute averaging quantizes all lead times and delays to 1-min steps, attenuates sub-minute cloud ramps, disables the 3-sample (`30 s`) median filter (`MEDIAN_N = 1`), and turns `persist = 2` into a `2-minute` confirmation window (vs `20 s` at `10 s` sampling). Sub-minute early-warning margins (`20–50 s`) that matter for active spray actuation cannot be resolved from 1-minute data.
4. **Chronological seasonal shift within a single year:** Splitting one calendar year chronologically puts Albuquerque's windy spring (`6.7` spikes/day) in `val` and calmer autumn/winter (`3.5` spikes/day) in `test`. While this strictly prevents temporal leakage, it causes all detectors' `test FA/day` to land 30–55% below their `val` target; multi-year field data are needed to test year-over-year threshold stability.
5. **Fixed feature set with uncalibrated Makkah thermal constants:** By pre-registration (§8.2), no new features were engineered and the Makkah thermal constants inside `cusum_d`/`cusum_S` were frozen. Fitting site-specific Faiman constants on `val` (or adding local wind when available) could further improve `NASIM-GBT` — or conversely, a slightly richer 3-parameter CUSUM (e.g., solar-elevation gated) could narrow the low-FA gap.
6. **Practical implication for NASIM Phase 1 / Phase 2:** During Phase 1 (before site-specific real spikes are logged in Makkah), **zero-training increment `CUSUM` remains the recommended on-board baseline** (especially if `0.3–0.5 FA/day` is tolerable, where it matches a real-trained GBT at `> 93%` wind-lull recall). Once real field data are collected at the target rig, **retraining the exact same 50-tree `NASIM-GBT` on real site data is genuinely worthwhile whenever low false-alarm operation (`≤ 0.20 FA/day`) is required** — cutting false alarms while lifting wind-lull recall by `+13.6 pp` to `+45.6 pp` with `+1 min` longer lead and exact ESP32 fit.

---

## 6. Reproducibility

With `tmod_sample_data.nc` (DOI `10.21948/2204673`) placed in `data/external/sandia/`:

```bash
python -m analysis.sandia_real_train --stage train   # Step 2: val-only training & tuning -> out/real_train_sandia/val_artifacts/
python -m analysis.sandia_real_train --stage eval    # Step 3: one-shot held-out test eval -> out/real_train_sandia/
python -m analysis.sandia_real_export                # Step 4: C export, PC-vs-C parity & compile-only ESP32 check
python -m analysis.sandia_real_figures               # Step 5: 300 dpi figures ("real data, Sandia 2020") -> docs/real_train_sandia/
```
