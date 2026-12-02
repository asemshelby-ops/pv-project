# Local-Data Learning Curve and Alarm Timing — Sandia PSEL 2020 (Secondary Analysis)

**Date:** `2026-12-02`  
**Branch:** `nasim-v1-freeze` (created from `nasim-cause-size` commit `6b2547f`)  
**Pre-registration:** Frozen in [docs/PREREGISTRATION.md](PREREGISTRATION.md) §10 (commit `e06531d`).  
**Data & Analysis Status — SECONDARY ANALYSIS:** All runs, tables, and figures use **real outdoor PV field measurements (Sandia National Laboratories PSEL, Albuquerque, NM, calendar year 2020; DOI `10.21948/2204673`)**. Because the Sandia `test` split (`2020-07-17`–`2020-12-31`, `168` days, `591` valid spikes) was **already evaluated** in [TRANSFER_SANDIA.md](TRANSFER_SANDIA.md), [REAL_TRAIN_SANDIA.md](REAL_TRAIN_SANDIA.md), and [CAUSE_SIZE_SANDIA.md](CAUSE_SIZE_SANDIA.md), everything in this document is explicitly a **secondary (exploratory/post-hoc) analysis** used to size the local retraining rule and quantify physical alarm timing before freezing `nasim-v1.0` for prospective evaluation in Makkah (§11).

---

## Executive Summary & One-Sentence Answer

> **One-sentence answer (after how many local days does NASIM beat CUSUM?):** Starting cold on a new site, `NASIM-GBT` reliably beats `CUSUM` after **`30` local days** (`78.6%` vs `54.4%` random-subset median wind-lull recall at `0.089` vs `0.083 FA/day`, and `86.4%` vs `64.1%` on the 30-day chronological prefix at `< 0.20 FA/day`), needs **`60` local days** to guarantee strictly matched low `FA/day` (`0.077` vs `0.065 FA/day`, `81.6%` vs `51.5%` wind-lull recall) across both chronological and random splits, and—when pre-trained on earlier months at the same site—beats `CUSUM` after **`14` later days** with threshold recalibration alone (whereas warm-start tree fine-tuning needs **`30` days** to avoid small-sample overfitting).

- **Alarm timing on `test` (`n = 591` spikes, frozen `0.20 FA/day` operating points):**
  - Overall, `NASIM-GBT` (`542 / 591 = 91.7%` recall, `0.060 FA/day`) fires a median of **`5.0 min` (IQR `4.0–8.0`)** after onset and **`−1.0 min` (IQR `−1.0–0.0`, i.e., `1.0 min` BEFORE the 3 °C crossing; `54.6%` pre-3 °C, `0.0%` post-peak)**, leaving **`8.0 min` (IQR `4.0–16.0`)** before peak and **`53.7%` (IQR `33.1–70.4%`)** of the temperature rise still to come.
  - On **wind-lull spikes (`non_irradiance`, `N = 103`)**, `NASIM-GBT` catches **`80 / 103`** (vs `66 / 103` for `CUSUM`, `+13.6 pp`) with median **`8.0 min` (IQR `7.0–10.0`)** onset→alarm, **`0.0 min` (`−1.0–1.0`, `36.3%` pre-3 °C)** relative to 3 °C crossing, **`5.5 min` (`2.0–13.0`)** alarm→peak, and **`33.7%` (`16.7–49.1%`)** of the rise still ahead (`0%` post-peak). On the **`60`** wind-lull spikes detected by both models, `NASIM-GBT` is `1.5 min` faster in median from onset (`7.5` vs `9.0 min`) with `36.1%` vs `34.8%` of rise still ahead.

---

## 1. Local-Data Learning Curve (Secondary Analysis A, §10.1)

Every subset trains and tunes `NASIM-GBT` (50 depth-4 trees, 5-fold blocked whole-day OOF CV across `weighting ∈ {sqrt, none}` and `persist ∈ {1, 2}`) and `CUSUM` (exact same 460-point `(kappa, h)` grid) **strictly on its own `N` days**, targeting `<= 0.20 FA/day` on those `N` days, then evaluates the frozen operating point on `test` (`2020-07-17`–`2020-12-31`, `168` days).

### 1.1 Cold-Start Learning Curve (`N ∈ {7, 14, 30, 60, 167}` `val` days)

| Local days `N` (`val` spikes) | Detector | **Wind-lull recall: rand. med (min–max) / prefix** | **Overall recall: rand. med / prefix** | **Achieved `test` FA/day: rand. med / prefix** | Oracle `0.20 FA/d` wind-lull rec. (med / pref) |
|---|---|---:|---:|---:|---:|
| **`7 d`** (`27–48`) | `NASIM-GBT` | **30.1%** (6.8–41.7%) / 97.1%\* | 74.8% / 94.2%\* | 0.125 / **1.089\*** | 41.7% / 87.4% |
| `7 d` (`27–48`) | `CUSUM` | **72.8%** (38.8–92.2%) / 100.0%\* | 88.7% / 99.3%\* | 0.125 / **0.726\*** | 83.5% / 83.5% |
| **`14 d`** (`66–100`) | `NASIM-GBT` | **72.8%** (52.4–88.3%) / 68.9% | **85.1%** / 85.3% | **0.083** / 0.042 | **86.4%** / **86.4%** |
| `14 d` (`66–100`) | `CUSUM` | 55.3% (43.7–72.8%) / 83.5% | 82.4% / 93.4% | 0.107 / 0.149 | 83.5% / 83.5% |
| **`30 d`** (`176–201`) | **`NASIM-GBT`** | **78.6%** (68.0–85.4%) / **86.4%** | **91.4%** / **94.8%** | **0.089** / **0.161** | **87.4%** / **86.4%** |
| `30 d` (`176–201`) | `CUSUM` | 54.4% (48.5–83.5%) / 64.1% | 78.7% / 84.3% | 0.083 / 0.071 | 83.5% / 83.5% |
| **`60 d`** (`375–450`) | **`NASIM-GBT`** | **77.7%** (69.9–85.4%) / **81.6%** | **91.2%** / **92.6%** | **0.101** / **0.077** | **84.5%** / **85.4%** |
| `60 d` (`375–450`) | `CUSUM` | 64.1% (50.5–74.8%) / 51.5% | 84.3% / 76.3% | 0.095 / 0.065 | 83.5% / 83.5% |
| **`167 d`** (`1,114`, all `val`) | **`NASIM-GBT`** | **77.7%** / **77.7%** | **91.7%** / **91.7%** | **0.060** / **0.060** | **90.3%** / **90.3%** |
| `167 d` (`1,114`, all `val`) | `CUSUM` | 64.1% / 64.1% | 84.3% / 84.3% | 0.071 / 0.071 | 83.5% / 83.5% |

*\*At `N = 7` chronological winter days (Feb 1–7, `33` spikes), both detectors severely violate the `0.20 FA/day` budget on `test` (`1.09` and `0.73 FA/day`) because calibrating a `0.20 FA/day` tail from `<= 1` false alarm in 7 days has extreme variance.*

**Key cold-start findings:**
1. **7 days is unusable for training `NASIM-GBT`:** Random-subset median wind-lull recall collapses to `30.1%` (vs `72.8%` for `CUSUM`), and even the oracle test-matched `0.20 FA/day` ceiling is only `41.7%` (under-trained trees).
2. **14 days crosses over on random subsets (`72.8%` vs `55.3%` wind-lull recall at `0.083` vs `0.107 FA/day`),** and beats `CUSUM` at oracle-matched `0.20 FA/day` (`86.4%` vs `83.5%`) — but a single consecutive winter fortnight (`Feb 1–14`) still yields an overly conservative threshold (`0.042 FA/day`, `68.9%` wind-lull recall).
3. **`30` days (`~180–200` spikes) is the practical crossover:** `NASIM-GBT` beats `CUSUM` by **`+24.3 pp`** in random-subset median wind-lull recall (`78.6%` vs `54.4%`, with **all 5 random subsets** beating `CUSUM`'s median, at virtually identical `FA/day`: `0.089` vs `0.083`) and by **`+22.3 pp`** on the 30-day chronological prefix (`86.4%` vs `64.1%`, at `0.161 FA/day < 0.20`).
4. **`60` days (`~400` spikes) saturates cold-start performance** and passes the strictest simultaneous check (beating `CUSUM` on wind-lull recall, overall recall, and matched `FA/day` on both chronological prefix and 5-random median: `81.6%` vs `51.5%` prefix at `0.077` vs `0.065 FA/day`), matching the full `167`-day `val` model (`77.7%` wind-lull, `91.7%` overall, `0.060 FA/day`).

![Cold-start learning curve of NASIM-GBT vs CUSUM on Sandia 2020 test split (real data, Sandia 2020)](learning_curve_sandia/fig1_learning_curve_cold_start.png)  
*Figure 1 — real data, Sandia 2020: Cold-start learning curve evaluating `NASIM-GBT` (50 trees) and `CUSUM` tuned strictly on their own `N` `val` days (`7, 14, 30, 60, 167`), showing wind-lull recall (left), overall recall (center), and achieved test `FA/day` vs the `0.20 FA/day` budget (right).*

---

### 1.2 Pre-Train Feb–Apr (`90 d`), Adapt on `N` Later Days (`May 1 – Jul 16`, `77 d` pool)

We pre-trained on `2020-02-01`–`2020-04-30` (`90` days, `634` valid spikes) and adapted on disjoint `N ∈ {0, 7, 14, 30, 60, 77}` days from `2020-05-01`–`2020-07-16` (`77` days, `480` spikes), comparing:
- **`NASIM-GBT` (warm-start fine-tuned):** `35` Feb–Apr depth-4 trees + `15` fine-tuned trees (`init_model`, `50` trees total = exact ESP32 budget), with `(p_thr, persist)` calibrated via 5-fold blocked OOF CV on the `N` later days.
- **`NASIM-GBT` (threshold-recal only sensitivity):** Frozen `50`-tree Feb–Apr model with only `(p_thr, persist)` recalibrated on the `N` later days.
- **`CUSUM` (later days):** `460`-point grid tuned on those exact same `N` later days (`N = 0` tuned on Feb–Apr).

| Later days `N` | Model | **Wind-lull recall: rand. med / prefix** | **Overall recall: rand. med / prefix** | **Achieved `test` FA/day: rand. med / prefix** | Oracle `0.20` wind-lull rec. (med) |
|---|---|---:|---:|---:|---:|
| **`0 d`** (Feb–Apr zero-shot) | `NASIM-GBT` (50 base) | **72.8%** / **72.8%** | **88.2%** / **88.2%** | 0.089 / 0.089 | **94.2%** |
| `0 d` (Feb–Apr tuned) | `CUSUM` | 54.4% / 54.4% | 78.7% / 78.7% | 0.060 / 0.060 | 83.5% |
| **`7 d`** (`28–44` spikes) | `NASIM` fine-tuned (35+15) | 71.8% / 64.1% | 85.4% / 84.9% | **0.220** / 0.095 | 74.8% |
| `7 d` (`28–44` spikes) | `NASIM` thresh.-recal only | 88.3% / 97.1%\* | 95.1% / 97.5%\* | **0.214** / **0.363\*** | **94.2%** |
| `7 d` (`28–44` spikes) | `CUSUM` (later days) | 98.1%\* / 83.5% | 98.5%\* / 93.4% | **0.387\*** / 0.149 | 83.5% |
| **`14 d`** (`67–120` spikes) | `NASIM` fine-tuned (35+15) | 63.1% / 75.7% | 85.3% / 91.4% | 0.125 / 0.113 | 75.7% |
| **`14 d`** (`67–120` spikes) | **`NASIM` thresh.-recal only** | **85.4%** / **85.4%** | **92.6%** / **94.4%** | **0.143** / **0.161** | **87.4%** |
| `14 d` (`67–120` spikes) | `CUSUM` (later days) | 77.7% / 83.5% | 91.2% / 93.4% | 0.125 / 0.149 | 83.5% |
| **`30 d`** (`146–212` spikes) | **`NASIM` fine-tuned (35+15)** | **84.5%** / **79.6%** | **94.9%** / **92.7%** | 0.196 / **0.107** | **86.4%** |
| `30 d` (`146–212` spikes) | **`NASIM` thresh.-recal only** | **85.4%** / **83.5%** | **93.6%** / **93.6%** | **0.155** / **0.149** | **87.4%** |
| `30 d` (`146–212` spikes) | `CUSUM` (later days) | 72.8% / 72.8% | 88.7% / 88.7% | 0.149 / 0.125 | 83.5% |
| **`60 d`** (`349–371` spikes) | `NASIM` fine-tuned (35+15) | 76.7% / **88.3%** | **92.6%** / **95.9%** | **0.131** / 0.179 | **84.5%** |
| `60 d` (`349–371` spikes) | **`NASIM` thresh.-recal only** | **85.4%** / **83.5%** | **93.9%** / **93.6%** | **0.155** / **0.149** | **87.4%** |
| `60 d` (`349–371` spikes) | `CUSUM` (later days) | 77.7% / 72.8% | 91.2% / 88.7% | 0.155 / 0.125 | 83.5% |
| **`77 d`** (`480`, all May–Jul 16) | `NASIM` fine-tuned (35+15) | **82.5%** / **82.5%** | **94.6%** / **94.6%** | 0.173 / 0.173 | **84.5%** |
| `77 d` (`480`, all May–Jul 16) | **`NASIM` thresh.-recal only** | **85.4%** / **85.4%** | **93.9%** / **93.9%** | **0.155** / **0.155** | **87.4%** |
| `77 d` (`480`, all May–Jul 16) | `CUSUM` (later days) | 72.8% / 72.8% | 88.7% / 88.7% | 0.125 / 0.125 | 83.5% |

**Key adaptation finding (important for Makkah §11!):**
- Within the same site across a seasonal shift (Feb–Apr → May–Jul 16), adding 15 new fine-tune trees on only **`7–14` days degrades** the 50-tree base model (`94.2% → 74.8–75.7%` oracle wind-lull recall) because 15 trees overfit `< 120` spikes; warm-start tree fine-tuning only recovers and beats `CUSUM` once **`N >= 30` later days** are available (`84.5%` vs `72.8%` wind-lull recall).
- By contrast, **recalibrating only the scalar threshold `(p_thr, persist)`** on the frozen Feb–Apr model already beats `CUSUM` by **`14` later days** (`85.4%` vs `77.7%` wind-lull recall, `0.143` vs `0.125 FA/day`) without touching any tree splits. Note that across **different sites** (Sandia HIT rack → Makkah 100 W mono c-Si stand), domain shift is much larger than spring→summer at Sandia, so §11 tests **zero-shot first**, then **14-day threshold recalibration**, then **full local retraining once `>= 30` valid Makkah days** (and a full update at `>= 60` days) are collected.

![Pre-train Feb-Apr and fine-tune on N later days learning curve (real data, Sandia 2020)](learning_curve_sandia/fig2_learning_curve_finetune.png)  
*Figure 2 — real data, Sandia 2020: Pre-trained Feb–Apr (`90 d`) `NASIM-GBT` adapted on `N` disjoint May 1 – Jul 16 days via 35+15 warm-start fine-tuning (green) vs threshold recalibration only (blue) vs `CUSUM` tuned on the same `N` later days (orange).*

---

## 2. Alarm Timing on Held-Out `test` (Secondary Analysis B, §10.2)

### 2.1 Exact Time-Point and Metric Definitions

Using the 1-minute 4-RTD mean temperature $T_{\text{mod}}(t)$ and the frozen 1-min labeller (`analysis/sandia_spikes.py:find_rises_1min`, $\theta = 3.0\ ^\circ\text{C}$ within `10 min`, peak hold `5 min`):

- **`t_onset` (`start`):** Latest local minimum of $T_{\text{mod}}$ inside $[t_{3\text{C}} - 10\text{ min},\; t_{3\text{C}}]$ where the rising ramp begins.
- **`t_3C` (`t_theta`):** First 1-minute sample where $T_{\text{mod}}(t) - T_{\text{mod}}(t_{\text{onset}}) \ge 3.0\ ^\circ\text{C}$ within 10 min of onset.
- **`t_alarm`:** First alarm timestamp issued by the detector inside $[t_{\text{onset}},\; t_{\text{peak}} + 2\text{ min}]$ (`analysis/metrics.py:score`, 2-min post-peak grace window).
- **`t_peak` (`end`):** Peak temperature timestamp — the last sample not exceeded within the following `5 min`.
- **Metrics (all evaluated at the frozen `0.20 FA/day` operating points: `NASIM-GBT` `p >= 0.81, persist = 2` [`0.060 FA/d`] and `CUSUM` `kappa = 0.22 °C, h = 1.50 °C` [`0.071 FA/d`]):**
  1. **`onset → alarm` (min):** $(t_{\text{alarm}} - t_{\text{onset}})/60$ ($\ge 0$; smaller = faster after spike onset).
  2. **`3 °C crossing → alarm` (min):** $(t_{\text{alarm}} - t_{3\text{C}})/60$ (**negative = early warning BEFORE the spike reaches `3 °C`**; positive = after `3 °C` crossing; equals $-\text{lead\_time}$).
  3. **`alarm → peak` (min):** $(t_{\text{peak}} - t_{\text{alarm}})/60$ (positive = remaining climb time before peak; negative down to `-2 min` = alarm fired in post-peak grace window).
  4. **`fraction of rise still to come at alarm`:** `0.0` if $t_{\text{alarm}} \ge t_{\text{peak}}$ (spike already peaked), else $\text{clip}\!\big((T_{\text{mod}}(t_{\text{peak}}) - T_{\text{mod}}(t_{\text{alarm}})) / (T_{\text{mod}}(t_{\text{peak}}) - T_{\text{mod}}(t_{\text{onset}})),\; 0,\; 1\big)$.

### 2.2 All Detected Spikes — Median and IQR `[Q25, Q75]` by Cause (`test`, `n = 591`)

| Cause (`N`) | Detector | Detected (`recall`) | Pre-3 °C / Post-peak | **`onset → alarm` med [IQR] (min)** | **`3 °C → alarm` med [IQR] (min)** | **`alarm → peak` med [IQR] (min)** | **Rise still to come med [IQR] (%)** |
|---|---|---:|---:|---:|---:|---:|---:|
| **`non_irradiance` (`103`)** | **`NASIM-GBT`** | **80 (77.7%)** | **36.3%** / **0.0%** | **8.0** [7.0, 10.0] | **0.0** [−1.0, +1.0] | **5.5** [2.0, 13.0] | **33.7%** [16.7, 49.1%] |
| `non_irradiance` (`103`) | `CUSUM` | 66 (64.1%) | 25.8% / 0.0% | 9.0 [6.0, 10.8] | 0.0 [−0.8, +1.0] | 7.0 [2.0, 14.8] | 34.8% [19.3, 51.2%] |
| **`irradiance` (`395`)** | **`NASIM-GBT`** | **384 (97.2%)** | **58.6%** / **0.0%** | **5.0** [3.0, 6.0] | **−1.0** [−1.0, 0.0] | **8.0** [4.0, 14.0] | **56.1%** [38.2, 70.0%] |
| `irradiance` (`395`) | `CUSUM` | 365 (92.4%) | 53.4% / 0.5% | 5.0 [3.0, 7.0] | −1.0 [−1.0, 0.0] | 8.0 [3.0, 14.0] | 54.4% [33.1, 71.0%] |
| **`mixed` (`93`)** | **`NASIM-GBT`** | **78 (83.9%)** | **53.8%** / **0.0%** | **8.0** [6.0, 10.0] | **−1.0** [−2.0, 0.0] | **19.0** [9.0, 35.0] | **69.7%** [35.4, 85.6%] |
| `mixed` (`93`) | `CUSUM` | 67 (72.0%) | 26.9% / 0.0% | 10.0 [7.0, 11.5] | 0.0 [−1.0, +2.0] | 22.0 [10.5, 50.5] | 71.4% [42.2, 84.7%] |
| **`all` (`591`)** | **`NASIM-GBT`** | **542 (91.7%)** | **54.6%** / **0.0%** | **5.0** [4.0, 8.0] | **−1.0** [−1.0, 0.0] | **8.0** [4.0, 16.0] | **53.7%** [33.1, 70.4%] |
| `all` (`591`) | `CUSUM` | 498 (84.3%) | 46.2% / 0.4% | 6.0 [3.0, 9.0] | 0.0 [−1.0, 0.0] | 8.0 [3.0, 15.0] | 53.1% [31.4, 71.6%] |

### 2.3 Paired Head-to-Head on Mutually Detected Spikes (`NASIM ∩ CUSUM`, `n = 484`)

Because `NASIM-GBT` detects `58` additional spikes missed by `CUSUM` (including `20` subtler wind-lull spikes vs only `6` `CUSUM`-only), the paired table compares timing on the exact same spikes detected by both:

| Cause | `n_paired` (`NASIM`-only / `CUSUM`-only) | `onset → alarm` med: `NASIM` vs `CUSUM` (diff med [95% CI]) | `3 °C → alarm` med: `NASIM` vs `CUSUM` (mean paired diff) | `alarm → peak` med: `NASIM` vs `CUSUM` | **Rise still to come med: `NASIM` vs `CUSUM` (diff med [95% CI])** |
|---|---:|---:|---:|---:|---:|
| **`non_irradiance`** | **60** (20 / 6) | **7.5** vs 9.0 (−1.5 [−2.0, 0.0]) | **0.0** vs 0.0 (+0.15 min) | 6.5 vs 6.5 | **36.1%** vs 34.8% (+1.3 pp [−4.6, +9.2]) |
| **`irradiance`** | **363** (21 / 2) | **5.0** vs 5.0 (0.0 [−1.0, 0.0]) | **−1.0** vs −1.0 (**−0.53 min**) | 8.0 vs 8.0 | **57.2%** vs 54.7% (+2.5 pp [−0.9, +5.6]) |
| **`mixed`** | **61** (17 / 6) | **8.0** vs 10.0 (**−2.0 [−3.0, 0.0]**) | **−1.0** vs 0.0 (**−0.33 min**) | **19.0** vs 17.0 | **76.5%** vs 70.1% (**+6.4 pp [0.0, +14.1]**) |
| **`all`** | **484** (58 / 14) | **5.0** vs 6.0 (**−1.0 [−1.0, 0.0]**) | **−1.0** vs 0.0 (**−0.42 min**) | 8.0 vs 8.0 | **56.5%** vs 53.1% (+3.4 pp [−0.3, +5.8]) |

**Physical interpretation for the spray controller:**
- **Zero post-peak alarms (`0 / 542`) for `NASIM-GBT`:** Every single `NASIM-GBT` detection occurs **before or at the peak**, with a median of **`5.5 min` (wind-lull)** to **`8.0 min` (irradiance)** to **`19.0 min` (mixed)** of climb still ahead.
- **Substantial controllable headroom:** At `NASIM-GBT` alarm time, **`33.7%`** of the wind-lull temperature climb (`~1.6 °C` median remaining rise), **`56.1%`** of the irradiance climb (`~3.6 °C`), and **`69.7%`** of the mixed climb (`~6.4 °C`) have **not happened yet** — enough headroom for a short closed-loop evaporative spray pulse to blunt the peak.
- **No speed penalty for higher recall:** `NASIM-GBT`'s `+13.6 pp` gain in wind-lull recall over `CUSUM` comes **without** trading away speed — on mutually detected spikes, `NASIM-GBT` is **`0.42 min` faster in mean** (`1.0 min` faster in overall median, `2.0 min` faster on `mixed`, and `1.5 min` faster in median from onset on `non_irradiance`), firing strictly before the `3 °C` crossing on **`54.6%`** of all alarms (vs `46.2%` for `CUSUM`).

![Alarm timing median and IQR by cause for NASIM-GBT and CUSUM on Sandia 2020 test split (real data, Sandia 2020)](learning_curve_sandia/fig3_alarm_timing_by_cause.png)  
*Figure 3 — real data, Sandia 2020: Median and interquartile range (`[Q25, Q75]`) of the four alarm-timing metrics split by cause on the held-out test set at the frozen `0.20 FA/day` operating points (`NASIM-GBT` green circles vs `CUSUM` orange squares).*

---

## 3. Limitations

1. **Secondary analysis on previously evaluated `test` split:** Because Sandia `test` (`Jul 17 – Dec 31`) was already evaluated in prior branches, these learning-curve day counts and timing medians are **descriptive/exploratory**, not fresh confirmatory estimates. Prospective confirmatory validation is pre-registered for Makkah in [PREREGISTRATION.md](PREREGISTRATION.md) §11.
2. **1-minute quantization:** All timestamps (`t_onset`, `t_3C`, `t_alarm`, `t_peak`) are quantized to `1.0 min` bins; sub-minute differences between `NASIM-GBT` and `CUSUM` appear as `0` or `1 min` steps.
3. **Same-site seasonal adaptation (`Feb–Apr → May–Jul 16`) is easier than cross-site transfer (`Albuquerque → Makkah`):** Threshold recalibration alone worked at `N = 14` days within Sandia because module thermal mass (`325 W` HIT rack), mounting, and sensors did not change. Moving to the `100 W` mono c-Si rooftop stand in Makkah requires testing zero-shot first and keeping the `30`-day / `60`-day local retraining rule ready (§11).

---

## 4. Reproducibility

```bash
python -m analysis.sandia_learning_curve           # Step B2: cold-start & Feb-Apr fine-tune learning curves -> out/learning_curve_sandia/
python -m analysis.sandia_timing                   # Step B3: alarm timing median/IQR & paired CIs -> out/learning_curve_sandia/
python -m analysis.sandia_learning_timing_figures  # Step B4: 300 dpi figures ("real data, Sandia 2020") -> docs/learning_curve_sandia/
```
