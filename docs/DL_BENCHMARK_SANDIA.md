# PC-Only Deep-Learning Benchmark vs ESP32 `NASIM-GBT` & `CUSUM` — Sandia PSEL 2020 (Secondary Analysis)

**Date:** `2026-12-02`  
**Branch:** `dl-benchmark` (created from `nasim-v1-freeze` commit `5aad1dd` / tag `nasim-v1.0`)  
**Pre-registration:** Frozen in [docs/PREREGISTRATION.md](PREREGISTRATION.md) §12 (commit `60aad25`).  
**Scope (PC ONLY — nothing goes into firmware):** All deep-learning models were trained and evaluated strictly on PC. Zero neural code was exported to C or added to `firmware/logger`; `models/nasim_v1.0/` and all ESP32 sketches remain completely untouched.  
**Data & Analysis Status — SECONDARY BENCHMARK:** All models, tables, and figures use **real outdoor PV field measurements (Sandia National Laboratories PSEL, Albuquerque, NM, calendar year 2020; DOI `10.21948/2204673`)** with **zero wind inputs**. Because the Sandia `test` split (`2020-07-17`–`2020-12-31`, `168` days, `591` valid spikes) was already evaluated in prior branches, this benchmark is explicitly classified as a **secondary analysis** (not a fresh blind confirmation).

---

## Conservative Choices for Truncated Prompt Details

Because the overnight specification for Task C was truncated after *"same primary metric (recall at matched FA/day, by cause, wind-lull first), same"*, we applied the most conservative parallel to §8 and recorded every choice here before running:

1. **Same strictly causal, zero-wind sensor inputs and matched 10-min horizon:** All sequence DL models receive strictly causal 1-minute readings of `(T_mod, T_amb, G_poa, cos_zenith)` over `L = 11` steps (`t-10..t`, exact match to `NASIM-GBT`'s 10-min ring buffer) with **zero wind inputs** (verified by unit test under wind perturbation). We also include (a) an `MLP` on the exact same 10 `NASIM` summary features to isolate neural capacity from raw sequence learning, and (b) a `Dilated 1D-CNN` on `L = 31` steps (`30 min`) as an explicitly labeled extended-context check.
2. **Same `val`-only 5-fold blocked whole-day OOF tuning budget and single `test` evaluation:** Every DL model uses the exact same 5 contiguous whole-day `val` folds (`167` days), inner chronological 20% early-stopping slices inside each training fold (zero leakage), and the same bounded `weighting ∈ {none, sqrt}` × `persist ∈ {1, 2}` × `P_GRID_DENSE` threshold sweep as `NASIM-GBT` (§8.3).
3. **Zero unpinned external DL dependency installs:** Because `.venv` runs Python `3.14.2` + `numpy 2.5.4` without PyTorch/TensorFlow installed, installing an unpinned multi-GB deep-learning stack overnight risked breaking existing dependencies or failing offline. Instead, we implemented deterministic, vectorized NumPy/BLAS `MLPNet`, `CausalConv1DNet`, and `CausalGRUNet` models with AdamW, cosine LR decay, and exact analytical backpropagation verified against central finite-difference gradients to **`< 10⁻⁷`** in [tests/test_dl_models.py](../tests/test_dl_models.py).
4. **Both `val`-calibrated AND exact `test`-matched `FA/day` tables reported:** Because `NASIM-GBT` is conservative on `test` (`0.060 FA/day` vs `0.20` budget) while neural thresholds land closer to `0.11–0.15 FA/day`, we report BOTH strict `val`-calibrated operating points AND exact `test`-matched `<= 0.20` / `<= 0.50 FA/day` curves with paired 95% whole-day bootstrap CIs (`n = 2000`, `seed = 0`) vs both `NASIM-GBT` and `CUSUM`.

---

## Executive Summary

Does PC-only deep learning beat the 50-tree ESP32-sized `NASIM-GBT` on Sandia 2020? **It depends sharply on whether the neural net sees the raw minute-by-minute 10-minute trajectory or only the 10 hand-crafted summary features:**

- **1. `1D-CNN (10-min raw)` and `GRU (10-min raw)` SIGNIFICANTLY BEAT `NASIM-GBT` and `CUSUM` on wind-lull recall:**
  - At **exact test-matched `<= 0.20 FA/day`** (removing all threshold-conservatism effects): BOTH **`GRU (10-min raw)`** (`5,761` params, `0.179 FA/day`) and **`1D-CNN (10-min raw)`** (`6,257` params, `0.196 FA/day`) reach **`96.1%` wind-lull recall** (`91.8–99.1%`) and **`98.6–98.8%` overall recall**, strictly beating frozen **`NASIM-GBT`** (`90.3%` wind-lull, `95.8%` overall, `0.190 FA/day`) by **`+5.8 pp` (`95% CI: +0.9 to +11.6 pp`)** on wind-lull recall and **`+3.0 pp` (`+1.5 to +4.7 pp`)** overall — and beating **`CUSUM`** (`83.5%` wind-lull) by **`+12.6 pp` (`+6.7 to +20.0 pp`)**, while gaining **`+1.0 min`** median wind-lull lead time (`1.0` vs `0.0 min` before 3 °C crossing).
  - At **strict `val`-calibrated `0.20 FA/day`**: `1D-CNN (10-min)` (`94.2%` wind-lull, `96.4%` overall, `0.113 FA/day`) and `GRU (10-min)` (`94.2%` wind-lull, `97.5%` overall, `0.149 FA/day`) stay well below `0.20 FA/day` and beat `NASIM-GBT` (`77.7%` at `0.060 FA/day`) by **`+16.5 pp` (`+9.3 to +25.0 pp`)**, though part of that larger gap reflects `NASIM-GBT`'s stricter achieved `test` `FA/day` (`0.060` vs `0.113–0.149`).
- **2. `MLP` on the exact same 10 NASIM features LOSES badly to `NASIM-GBT` (`−15.5 pp`):**
  - On identical features, `MLP (10 NASIM features)` (`6,977` params) drops to **`74.8%` wind-lull recall** at exact matched `<= 0.20 FA/day` (**`−15.5 pp [−22.8 to −8.8 pp]`** vs `NASIM-GBT`, even trailing `CUSUM` `83.5%`), confirming that the sequence-DL gain comes from inspecting the **full minute-by-minute 10-min trajectory shape**, NOT from generic neural depth on summary features.
- **3. Extending the raw window to `30 min` (`Dilated 1D-CNN (30-min)`) HURTS (`−10.7 pp`):**
  - Tripling lookback to `30 min` degrades wind-lull recall to **`79.6%`** at exact matched `<= 0.20 FA/day` (**`−10.7 pp [−17.1 to −4.7 pp]`** vs `NASIM-GBT`, **`−16.5 pp`** vs 10-min `1D-CNN`), because PV thermal spikes unfold on a ~`6–10 min` timescale and 20 extra minutes of slow diurnal drift cause earlier overfitting (`best_ep = 8` vs `17–18`).
- **4. Deployment verdict (nothing goes into firmware):**
  - `NASIM-GBT` (`nasim-v1.0`, `38.1 KiB` Xtensa flash, `0 B` extra RAM, `0.26 ms/1k` PC inference, `0.0` C double parity error) remains the right **ESP32 deployment baseline** for prospective Makkah testing (§11). The `+5.8 pp` matched-FAR headroom uncovered by 10-min `GRU`/`1D-CNN` points directly to a clean future `nasim-v2` hypothesis: adding compact 10-min curve-shape features (e.g., minute-to-minute monotonicity/curvature inside the existing 10-min ring) to `NASIM-GBT` *after* Makkah prospective evaluation of `nasim-v1.0`.

---

## 1. Held-Out Test Results (`2020-07-17`–`2020-12-31`, `168` Days, `591` Spikes)

### 1.1 Primary Table A — Strict `val`-Calibrated Operating Points (Target `<= 0.20` and `<= 0.50 FA/day`)

Every detector uses its threshold frozen strictly on `val` (`Feb 1 – Jul 16`) with zero feedback from `test`. Wind-lull (`non_irradiance`, `n = 103`) is listed first.

| Target budget | Model (`val`-frozen config) | **Achieved `test` FA/d (95% CI)** | **Wind-lull recall (95% CI)** | Overall recall (95% CI) | `irradiance` recall | `mixed` recall | `F1` | Med. lead (min) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`0.20 FA/d`** | **`GRU (10-min raw)`** *(PC)* | 0.149 (0.095–0.208) | **94.2%** (88.7–98.1%) | **97.5%** (96.0–98.7%) | 98.7% | **95.7%** | **0.966** | 1.0 |
| `0.20 FA/d` | **`1D-CNN (10-min raw)`** *(PC)* | 0.113 (0.065–0.167) | **94.2%** (89.1–98.3%) | 96.4% (94.9–97.8%) | **99.2%** | 87.1% | **0.966** | 1.0 |
| `0.20 FA/d` | **`NASIM-GBT` (`nasim-v1.0`)** *(ESP32)* | **0.060** (0.024–0.101) | 77.7% (67.0–86.3%) | 91.7% (88.7–94.3%) | 97.2% | 83.9% | 0.948 | 1.0 |
| `0.20 FA/d` | `Dilated 1D-CNN (30-min)` *(PC)* | 0.149 (0.089–0.220) | 74.8% (63.9–83.7%) | 88.3% (84.9–91.1%) | 95.7% | 72.0% | 0.917 | 1.0 |
| `0.20 FA/d` | `MLP (10 NASIM features)` *(PC)* | 0.155 (0.101–0.214) | 69.9% (59.2–79.4%) | 90.9% (88.0–93.5%) | 98.2% | 82.8% | 0.931 | 1.0 |
| `0.20 FA/d` | `CUSUM` (`0.22, 1.50`) *(ESP32)* | 0.071 (0.030–0.119) | 64.1% (54.1–73.2%) | 84.3% (80.3–87.7%) | 92.4% | 72.0% | 0.905 | 0.0 |
| **`0.50 FA/d`** | **`GRU (10-min raw)`** *(PC)* | 0.280 (0.191–0.375) | **99.0%** (96.6–100%) | **99.7%** (99.1–100%) | **99.7%** | **100.0%** | **0.960** | 2.0 |
| `0.50 FA/d` | **`1D-CNN (10-min raw)`** *(PC)* | 0.262 (0.185–0.351) | 97.1% (93.5–100%) | 99.0% (98.0–99.7%) | **99.7%** | 97.8% | 0.959 | 1.0 |
| `0.50 FA/d` | `CUSUM` (`0.18, 1.40`) *(ESP32)* | 0.292 (0.202–0.381) | 93.2% (88.0–97.7%) | 96.6% (95.1–97.9%) | 97.2% | 97.8% | 0.943 | 1.0 |
| `0.50 FA/d` | **`NASIM-GBT` (`nasim-v1.0`)** *(ESP32)* | **0.232** (0.155–0.321) | 91.3% (85.4–96.3%) | 96.1% (94.3–97.8%) | 98.2% | 92.5% | 0.948 | 1.0 |
| `0.50 FA/d` | `Dilated 1D-CNN (30-min)` *(PC)* | 0.327 (0.226–0.440) | 88.3% (80.9–94.5%) | 94.9% (92.7–96.6%) | 98.7% | 86.0% | 0.930 | 1.0 |
| `0.50 FA/d` | `MLP (10 NASIM features)` *(PC)* | 0.339 (0.256–0.429) | 86.4% (78.9–92.9%) | 95.3% (93.4–97.0%) | 98.7% | 90.3% | 0.930 | 1.0 |

### 1.2 Table B — Exact Test-Matched `<= 0.20` and `<= 0.50 FA/day` (Isolating Pure Discrimination From Threshold Conservatism)

Because `NASIM-GBT`'s `val`-calibrated threshold is more conservative on `test` (`0.060 FA/day`) than `GRU`/`1D-CNN` (`0.113–0.149 FA/day`), Table B matches every model right up to the exact `<= 0.20` and `<= 0.50 FA/day` budget on `test`:

| Matched budget | Model | Achieved `test` FA/d | **Wind-lull recall (95% CI)** | Overall recall (95% CI) | `irradiance` recall | `mixed` recall | `F1` | Wind-lull med. lead (min) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`<= 0.20 FA/d`** | **`GRU (10-min raw)`** *(PC)* | **0.179** | **96.1%** (91.8–99.1%) | **98.8%** (97.9–99.6%) | 99.2% | **100.0%** | **0.969** | **1.0** |
| `<= 0.20 FA/d` | **`1D-CNN (10-min raw)`** *(PC)* | 0.196 | **96.1%** (91.7–99.2%) | 98.6% (97.6–99.5%) | **99.7%** | 96.8% | 0.966 | **1.0** |
| `<= 0.20 FA/d` | **`NASIM-GBT` (`nasim-v1.0`)** *(ESP32)* | 0.190 | **90.3%** (84.0–95.5%) | **95.8%** (93.7–97.5%) | 98.2% | 91.4% | 0.952 | 0.0 |
| `<= 0.20 FA/d` | `CUSUM` *(ESP32)* | 0.149 | 83.5% (75.0–90.6%) | 93.4% (90.8–95.5%) | 96.2% | 92.5% | 0.945 | 0.0 |
| `<= 0.20 FA/d` | `Dilated 1D-CNN (30-min)` *(PC)* | 0.185 | 79.6% (71.2–86.9%) | 90.5% (87.3–93.2%) | 96.7% | 76.3% | 0.925 | 0.0 |
| `<= 0.20 FA/d` | `MLP (10 NASIM features)` *(PC)* | 0.196 | 74.8% (65.4–83.2%) | 92.6% (90.1–94.9%) | 98.5% | 87.1% | 0.934 | 0.0 |
| **`<= 0.50 FA/d`** | **`GRU (10-min raw)`** *(PC)* | **0.310** | **100.0%** (100–100%) | **99.8%** (99.5–100%) | 99.7% | **100.0%** | **0.957** | 1.0 |
| `<= 0.50 FA/d` | **`1D-CNN (10-min raw)`** *(PC)* | 0.482 | 99.0% (96.6–100%) | **99.8%** (99.4–100%) | **100.0%** | **100.0%** | 0.935 | 1.0 |
| `<= 0.50 FA/d` | `CUSUM` *(ESP32)* | 0.488 | **100.0%** (100–100%) | 99.3% (98.4–100%) | 99.0% | **100.0%** | 0.932 | 1.0 |
| `<= 0.50 FA/d` | **`NASIM-GBT` (`nasim-v1.0`)** *(ESP32)* | 0.482 | 96.1% (91.7–99.1%) | 98.8% (97.8–99.6%) | **100.0%** | 96.8% | 0.930 | 1.0 |
| `<= 0.50 FA/d` | `Dilated 1D-CNN (30-min)` *(PC)* | 0.482 | 95.1% (89.9–99.0%) | 98.1% (97.0–99.1%) | 99.5% | 95.7% | 0.927 | 2.0 |
| `<= 0.50 FA/d` | `MLP (10 NASIM features)` *(PC)* | 0.476 | 95.1% (90.8–98.9%) | 97.6% (96.4–98.8%) | 99.5% | 92.5% | 0.925 | 1.0 |

![Wind-lull and overall recall vs test FA/day curves for PC-only DL models vs NASIM-GBT and CUSUM (real data, Sandia 2020)](dl_benchmark_sandia/fig1_dl_recall_vs_far_curves.png)  
*Figure 1 — real data, Sandia 2020: Test Pareto frontiers of wind-lull recall (left) and overall recall (right) vs `FA/day`, with solid markers showing each model's strict `val`-calibrated `0.20 FA/day` operating point.*

---

## 2. Paired Comparisons (`95%` Whole-Day Bootstrap CIs, `n = 2000`)

### 2.1 Paired Differences at Exact Matched `<= 0.20 FA/day` (Primary Head-to-Head Discrimination)

| Model | **Δ Wind-lull recall vs `NASIM-GBT` (95% CI)** | **Δ Overall recall vs `NASIM-GBT` (95% CI)** | Δ `FA/day` vs `NASIM-GBT` | **Δ Wind-lull recall vs `CUSUM` (95% CI)** | **Δ Overall recall vs `CUSUM` (95% CI)** |
|---|---:|---:|---:|---:|---:|
| **`GRU (10-min raw)`** | **+5.8 pp (+0.9 to +11.6)** | **+3.0 pp (+1.5 to +4.7)** | −0.012 | **+12.6 pp (+6.7 to +20.0)** | **+5.4 pp (+3.4 to +7.7)** |
| **`1D-CNN (10-min raw)`** | **+5.8 pp (+1.0 to +11.5)** | **+2.9 pp (+1.3 to +4.6)** | +0.006 | **+12.6 pp (+5.3 to +21.2)** | **+5.2 pp (+3.1 to +7.6)** |
| **`NASIM-GBT` (`nasim-v1.0`)** | *(ref)* | *(ref)* | *(ref)* | **+6.8 pp (+0.9 to +13.9)** | **+2.4 pp (+0.3 to +4.7)** |
| `Dilated 1D-CNN (30-min)` | **−10.7 pp (−17.1 to −4.7)** | **−5.2 pp (−8.0 to −2.9)** | −0.006 | −3.9 pp (−10.6 to +3.4) | −2.9 pp (−5.5 to −0.5) |
| `MLP (10 NASIM features)` | **−15.5 pp (−22.8 to −8.8)** | **−3.2 pp (−5.2 to −1.6)** | +0.006 | −8.7 pp (−17.3 to 0.0) | −0.8 pp (−3.4 to +1.7) |

### 2.2 Paired Differences at Strict `val`-Calibrated `0.20 FA/day`

| Model | **Δ Wind-lull recall vs `NASIM-GBT` (95% CI)** | **Δ Overall recall vs `NASIM-GBT` (95% CI)** | Δ `FA/day` vs `NASIM-GBT` (95% CI) | **Δ Wind-lull recall vs `CUSUM` (95% CI)** |
|---|---:|---:|---:|---:|
| **`GRU (10-min raw)`** | **+16.5 pp (+9.6 to +25.0)** | **+5.8 pp (+3.7 to +8.2)** | +0.089 (+0.030 to +0.155) | **+30.1 pp (+21.6 to +39.3)** |
| **`1D-CNN (10-min raw)`** | **+16.5 pp (+9.3 to +24.6)** | **+4.7 pp (+2.7 to +7.0)** | +0.054 (0.000 to +0.107) | **+30.1 pp (+20.2 to +39.7)** |
| `Dilated 1D-CNN (30-min)` | −2.9 pp (−11.6 to +5.4) | −3.4 pp (−6.0 to −1.0) | +0.089 (+0.030 to +0.155) | +10.7 pp (+1.1 to +19.6) |
| `MLP (10 NASIM features)` | **−7.8 pp (−15.4 to −1.0)** | −0.8 pp (−3.0 to +1.1) | +0.095 (+0.054 to +0.143) | +5.8 pp (−4.6 to +15.5) |
| `CUSUM` (`0.22, 1.50`) | **−13.6 pp (−22.6 to −4.5)** | **−7.4 pp (−10.5 to −4.6)** | +0.012 (−0.042 to +0.071) | *(ref)* |

![Per-cause recall at matched 0.20 FA/day and paired wind-lull gain vs NASIM-GBT (real data, Sandia 2020)](dl_benchmark_sandia/fig2_dl_by_cause_and_paired_ci.png)  
*Figure 2 — real data, Sandia 2020: Held-out test recall split by cause at exact matched `<= 0.20 FA/day` (left), and paired wind-lull recall differences vs `NASIM-GBT` with 95% whole-day bootstrap CIs (right).*

---

## 3. PC Complexity, Runtime, and Firmware Implications (PC Only)

| Model | Parameters / Structure | Size (KiB) | 5-Fold OOF + Final Train (PC CPU) | PC Inference (ms / 1k rows) | ESP32 Firmware (`nasim-v1.0`)? |
|---|---|---:|---:|---:|:---:|
| `CUSUM` | 2 scalar params (`kappa, h`) | 0.01 | < 1 s | ~0.10 | Yes (`firmware/logger`) |
| **`NASIM-GBT` (`nasim-v1.0`)** | 50 depth-4 trees (`678` splits) | **38.1** *(Xtensa `.text`)* | ~2 s | **0.265** | **Yes (`0 B` extra RAM, `0.0` C parity)** |
| `MLP (10 NASIM features)` | `6,977` weights/biases | 27.3 *(f32 weights)* | 16.5 s | 0.254 | **No (PC only)** — loses by `−15.5 pp` |
| `1D-CNN (10-min raw)` | `6,257` weights/biases | 24.4 *(f32 weights)* | 250.9 s | **8.932** (`34×` slower) | **No (PC only)** |
| `GRU (10-min raw)` | `5,761` weights/biases | 22.5 *(f32 weights)* | 343.4 s | **8.631** (`33×` slower) | **No (PC only)** |
| `Dilated 1D-CNN (30-min)` | `6,257` weights/biases | 24.4 *(f32 weights)* | 407.4 s | **18.573** (`70×` slower) | **No (PC only)** — loses by `−10.7 pp` |

**Physical takeaway — why `1D-CNN` and `GRU` beat `NASIM-GBT`, and why `nasim-v1.0` stays frozen:**
- The three-way ablation (`MLP` on 10 features `74.8%` < `NASIM-GBT` on 10 features `90.3%` < `1D-CNN`/`GRU` on raw 10-min sequences `96.1%`) proves cleanly that the extra **`+5.8 pp`** wind-lull recall comes from **minute-by-minute shape inside the 10-minute window** (`dT_1m(t-10..t)` and `G(t-10..t)`), NOT from model depth on summary features or from a longer 30-min horizon.
- However, `NASIM-GBT` (`nasim-v1.0`) already captures `90.3%` wind-lull recall (`95.8%` overall) at matched `0.20 FA/day` in pure branch-only C with `0 B` extra RAM and bit-exact double parity, whereas neural sequence models run `33×` slower on CPU, require matrix/transcendental runtimes (`tanh`/`exp`), and have **not** been tested for cross-site transfer (where learning exact minute-by-minute thermal-lag shapes of a `325 W` HIT rack may overfit more heavily than thresholded GBT splits when moved to our `100 W` mono c-Si Makkah stand).
- **Clean next step after Makkah evaluation of `nasim-v1.0`:** Test whether adding 2–3 compact 10-min trajectory-shape features (e.g., positive-step fraction / curvature of `dT_1m` and `g_rise_10m`) closes the `+5.8 pp` gap inside a future `nasim-v2` tree ensemble without giving up branch-only ESP32 simplicity.

---

## 4. Limitations

1. **Secondary benchmark on previously used Sandia `test` split:** Sandia `test` (`Jul 17 – Dec 31`) was previously evaluated; all CIs and gains here are secondary/exploratory benchmarks on one site (`325 W` Panasonic HIT rack, Albuquerque, 1-min averages).
2. **Single-site evaluation only:** Sequence neural nets (`1D-CNN`, `GRU`) were trained and tested at the same Sandia array; their cross-site transfer and low-data (`14–30` day) sample efficiency relative to `NASIM-GBT` remain untested and could be worse than GBT's.
3. **Bounded hyperparameter & seed budget:** Each DL model was trained with one deterministic seed (`0`) and one bounded PC CPU architecture/schedule (`<= 25` epochs, `lr = 2e-3`, AdamW) without exhaustive neural architecture search; larger GPU ensembles or transformers were not explored because the goal was a fair, equal-budget benchmark against `NASIM-GBT`.

---

## 5. Reproducibility

```bash
python -m analysis.sandia_dl_benchmark   # Step C3: 5-fold OOF CV on val + single test eval -> out/dl_benchmark_sandia/
python -m analysis.sandia_dl_figures     # Step C4: 300 dpi figures ("real data, Sandia 2020") -> docs/dl_benchmark_sandia/
```

---

## 5-seed re-run

To quantify training-seed sensitivity (Limitation 3), both 10-minute raw-window models — **`GRU (10-min raw)`** and **`1D-CNN (10-min raw)`** — were re-run across **5 independent seeds (`0, 1, 2, 3, 4`)** using the exact same Sandia 2020 chronological split (`val` `2020-02-01`–`2020-07-16`, `167` days; `test` `2020-07-17`–`2020-12-31`, `168` days, `591` spikes, `103` wind-lull), exact same 5-channel zero-wind `L = 11` causal windows, exact same `val`-only 5-fold blocked whole-day OOF CV and early stopping (`analysis/sandia_dl_benchmark.py:_select_dl_on_val`), exact same `FA/day` budgets (`<= 0.20` and `<= 0.50 FA/day`), and exact same evaluation and paired whole-day bootstrap code (`n = 2000`, `seed = 0`). Seed `0` reproduces Tables 1.1, 1.2, 2.1, and 2.2 bit-for-bit (`max |diff| < 1e-15`).

### Headline Finding at Exact Matched `<= 0.20 FA/day`

- **`GRU (10-min raw)` holds up cleanly and is actually stronger across 5 seeds than on seed `0` alone:** wind-lull recall averages **`97.5%`** (SD `0.9 pp`, **min–max `96.1–98.1%`**, `99–101 / 103` spikes) at mean `0.188 FA/day` (`0.179–0.196`), beating frozen **`NASIM-GBT`** (`90.3%` = `93 / 103` at `0.190 FA/day`) by **`+7.2 pp`** (min–max `+5.8` to `+7.8 pp`; **paired 95% whole-day bootstrap CI `+1.9` to `+13.3 pp`**; two-stage day+seed 95% CI **`+1.9` to `+13.5 pp`**). **All `5 / 5` seeds individually** have paired 95% CIs strictly `> 0` on both wind-lull and overall recall.
- **`1D-CNN (10-min raw)` beats `NASIM-GBT` on average across 5 seeds but exhibits wider seed-to-seed variance:** wind-lull recall averages **`95.5%`** (SD `2.8 pp`, **min–max `91.3–99.0%`**, `94–102 / 103` spikes) at mean `0.185 FA/day` (`0.149–0.196`), beating **`NASIM-GBT`** by **`+5.2 pp`** (min–max `+1.0` to `+8.7 pp`; **paired 95% whole-day bootstrap CI `+1.0` to `+10.4 pp`**; two-stage day+seed 95% CI **`+0.2` to `+11.1 pp`**). Every seed stays above `NASIM-GBT`'s point estimate, but only **`3 / 5` seeds** (`0, 2, 4`) have individual 95% CIs strictly `> 0`, with seed `3` dropping to `91.3%` (`+1.0 pp`, 95% CI `−5.3` to `+7.1 pp`).

### 5-Seed Summary at Exact Test-Matched `<= 0.20 FA/day` (Primary)

| Model (`seeds 0–4`) | Achieved `test` FA/d: mean (min–max) | **Wind-lull recall: mean (min–max)** | Overall recall: mean (min–max) | **Δ Wind-lull vs `NASIM-GBT`: mean (min–max)** | **Paired 95% CI (whole-day boot)** | Two-stage 95% CI (day + seed) | Individual seeds w/ CI `> 0` |
|---|---:|---:|---:|---:|---:|---:|:---:|
| **`GRU (10-min raw)`** *(PC)* | 0.188 (0.179–0.196) | **97.5%** (96.1–98.1%) | **98.4%** (98.0–98.8%) | **+7.2 pp** (+5.8 to +7.8) | **+1.9 to +13.3 pp** | +1.9 to +13.5 pp | **5 / 5** |
| **`1D-CNN (10-min raw)`** *(PC)* | 0.185 (0.149–0.196) | **95.5%** (91.3–99.0%) | 97.8% (95.3–99.2%) | **+5.2 pp** (+1.0 to +8.7) | **+1.0 to +10.4 pp** | +0.2 to +11.1 pp | 3 / 5 |
| **`NASIM-GBT` (`nasim-v1.0`)** *(ESP32, ref)* | 0.190 | **90.3%** (93 / 103) | 95.8% | *(ref)* | *(ref)* | *(ref)* | *(ref)* |

*Bootstrap details (`n = 2000`, `seed = 0`): "Paired 95% CI (whole-day boot)" resamples the `168` test days with replacement identically to §2.1 and computes the 2.5th–97.5th percentiles of the 5-seed mean difference $\bar{R}_{\text{DL}}^{(b)} - R_{\text{NASIM}}^{(b)}$ (quantifying test-day sampling uncertainty for the 5-seed mean). "Two-stage 95% CI (day + seed)" additionally resamples the `5` seeds with replacement on each draw, capturing both test-day and seed-to-seed variance simultaneously.*

### Per-Seed Breakdown at Exact Test-Matched `<= 0.20 FA/day`

| Model | Seed | `val`-selected config (`w, persist, ep`) | Matched `test` thr | Achieved `test` FA/d (`FP`) | **Wind-lull recall (`n/103`)** | Overall recall | `F1` | **Δ Wind-lull vs `NASIM-GBT` (95% CI)** |
|---|:---:|---|---:|---:|---:|---:|---:|---:|
| `GRU (10-min raw)` | `0` | `none, p=2, ep=18` | `>= 0.84` | 0.179 (30) | **96.1%** (99/103) | 98.8% | 0.969 | **+5.8 pp (+0.9 to +11.6)** |
| `GRU (10-min raw)` | `1` | `none, p=2, ep=16` | `>= 0.82` | 0.190 (32) | **97.1%** (100/103) | 98.6% | 0.967 | **+6.8 pp (+1.6 to +12.8)** |
| `GRU (10-min raw)` | `2` | `none, p=1, ep=17` | `>= 0.93` | 0.196 (33) | **98.1%** (101/103) | 98.5% | 0.965 | **+7.8 pp (+1.8 to +14.7)** |
| `GRU (10-min raw)` | `3` | `none, p=1, ep=16` | `>= 0.93` | 0.179 (30) | **98.1%** (101/103) | 98.0% | 0.965 | **+7.8 pp (+1.8 to +14.7)** |
| `GRU (10-min raw)` | `4` | `none, p=1, ep=15` | `>= 0.91` | 0.196 (33) | **98.1%** (101/103) | 98.1% | 0.963 | **+7.8 pp (+1.1 to +14.7)** |
| `1D-CNN (10-min raw)` | `0` | `none, p=2, ep=17` | `>= 0.77` | 0.196 (33) | **96.1%** (99/103) | 98.6% | 0.966 | **+5.8 pp (+1.0 to +11.5)** |
| `1D-CNN (10-min raw)` | `1` | `none, p=2, ep=12` | `>= 0.81` | 0.149 (25) | 95.1% (98/103) | 98.3% | 0.971 | +4.9 pp (−0.9 to +10.9) |
| `1D-CNN (10-min raw)` | `2` | `none, p=2, ep=12` | `>= 0.76` | 0.190 (32) | **96.1%** (99/103) | 97.8% | 0.963 | **+5.8 pp (+0.9 to +11.5)** |
| `1D-CNN (10-min raw)` | `3` | `none, p=2, ep=15` | `>= 0.80` | 0.190 (32) | 91.3% (94/103) | 95.3% | 0.949 | +1.0 pp (−5.3 to +7.1) |
| `1D-CNN (10-min raw)` | `4` | `none, p=2, ep=18` | `>= 0.74` | 0.196 (33) | **99.0%** (102/103) | 99.2% | 0.969 | **+8.7 pp (+3.7 to +14.9)** |

*Notes:* All 5 seeds of both models selected `weighting = none` on `val` OOF (`final_epochs` `15–18` for `GRU`, `12–18` for `1D-CNN`). On `1D-CNN` seed `1`, thresholds `0.78–0.81` tied at `98.3%` overall / `95.1%` wind-lull recall, so `_pick_at_budget_with_fallback` selected the lowest `FA/day` tie (`0.149` at `p >= 0.81`).

### Companion 5-Seed Summary Across Remaining Budgets (`val`-Calibrated `0.20`/`0.50` and Matched `<= 0.50 FA/day`)

| Operating mode & budget | Model (`seeds 0–4`) | Achieved `test` FA/d: mean (min–max) | **Wind-lull recall: mean (min–max)** | Overall recall: mean (min–max) | **Δ Wind-lull vs `NASIM-GBT` (day 95% CI / day+seed 95% CI)** |
|---|---|---:|---:|---:|---:|
| Strict `val`-cal. `0.20 FA/d` | **`GRU (10-min raw)`** | 0.129 (0.095–0.155) | **95.3%** (93.2–97.1%) | **97.2%** (96.3–97.8%) | **+17.7 pp** (+10.5 to +26.3 / +10.3 to +26.9) |
| Strict `val`-cal. `0.20 FA/d` | `1D-CNN (10-min raw)` | 0.094 (0.071–0.113) | 86.8% (81.6–94.2%) | 94.2% (91.7–96.4%) | **+9.1 pp** (+3.4 to +15.8 / +2.4 to +17.1) |
| Strict `val`-cal. `0.20 FA/d` | `NASIM-GBT` *(ref)* | 0.060 | 77.7% (80 / 103) | 91.7% | *(ref)* |
| Strict `val`-cal. `0.50 FA/d` | **`GRU (10-min raw)`** | 0.277 (0.238–0.316) | **99.2%** (99.0–100.0%) | **99.3%** (99.0–99.7%) | **+8.0 pp** (+2.8 to +14.0 / +2.8 to +14.0) |
| Strict `val`-cal. `0.50 FA/d` | `1D-CNN (10-min raw)` | 0.231 (0.214–0.262) | 96.7% (94.2–99.0%) | 98.5% (97.0–99.3%) | **+5.4 pp** (+1.2 to +10.6 / +0.8 to +10.9) |
| Strict `val`-cal. `0.50 FA/d` | `NASIM-GBT` *(ref)* | 0.232 | 91.3% (94 / 103) | 96.1% | *(ref)* |
| Exact matched `<= 0.50 FA/d` | **`GRU (10-min raw)`** | 0.369 (0.310–0.446) | **100.0%** (100.0–100.0%) | **99.8%** (99.7–99.8%) | **+3.9 pp** (+0.9 to +8.3 / +0.9 to +8.3) |
| Exact matched `<= 0.50 FA/d` | `1D-CNN (10-min raw)` | 0.456 (0.375–0.494) | 98.8% (98.1–99.0%) | 99.7% (99.5–99.8%) | +2.7 pp (−0.2 to +6.6 / −0.2 to +6.8) |
| Exact matched `<= 0.50 FA/d` | `NASIM-GBT` *(ref)* | 0.482 | 96.1% (99 / 103) | 98.8% | *(ref)* |

*Note on strict `val`-calibrated `0.20 FA/day` sensitivity:* Under strict `val`-calibrated thresholds, seed `0` was the strongest of the 5 `1D-CNN` seeds (`94.2%` wind-lull at `0.113 FA/day`), while seeds `1–4` landed more conservatively (`0.071–0.113 FA/day`, `81.6–89.3%` wind-lull; 5-seed mean `86.8%` vs `77.7%` for `NASIM-GBT` at `0.060 FA/day`). `GRU (10-min raw)` showed no such single-seed optimism (`93.2–97.1%` across all 5 seeds, every seed `< 0.16 FA/day`).

### Reproducibility (5-Seed Re-Run)

```bash
python -m analysis.sandia_dl_multiseed --workers 5   # 5 seeds (0-4) for GRU & 1D-CNN (10-min raw) -> out/dl_benchmark_sandia_5seed/
```
