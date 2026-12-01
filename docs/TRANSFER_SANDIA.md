# External Zero-Retraining Transfer Test — Sandia PSEL 2020

**Date:** `2026-12-01`  
**Branch:** `transfer-sandia` (created from `neon-audit`)  
**Pre-registration:** Frozen prior to accessing any Sandia data in [docs/PREREGISTRATION.md](PREREGISTRATION.md) §7 (commit `a512c7c`).  
**Data status:** All results and figures below are from **real outdoor PV field measurements (Sandia National Laboratories PSEL, Albuquerque, NM, calendar year 2020)**. `NASIM-GBT` was evaluated strictly **without retraining** using the frozen synthetic model exported in [export/c/generated/nasim_model_nowind.c](../export/c/generated/nasim_model_nowind.c).

---

## Executive Summary

- **Real-world thermal spikes are frequent and wind lulls are real:** Across 11 valid months (Feb–Dec 2020, `334.29` valid 12-h daytime days), the Sandia PSEL array experienced **1,705 valid natural spikes** ($\ge 3.0\ ^\circ\text{C}$ within 10 min), or **5.10 spikes/day** (`95% Poisson CI: 4.86–5.35/day`): **3.21/day irradiance-driven** (`62.9%`), **1.19/day non-irradiance** (`23.3%`), and **0.71/day mixed** (`13.8%`). **95.0%** of non-irradiance spikes (`377 / 397`) coincided with a wind-speed drop (median $\Delta v = -0.71\ \text{m/s}$, `66.8%` dropping $\ge 0.5\ \text{m/s}$ under clear-sky $G_{\text{ev}} \approx 1000\ \text{W/m}^2$).
- **Frozen `NASIM-GBT` does not transfer zero-shot:** Without retraining, `NASIM-GBT` **failed to qualify** (`val recall >= 0.90`) at every pre-registered false-alarm budget (`0.05` to `1.0 FA/day`, overall and per cause). At its frozen synthetic threshold (`p >= 0.98`), test-split performance was **F1 = 0.773**, **0.99 FA/day**, **80.7% overall recall** (`90.6%` irradiance, but only **41.7% non-irradiance**), and `+2.0 min` median lead.
- **Simple zero-training increment `CUSUM` transfers best:** With only the physically required $6\times$ rate scaling of $\kappa$ to °C/min, `CUSUM (0.18 °C/min, h = 1.5 °C)` was the **only detector to qualify at `0.5 FA/day`** and achieved **F1 = 0.945** on the held-out test half (`95.3%` recall: `97.0%` irradiance, `88.3%` non-irradiance, `95.7%` mixed; **0.23 FA/day**; **+1.0 min** median lead; **55%** rise remaining; full 11-month **F1 = 0.949** at `0.33 FA/day`). Even at its completely frozen synthetic setting (`0.12 °C/min, h = 2.0 °C`), `CUSUM` reached **F1 = 0.914** (`97.5%` recall, `0.56 FA/day`).
- **Root cause of `NASIM-GBT` failure:** Severe covariate shift between the 10-s synthetic Makkah training set and real 1-min Albuquerque data — most notably an **18.7× median inflation** in the frozen thermal-model feature `cusum_S` (`219.3` vs `11.7`), a `1.85×` wider background `rise_2m` tail (`p90 = +0.693` vs `+0.375 °C` crossing tree root splits at `0.506 °C`), high-altitude `kc` shift (`median 1.065` vs `0.884`), and sub-ambient radiative morning cooling (`excess_per_g p10 = -43.1` vs `+7.4`).

---

## 1. Dataset Facts, License, and Exclusions

### 1.1 Dataset and Instrumentation
- **Dataset:** Sandia National Laboratories, *"PV Module Operating Temperature Data"* (Driesse, Theristis, & Stein; technical report `SAND2023-01949`, April 2023).
- **Repository / DOI:** DuraMAT DataHub (`datahub.duramat.org/dataset/module-temperature`, migrated to `datahub-duramat.nlr.gov`), **DOI `10.21948/2204673`** (OSTI ID `2204673`), file `tmod_sample_data.nc` (`10,627,681` bytes, NetCDF-4/HDF5).
- **License check:** Publicly downloadable without login (`private = false` on DuraMAT DataHub; OSTI `availability = Public`; accompanying report `SAND2023-01949` carries **"Unlimited Release"** under U.S. DOE EERE SETO Award 38267 / contract DE-NA0003525 and describes the file as *"an open dataset for PV research"*). **However, no explicit SPDX or Creative Commons license identifier is declared** (`license_id = null`, `license_title = null`, `isopen = false` in DuraMAT metadata; no `license` global attribute in `tmod_sample_data.nc`). Raw files are therefore stored locally under `data/external/sandia/`, excluded via `.gitignore`, and **never committed or redistributed in git**.

| Parameter | Sandia PSEL 2020 (`tmod_sample_data.nc` / `SAND2023-01949`) | NASIM Makkah Target Rig (`config.py`) |
|---|---|---|
| Location & elevation | Albuquerque, NM (`35.0545° N`, `106.54° W`, `1660 m`) | Makkah (`21.42° N`, `39.83° E`, `277 m`) |
| Local standard time | `MST` (`UTC−7`, DST-free, `timezone = -7`) | `Asia/Riyadh` (`UTC+3`, DST-free) |
| Array mount & tilt | Open multi-row rack (`4.88 m` spacing), fixed **35°** tilt, `180°` S | Single steel stand, fixed **20°** tilt, `180°` S |
| Module technology | **325 W Panasonic HIT** (`mono` heterojunction, 96 cells, `1.674 m²`, $\eta_{\text{STC}} = 19.4\%$, white polymer backsheet) | **100 W BANINUAN** (`mono` c-Si, `0.648 m²`, $\eta_{\text{STC}} \approx 15.4\%$) |
| Irradiance sensor | Kipp & Zonen CMP11 POA thermopile pyranometer (cleaned 2×/wk) | PYR20 POA silicon pyranometer |
| Back-sheet sensors | **4× Omega SA1-RTD-4W** (2 upper, 2 lower modules; `T5 = mean(T1..T4)`) | **5× DS18B20** on one module |
| Ambient & wind | Climatronics 100093 aspirated (±0.1 °C); 102083 at **10 m** (±0.11 m/s) | BME280; no anemometer in Phase 1 |
| Sampling resolution | **1-minute averages** of 1 s / 5 s readings (527,041 rows, leap year 2020) | **10-second** instantaneous rows |

### 1.2 Exclusions and Data Quality (Pre-Registered in §7.2)
1. **Entire month of January 2020 excluded (`2020-01-01`–`2020-01-31`):** Inverters were shut down starting **15 Jan 2020** (causing open-circuit thermal elevation: daily peak back-of-module temperature jumped from `36.0–38.1 °C` on 13–14 Jan to `43.4–50.7 °C` on 15–20 Jan), followed by a complete RTD logging gap **20–30 Jan 2020** (`14,385` missing RTD minutes while modules were dismounted for indoor flash testing; `SAND2023-01949` §3). For completeness only, January contained `21.02` usable 12-h days and `76` valid spikes (`54` irradiance, `12` non-irradiance, `10` mixed); none enter any primary table or figure.
2. **Trailing timestamp outside 2020:** The single midnight sample `2021-01-01 00:00:00` is dropped (`527,041 → 527,040` rows).
3. **Daytime window and gap resets (`analysis/sandia_ingest.py`):** Restricted to `06:00:00`–`18:00:00` MST (`DAY_H = 12.0 h`, matching `config.DAY_START..DAY_END`). Across the **335 calendar days** of Feb–Dec 2020, **240,692 of 241,200** expected daytime 1-min rows are usable (**99.79% completeness**, **334.29 valid 12-h days**, **341 detector segments**). Only 8 days had short outages (`2020-02-27`: 498/720 rows; `2020-06-16`: 539/720; `2020-06-17`: 628/720; plus 5 days missing 1–5 minutes). Zero values fell outside physical range guards (`0..2000 W/m²`, `-40..120 °C`); `2` single-minute rows with only 3 of 4 RTDs were dropped to prevent partial-sensor step artifacts; `99.999%` of usable daytime rows had valid 10-m wind.
4. **Solar-elevation filter:** Spikes with onset $\cos\theta_z < 0.20$ at Albuquerque PSEL (`73` early-morning/late-afternoon rises out of `1,778`) are flagged `valid = False` (`sun too low`).

---

## 2. Natural Spike Statistics (Feb–Dec 2020)

Using the identical physical spike definition ($\ge 3.0\ ^\circ\text{C}$ rise within 10 min, 5-min peak hold; `median = 1, mean = 1` on 1-min averaged RTD means; frozen lag-model cause rule $U_{\text{eff}} = 35.0\ \text{W m}^{-2}\text{K}^{-1}$, $\tau = 6.3\ \text{min}$, $f_G \ge 2/3 \rightarrow \text{irradiance}$, $f_G \le 1/3 \rightarrow \text{non\_irradiance}$):

- **Total valid natural spikes (Feb–Dec 2020):** **1,705** (`302 / 335` days = `90.1%` had $\ge 1$ spike; max `23` spikes/day), plus `1,549` valid minor rises (`2.0–3.0 °C` in 10 min, neutral in scoring).
- **Overall rate:** **5.10 spikes/day** (`95% Poisson CI: 4.86–5.35/day`) = **3.21/day irradiance** (`3.02–3.41`), **1.19/day non-irradiance** (`1.07–1.31`), **0.71/day mixed** (`0.62–0.80`).

### 2.1 Monthly Natural Spike Rate by Cause

| Month (2020) | Cal. days | Valid 12-h days | Total spikes | Spikes / day | Irradiance (n) | Irr. / day | Non-irr. (n) | Non-irr. / day | Mixed (n) | Mixed / day |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `2020-01` *(excl.)* | 31 | *(21.02)* | *(76)* | *—* | *(54)* | *—* | *(12)* | *—* | *(10)* | *—* |
| `2020-02` | 29 | 28.69 | 162 | 5.65 | 113 | 3.94 | 25 | 0.87 | 24 | 0.84 |
| `2020-03` | 31 | 31.00 | 248 | 8.00 | 168 | 5.42 | 43 | 1.39 | 37 | 1.19 |
| `2020-04` | 30 | 30.00 | 224 | 7.47 | 134 | 4.47 | 62 | 2.07 | 28 | 0.93 |
| `2020-05` | 31 | 31.00 | 223 | 7.19 | 113 | 3.65 | 88 | **2.84** | 22 | 0.71 |
| `2020-06` | 30 | 29.62 | 132 | 4.46 | 67 | 2.26 | 46 | 1.55 | 19 | 0.64 |
| `2020-07` | 31 | 30.99 | 222 | 7.16 | 147 | 4.74 | 41 | 1.32 | 34 | 1.10 |
| `2020-08` | 31 | 30.99 | 147 | 4.74 | 104 | 3.36 | 18 | 0.58 | 25 | 0.81 |
| `2020-09` | 30 | 30.00 | 82 | 2.73 | 45 | 1.50 | 22 | 0.73 | 15 | 0.50 |
| `2020-10` | 31 | 31.00 | 62 | 2.00 | 24 | 0.77 | 23 | 0.74 | 15 | 0.48 |
| `2020-11` | 30 | 30.00 | 115 | 3.83 | 97 | 3.23 | 7 | 0.23 | 11 | 0.37 |
| `2020-12` | 31 | 31.00 | 88 | 2.84 | 60 | 1.94 | 22 | 0.71 | 6 | 0.19 |
| **Feb–Dec ALL** | **335** | **334.29** | **1,705** | **5.10** | **1,072** | **3.21** | **397** | **1.19** | **236** | **0.71** |

Seasonal structure matches New Mexico climatology: spring (`Mar–May`, `7.19–8.00/day`) combines broken clouds with Albuquerque's spring wind season, driving the non-irradiance peak in April (`2.07/day`) and May (`2.84/day`); July (`7.16/day`) reflects North American monsoon convective clouds (`4.74/day` irradiance); and clear calm autumn skies (`Sep–Oct`) drop to `2.00–2.73/day`.

### 2.2 Cause Characteristics and Wind Description of Non-Irradiance Spikes

| Cause | n (share) | Rate / day | Size °C, med (IQR) | Dur. min, med | Max rate °C/min | $\Delta G$ med (W/m²) | $\Delta T_{\text{air}}$ med (°C) | $v_{\text{pre}}$ med (m/s) | $v_{\text{ev}}$ med (m/s) | $v_{\min}$ med (m/s) | $\Delta v$ med (IQR, m/s) | Wind drop (`< 0`) | Drop `≥ 0.5 m/s` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `irradiance` | 1,072 (62.9%) | 3.21 | 6.32 (4.39–9.87) | 13.0 | 1.10 | +387.9 | +0.71 | 2.41 | 2.28 | 1.27 | −0.11 (−0.45 to +0.21) | 57.8% | 21.9% |
| **`non_irradiance`** | **397 (23.3%)** | **1.19** | **4.01 (3.40–5.01)** | **11.0** | **0.70** | **+18.6** | **+0.53** | **2.67** | **1.90** | **0.84** | **−0.71 (−1.16 to −0.39)** | **95.0%** | **66.8%** |
| `mixed` | 236 (13.8%) | 0.71 | 8.18 (4.71–16.41) | 26.0 | 0.66 | +148.6 | +1.02 | 1.84 | 1.51 | 0.57 | −0.31 (−0.68 to +0.03) | 72.0% | 35.6% |
| `all` | 1,705 (100%) | 5.10 | 5.64 (3.97–9.39) | 13.0 | 0.89 | +278.1 | +0.70 | 2.41 | 2.06 | 1.00 | −0.27 (−0.68 to +0.10) | 68.4% | 34.3% |

- **Physical mechanism of non-irradiance spikes:** Nearly all non-irradiance events (`379 / 397 = 95.5%`) occur under steady, near-peak irradiance (`|dG| < 100 W/m²`, median $G_{\text{ev}} = 1004.8\ \text{W/m}^2$, $\Delta G = +17.8\ \text{W/m}^2$) with modest air-temperature drift (`+0.53 °C`), while 10-m wind drops sharply from median `2.67` to `1.90 m/s` (minimum `0.84 m/s`, `82.4% < 1.5 m/s`, median relative drop `26%`; compared with the overall daytime $G \ge 200$ baseline median wind of `2.07 m/s`). **95.5%** (`362 / 379`) of these steady-irradiance events exhibit a negative wind change (`d_wind < 0`), confirming **convective wind lulls** as the physical driver of real non-irradiance thermal spikes.
- **Minor cause-rule edge case (`18 / 397 = 4.5%`):** Eighteen long climbs (`dG >= 100 W/m²`, median duration `71.5 min`, median size `17.31 °C`, `66.7%` starting before `09:00` MST — morning warm-ups and post-storm recoveries) also scored $f_G \le 1/3$ because `events._describe` compares event-mean $G_{\text{ev}}$ (not peak $G$) against total end-to-end $\Delta T$ while wind also drops (median $\Delta v = -1.39\ \text{m/s}$). All primary tables keep the frozen pre-registered cause rule unchanged.
- **Cause sensitivity checks:**
  - Varying $(f_{\text{non}}, f_{\text{irr}})$ over `[(0.25, 0.75), (1/3, 2/3), (0.40, 0.60), (0.50, 0.50)]` yields `(irradiance, non_irradiance, mixed)` = `(997, 331, 377)`, **`(1072, 397, 236)`** *(frozen)*, `(1121, 471, 113)`, and `(1190, 515, 0)`.
  - Fitting steady-state Faiman to Sandia's 94,503 calm-irradiance rows (`G >= 400 W/m²`, 10-min `G` range `<= 40 W/m²`) gives $u_0 = 29.44\ \text{W m}^{-2}\text{K}^{-1}$, $u_1 = 2.94\ \text{W s m}^{-3}\text{K}^{-1}$ (10-m wind), giving $U_{\text{eff}} = 35.44\ \text{W m}^{-2}\text{K}^{-1}$ at median wind `2.04 m/s` — virtually identical to frozen `config.CAUSE_U_EFF = 35.0` (relabelling only `6 / 1,705` spikes: `1,066` irr, `403` non-irr, `236` mixed).
  - Adding a 3-min centred median filter before labelling reduces valid spikes from `1,705` to `1,460` (`981` irr, `277` non-irr, `202` mixed) by clipping short wind-lull peaks.

![Monthly natural spike rates and wind-speed changes during spikes (real data, Sandia 2020)](transfer_sandia/fig1_monthly_spikes_and_wind.png)  
*Figure 1 — real data, Sandia 2020: Left, monthly natural valid spike rate per 12-h daytime day split by cause (January 2020 excluded due to inverter shutdown from 15 Jan and 20–30 Jan logging gap). Right, 10-m wind-speed change ($\Delta v = \bar{v}_{\text{ev}} - \bar{v}_{\text{pre}}$) across spike causes, showing a wind drop in 95% of non-irradiance spikes.*

---

## 3. Adapting NASIM Features and Baselines to 1-Minute Resolution (No Retraining)

`NASIM-GBT` was evaluated strictly without retraining by parsing and running the exact frozen 50-tree ensemble in [export/c/generated/nasim_model_nowind.c](../export/c/generated/nasim_model_nowind.c) (trained on synthetic 10-s Makkah hard-variant seed 5; verified to `< 1e-14` maximum absolute probability difference against the `gcc`-compiled C function in [tests/test_sandia_transfer.py](../tests/test_sandia_transfer.py)). Every change required to compute its 10 features and alarm rules at 1-min resolution is listed explicitly below:

| Component / Feature | 10-s Makkah (`detect/features.py`) | 1-min Sandia (`analysis/sandia_transfer.py`) | Rationale / Physical Effect |
|---|---|---|---|
| Sampling period `DT_S` | `10.0 s` | `60.0 s` | Native resolution of Sandia PSEL dataset |
| Temperature pre-filter `MEDIAN_N` | `3` samples (`30 s` causal median) | `1` sample (disabled; `3` checked in sensitivity) | Sandia 1-min averages already integrate 1–5 s RTD samples; a 3-sample median at 1 min would create a 3-min lag filter |
| Window lengths `(N2, N5, N10)` | `(12, 30, 60)` samples | `(2, 5, 10)` samples | Exact `2`, `5`, and `10 min` physical windows preserved |
| Warm-up & post-alarm silence | `62` & `60` samples (`10.3` & `10 min`) | `10` & `10` samples (`10` & `10 min`) | Exact `10 min` warm-up and silence preserved |
| `rise_2m`, `rise_5m`, `rise_10m` | `T[k] - T[k - {12,30,60}]` (°C) | `T[k] - T[k - {2,5,10}]` (°C) | Identical physical units and horizons |
| `g_change_2m` | `(G[k]-G[k-12]) / max(G[k-12], 50)` | `(G[k]-G[k-2]) / max(G[k-2], 50)` | Identical 2-min relative POA change |
| `g_range_10m` | `(max - min) / max(G, 50)` over 61 10-s rows | `(max - min) / max(G, 50)` over 11 1-min rows | Same 10-min span; sub-minute cloud spikes smoothed by 1-min averaging |
| `cos_zenith`, `kc` | Makkah (`21.42°N, 39.83°E, UTC+3, 20° tilt`) | Sandia PSEL (`35.0545°N, -106.54°W, UTC−7, 35° tilt, 180° az`) | Required for physically meaningful solar zenith and clear-sky POA at Albuquerque |
| `excess_per_g` | `(T - Ta) / max(G, 50) * 1000` | Unchanged formula | Identical units (`°C / (kW/m²)`); reflects site/module thermal difference |
| `cusum_d` | `thermal.step(dt=10 s)`, `a_res=1-exp(-10/1800)`, frozen Makkah params | `thermal.step(dt=60 s)`, `a_res=1-exp(-60/1800)`, **same frozen Makkah params** | Exact continuous-time step and 30-min EWMA at `dt = 60 s`; `C, A, u0, u1, v_const` NOT refit |
| `cusum_S` | `S = max(0, S + d - 0.2)` per 10-s step | `S = max(0, S + 6.0*(d - 0.2))` per 1-min step (`1.0×` checked in sensitivity) | Exact piecewise-constant integral of six 10-s steps; preserves `°C·(10-s sample)` tree split units |
| `GBT_PERSIST` | `2` samples (`20 s`) | `1` sample (`60 s`; `persist = 2` checked in sensitivity) | One 1-min average already spans $3\times$ the 20-s persistence window at 10 s |
| Increment `CUSUM` baseline $\kappa$ | `{0.005..0.08} °C / 10-s sample` | Scaled $6\times$: `{0.03, 0.06, 0.12, 0.18, 0.30, 0.48} °C/min`; `h` unchanged (`0.2..3.0 °C`) | Preserves exact physical drift allowance in °C/min and accumulated rise in °C |

---

## 4. Zero-Retraining Detector Comparison

Valid Feb–Dec 2020 days (`335` days) were split strictly chronologically 50% / 50% by whole local days:
- **Calibration / threshold-selection half (`val`):** `2020-02-01` to `2020-07-16` (`167` days, `1,114` valid spikes: `677` irradiance, `294` non-irradiance, `143` mixed). Selects scalar operating thresholds only — **zero model retraining**.
- **Held-out test half (`test`):** `2020-07-17` to `2020-12-31` (`168` days, `591` valid spikes: `395` irradiance, `103` non-irradiance, `93` mixed). Scored once with 95% whole-day percentile bootstrap CIs (`n = 2000`, `seed = 0`).

### 4.1 Zero-Shot Frozen Operating Points (Zero Site Calibration)

Evaluating the exact synthetic operating points from `export/c/generated/nasim_tuned.h` (`NASIM p >= 0.98`, `Threshold 2.7 °C`, `CUSUM 0.12 °C/min / h = 2.0 °C`) and nominal defaults (`Threshold 3.0 °C`, `Short-window slope 0.50 °C/2m`, `dG/dt 100 W/m²/2m`) on the held-out test half (`n = 591` spikes):

| Detector (frozen zero-shot setting) | TP / FN / FP | Precision | Recall (95% CI) | F1 (95% CI) | FA / day (95% CI) | Lead min (95% CI) | Delay min | Rec. irr / non-irr / mix | Full 11-mo F1 (FA/d) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Threshold (fixed 3.0)` | 535 / 56 / 16 | 0.971 | 0.905 (0.878–0.932) | 0.937 (0.919–0.954) | 0.10 (0.05–0.15) | 0.0 (−1.0–0.0) | 9.0 | 0.881 / 0.922 / 0.989 | 0.919 (0.15) |
| `Threshold (synthetic 2.7 °C)` | 544 / 47 / 51 | 0.914 | 0.920 (0.894–0.946) | 0.917 (0.898–0.936) | 0.30 (0.21–0.39) | 0.0 (0.0–0.0) | 8.0 | 0.894 / 0.951 / 1.000 | 0.913 (0.38) |
| **`CUSUM (synthetic 0.12/2.0)`** | **576 / 15 / 94** | **0.860** | **0.975 (0.961–0.987)** | **0.914 (0.892–0.932)** | **0.56 (0.42–0.70)** | **0.0 (0.0–0.0)** | **6.0** | **0.975 / 0.951 / 1.000** | **0.928 (0.66)** |
| `Short-window slope (0.50 °C/2m)` | 589 / 2 / 1,798 | 0.247 | 0.997 (0.992–1.000) | 0.396 (0.352–0.438) | 10.70 (10.04–11.37) | +3.0 (3.0–4.0) | 2.0 | 0.995 / 1.000 / 1.000 | 0.481 (10.87) |
| `dG/dt (100 W/m²/2m)` | 378 / 213 / 449 | 0.457 | 0.640 (0.579–0.696) | 0.533 (0.495–0.566) | 2.67 (2.21–3.18) | +3.0 (3.0–4.0) | 2.0 | 0.828 / **0.029** / 0.516 | 0.526 (3.15) |
| **`NASIM-GBT (synthetic p≥0.98)`** | **477 / 114 / 166** | **0.742** | **0.807 (0.766–0.846)** | **0.773 (0.738–0.803)** | **0.99 (0.76–1.23)** | **+2.0 (2.0–2.0)** | **4.0** | **0.906 / 0.417 / 0.817** | **0.772 (1.38)** |

*(Note: `Threshold (fixed 3.0)` misses `9.5%` of spikes because causal `rise_10m = T[k] - T[k-10]` compares endpoints 10 min apart, whereas the offline spike definition checks `T[k] - min(T[k-10..k]) >= 3.0`, which fires when temperature cools first and then jumps $\ge 3.0\ ^\circ\text{C}$ within $< 10\ \text{min}$.)*

### 4.2 Best Validation-F1 Operating Points and Paired Bootstrap Differences (Test Split)

Selecting each detector's single best-F1 scalar threshold on `val` (still zero model retraining) and scoring on `test`:

| Detector | Val-selected setting | Test F1 (95% CI) | Test Recall | Test FA / day | Test Lead min | Test Delay min | Rec. irr / non-irr / mix | Paired `NASIM − this` (F1, FA/d, rec_non_irr) |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **`CUSUM`** | **`(0.18, 1.5)`** | **0.945 (0.930–0.958)** | **0.953** | **0.23** | **+1.0** | **6.0** | **0.970 / 0.883 / 0.957** | **ΔF1 −0.172 [−0.206, −0.139]; ΔFA +0.76 [+0.52, +1.01]; Δrec_non −0.466 [−0.568, −0.370]** |
| `Threshold (fixed 3.0)` | `3.0` | 0.937 (0.919–0.954) | 0.905 | 0.10 | 0.0 | 9.0 | 0.881 / 0.922 / 0.989 | *(reference)* |
| `Threshold (tuned)` | `2.8` | 0.932 (0.914–0.948) | 0.919 | 0.18 | 0.0 | 8.0 | 0.891 / 0.951 / 1.000 | ΔF1 −0.160 [−0.201, −0.122]; ΔFA +0.81 [+0.58, +1.05]; Δrec_non −0.535 [−0.646, −0.427] |
| `Short-window slope` | `1.10 °C` | 0.825 (0.794–0.852) | 0.871 | 0.85 | +2.0 | 4.0 | 0.939 / 0.835 / 0.624 | ΔF1 −0.053 [−0.082, −0.022]; ΔFA +0.15 [−0.08, +0.38]; Δrec_non −0.417 [−0.538, −0.294] |
| **`NASIM-GBT`** | **`p ≥ 0.98`** | **0.773 (0.738–0.803)** | **0.807** | **0.99** | **+2.0** | **4.0** | **0.906 / 0.417 / 0.817** | *(reference for paired diffs)* |
| `Irradiance step (dG/dt)` | `150 W/m²` | 0.564 (0.517–0.604) | 0.580 | 1.68 | +3.0 | 1.0 | 0.765 / 0.019 / 0.419 | ΔF1 +0.209 [+0.171, +0.250]; ΔFA −0.69 [−1.05, −0.36]; Δrec_non +0.397 [+0.292, +0.500] |

![Held-out test day 2020-09-11 showing irradiance and wind-lull spikes with detector alarms (real data, Sandia 2020)](transfer_sandia/fig2_example_day.png)  
*Figure 2 — real data, Sandia 2020: Held-out test day `2020-09-11`, featuring two morning irradiance-driven spikes (`08:28`, `08:51`) followed by three clear-sky wind-lull spikes (`09:39`, `10:29`, `11:27`). `dG/dt` is completely blind to all three wind-lull spikes; frozen `NASIM-GBT` misses two of the three wind-lull spikes; `CUSUM` catches four of five spikes cleanly with zero false alarms; `Threshold` catches all five later in the rise.*

### 4.3 Matched False-Alarm Rate Comparison (Overall and Split by Cause)

Following the pre-registered procedure (§7.5), each detector selects on `val` the setting with longest median lead time satisfying `val FA_per_day <= budget` and `val recall >= 0.90`. When no setting reaches `val recall >= 0.90` under the budget, the table explicitly marks `no` and reports the highest-recall setting available under that budget (`diag`) so performance is never hidden behind blank dashes.

#### Overall (all 591 test spikes)

| Val FA budget (/day) | Detector | Qualifies (`val rec ≥ 0.90`)? | Setting (chosen or best-rec diag) | Val FA / day | Val recall | Test FA / day | Test recall | Test lead min | Full 11-mo FA / day (rec) |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|
| **0.20** *(primary)* | `Threshold (tuned)` | no | *diag:* `3.1` | 0.18 | 0.813 | 0.10 | 0.858 | −1.0 | 0.14 (0.829) |
| **0.20** | `CUSUM` | no | *diag:* `(0.18, 2.5)` | 0.16 | 0.646 | 0.11 | 0.690 | −1.0 | 0.13 (0.662) |
| **0.20** | `Short-window slope` | no | *diag:* `1.50` | 0.17 | 0.648 | 0.09 | 0.633 | +1.0 | 0.13 (0.643) |
| **0.20** | `Irradiance step (dG/dt)` | no | *none ≤ 0.20* | — | — | — | — | — | — |
| **0.20** | **`NASIM-GBT`** | **no** | *diag:* `0.998` | 0.01 | 0.005 | 0.00 | **0.005** | −6.0 | 0.00 (0.005) |
| **0.50** | **`CUSUM`** | **YES** | **`(0.18, 1.5)`** | **0.43** | **0.965** | **0.23 (0.15–0.30)** | **0.953 (0.933–0.969)** | **+1.0 (1.0–1.0)** | **0.33 (0.961)** |
| **0.50** | `Threshold (tuned)` | no | *diag:* `2.7` | 0.45 | 0.891 | 0.30 | 0.920 | 0.0 | 0.38 (0.901) |
| **0.50** | `Short-window slope` | no | *diag:* `1.35` | 0.40 | 0.736 | 0.23 | 0.724 | +1.0 | 0.31 (0.732) |
| **0.50** | `Irradiance step (dG/dt)` | no | *diag:* `400` | 0.42 | 0.246 | 0.26 | 0.257 | +2.0 | 0.34 (0.250) |
| **0.50** | **`NASIM-GBT`** | **no** | *diag:* `0.995` | 0.29 | 0.497 | 0.13 | **0.572** | +1.0 | 0.21 (0.523) |
| **1.00** | **`Threshold (tuned)`** | **YES** | **`2.4`** | **0.82** | **0.911** | **0.69 (0.56–0.83)** | **0.929 (0.905–0.953)** | **0.0 (0.0–0.0)** | **0.76 (0.917)** |
| **1.00** | **`CUSUM`** | **YES** | **`(0.30, 0.75)`** | **0.69** | **0.901** | **0.43 (0.32–0.55)** | **0.880 (0.845–0.909)** | **+1.0 (1.0–1.0)** | **0.56 (0.894)** |
| **1.00** | `Short-window slope` | no | *diag:* `1.25` | 0.75 | 0.797 | 0.38 | 0.783 | +1.0 | 0.57 (0.792) |
| **1.00** | `Irradiance step (dG/dt)` | no | *diag:* `300` | 0.81 | 0.349 | 0.51 | 0.404 | +2.0 | 0.66 (0.368) |
| **1.00** | **`NASIM-GBT`** | **no** | *diag:* `0.99` | 0.67 | 0.671 | 0.38 | **0.712** | +1.0 | 0.53 (0.685) |

*(At `0.05` and `0.10 FA/day`, no detector qualifies at ≥ 90% recall; best test recall at `0.10 FA/day` is `CUSUM` 59.2%, `Threshold` 58.9%, `Short-window slope` 54.5% (+1.0 min lead), `NASIM-GBT` 0.5%, `dG/dt` none. Notice at the exact same test false-alarm rate of `0.38 FA/day` under the `1.0` budget, `Short-window slope (1.25)` beats frozen `NASIM-GBT (0.99)` on recall: `78.3%` vs `71.2%` overall and `59.2%` vs `28.2%` on non-irradiance spikes!)*

#### Split by Cause (Test Split: `n_irr = 395`, `n_non_irr = 103`, `n_mixed = 93`)

| Val FA budget | Cause | Detector | Qualifies (`≥ 0.90`)? | Setting | Test FA / day | Test recall | Test lead min (95% CI or diag) |
|---:|---|---|---|---:|---:|---:|---:|
| **0.50** | `irradiance` | **`CUSUM`** | **YES** | **`(0.18, 1.5)`** | **0.23** | **0.970** | **+1.0 (1.0 to 1.0)** |
| 0.50 | `irradiance` | `Threshold (tuned)` | no | *diag:* `2.7` | 0.30 | 0.894 | −1.0 |
| 0.50 | `irradiance` | `Short-window slope` | no | *diag:* `1.35` | 0.23 | 0.853 | +1.0 |
| 0.50 | `irradiance` | `NASIM-GBT` | no | *diag:* `0.995` | 0.13 | 0.711 | +1.0 |
| 0.50 | `irradiance` | `Irradiance step (dG/dt)` | no | *diag:* `400` | 0.26 | 0.352 | +2.0 |
| **0.50** | `non_irradiance` | **`Threshold (tuned)`** | **YES** | **`2.7`** | **0.30** | **0.951** | **0.0 (0.0 to 0.0)** |
| **0.50** | `non_irradiance` | **`CUSUM`** | **YES** | **`(0.18, 1.5)`** | **0.23** | **0.883** | **0.0 (0.0 to 1.0)** |
| 0.50 | `non_irradiance` | `Short-window slope` | no | *diag:* `1.35` | 0.23 | 0.466 | +1.0 |
| 0.50 | `non_irradiance` | **`NASIM-GBT`** | **no** | *diag:* `0.995` | 0.13 | **0.165** | 0.0 |
| 0.50 | `non_irradiance` | `Irradiance step (dG/dt)` | no | *diag:* `400` | 0.26 | 0.019 | −28.5 |
| **0.50** | `mixed` | **`Threshold (tuned)`** | **YES** | **`2.8`** | **0.18** | **1.000** | **0.0 (0.0 to 1.0)** |
| **0.50** | `mixed` | **`CUSUM`** | **YES** | **`(0.18, 1.5)`** | **0.23** | **0.957** | **0.0 (0.0 to 1.0)** |
| 0.50 | `mixed` | `Short-window slope` | no | *diag:* `1.35` | 0.23 | 0.462 | 0.0 |
| 0.50 | `mixed` | `NASIM-GBT` | no | *diag:* `0.995` | 0.13 | 0.430 | +1.0 |
| 0.50 | `mixed` | `Irradiance step (dG/dt)` | no | *diag:* `400` | 0.26 | 0.118 | −17.0 |
| **1.00** | `irradiance` | **`CUSUM`** | **YES** | **`(0.30, 0.75)`** | **0.43** | **0.944** | **+1.0 (1.0 to 2.0)** |
| 1.00 | `irradiance` | `Threshold (tuned)` | no | *diag:* `2.4` | 0.69 | 0.904 | 0.0 |
| 1.00 | `irradiance` | `Short-window slope` | no | *diag:* `1.25` | 0.38 | 0.896 | +1.0 |
| 1.00 | `irradiance` | `NASIM-GBT` | no | *diag:* `0.99` | 0.38 | 0.828 | +2.0 |
| 1.00 | `irradiance` | `Irradiance step (dG/dt)` | no | *diag:* `300` | 0.51 | 0.544 | +2.0 |
| **1.00** | `non_irradiance` | **`Threshold (tuned)`** | **YES** | **`2.4`** | **0.69** | **0.961** | **+1.0 (0.0 to 1.0)** |
| **1.00** | `non_irradiance` | **`CUSUM`** | **YES** | **`(0.18, 1.5)`** | **0.23** | **0.883** | **0.0 (0.0 to 1.0)** |
| 1.00 | `non_irradiance` | `Short-window slope` | no | *diag:* `1.25` | 0.38 | 0.592 | +2.0 |
| 1.00 | `non_irradiance` | **`NASIM-GBT`** | **no** | *diag:* `0.99` | 0.38 | **0.282** | +1.0 |
| 1.00 | `non_irradiance` | `Irradiance step (dG/dt)` | no | *diag:* `300` | 0.51 | 0.019 | −28.5 |

![Matched false-alarm recall and median lead time by cause on held-out test days (real data, Sandia 2020)](transfer_sandia/fig3_matched_far_by_cause.png)  
*Figure 3 — real data, Sandia 2020: Test-split Pareto frontiers of highest recall (top row) and longest median lead time before the 3 °C crossing (bottom row; solid = recall ≥ 0.90, open/dotted = recall ≥ 0.70) against false alarms per 12-h day, split into all spikes, irradiance-driven spikes, and non-irradiance wind-lull spikes. Vertical dotted/dashed lines mark 0.2 and 0.5 FA/day.*

### 4.4 Robustness Across Pre-Registered Sensitivities

None of the four pre-registered sensitivities alters the negative transfer verdict for frozen `NASIM-GBT`:

| Sensitivity variant | `NASIM-GBT (p ≥ 0.98)` Test F1 | Test Recall (irr / non-irr) | Test FA / day | Test Lead min | Qualifies at `≤ 1.0 FA/day`? |
|---|---:|---:|---:|---:|---|
| Primary (`persist = 1`, `median = 1`, `cusum_S × 6`, `0 s` pre-grace) | 0.773 | 0.807 (0.906 / 0.417) | 0.99 | +2.0 | No (fails at all budgets) |
| `-1 min` pre-onset matching grace (`[-60 s, peak + 2 min]`) | 0.774 | 0.807 (0.906 / 0.417) | 0.98 | +2.0 | No (`dG/dt` irr rec `35.5%` at 0.5 FA/d) |
| `persist = 2` (2 consecutive 1-min samples) | 0.821 | 0.751 (0.851 / 0.359) | 0.27 | +1.0 | No (still beaten by `CUSUM` F1 `0.945` at `0.23 FA/d`) |
| `MEDIAN_N = 3` (3-min causal median filter) | 0.786 | 0.788 (0.876 / 0.427) | 0.76 | +1.0 | No |
| Unscaled `cusum_S` (`scale = 1.0` instead of `6.0`) | 0.760 | 0.810 (0.911 / 0.417) | 1.14 | +2.0 | No |

---

## 5. Pre-Registered Verdict and Domain-Shift Diagnosis (§7.6)

> **Verdict:** In accordance with our pre-registered reporting commitment ([docs/PREREGISTRATION.md](PREREGISTRATION.md) §7.6), **synthetic-trained `NASIM-GBT` does not transfer zero-shot across sites, module technologies, and sampling resolutions**. Without retraining, it fails to qualify (`recall >= 0.90`) at every matched false-alarm budget up to `1.0 FA/day`, misses `58%–83%` of real wind-lull (`non_irradiance`) spikes at `p = 0.98–0.995`, and is outperformed decisively by zero-training increment `CUSUM` (`F1 = 0.945` vs `0.773`, `0.23` vs `0.99 FA/day`, `+1.0 min` lead). Until site-specific field training data exist, simple zero-training physics detectors (`CUSUM` and `Threshold`) are the superior operational baseline.

Comparing feature quantiles between synthetic 10-s Makkah training data (`seed = 5`, hard variant) and real 1-min Sandia 2020 data exposes four specific covariate shifts that break the frozen decision-tree splits:

| Feature | Synth. Makkah `p10 / p50 / p90` | Sandia 2020 all `p10 / p50 / p90` | Sandia spike onset `p50 / p90` | Mechanism breaking frozen trees |
|---|---:|---:|---:|---|
| `rise_2m` (°C) | −0.325 / +0.025 / **+0.375** | −0.666 / +0.044 / **+0.693** | +0.646 / +1.968 | **1.85× wider** background tail repeatedly crosses Tree 0 root split (`rise_2m > 0.506 °C`) |
| `rise_5m` (°C) | −0.737 / +0.062 / +0.862 | −1.309 / +0.109 / +1.398 | +1.248 / +3.732 | Stronger real-world 5-min background variability |
| `rise_10m` (°C) | −1.362 / +0.125 / +1.600 | −2.176 / +0.203 / +2.396 | +1.108 / +3.622 | 1.5× wider 10-min background range |
| `g_change_2m` | −0.048 / 0.000 / +0.051 | −0.070 / +0.001 / +0.069 | +0.009 / +0.539 | Similar bulk; irradiance spikes drive large upper tail |
| `g_range_10m` | 0.032 / 0.101 / 0.567 | 0.010 / 0.097 / 0.679 | 0.415 / 0.894 | Comparable 10-min variability |
| `kc` | 0.120 / **0.884** / **0.980** | 0.227 / **1.065** / **1.294** | 1.073 / 1.278 | At `1660 m` altitude, sea-level Meinel clear-sky underpredicts POA → `kc > 0.968` almost all day |
| `cos_zenith` | 0.021 / 0.488 / 0.721 | 0.129 / 0.549 / **0.899** | 0.730 / 0.940 | Full-year summer sun exceeds winter-only Makkah synthetic range |
| `excess_per_g` | **+7.45** / +24.20 / +28.74 | **−43.12** / +22.92 / +31.73 | +23.70 / +30.57 | Cold clear-sky IR cooling pulls module below $T_{\text{amb}}$ in early mornings (absent in simulator) |
| `cusum_d` (°C) | −0.891 / −0.003 / +0.873 | **−1.944** / −0.139 / **+1.529** | +0.314 / +1.891 | **2× wider** dynamic thermal-model error (frozen Makkah `C, u0, u1` + unmodelled sky IR loss) |
| `cusum_S` (°C·10s) | 0.0 / **11.7** / **252.6** | 0.0 / **219.3** / **1118.6** | 345.2 / 1087.5 | **18.7× median shift** saturates frozen `cusum_S` tree thresholds (`12.5`, `29.3`) during background |

![NASIM feature distribution shift between synthetic training data and Sandia 2020 (real data, Sandia 2020)](transfer_sandia/fig4_feature_shift.png)  
*Figure 4 — real data, Sandia 2020: Feature quantiles (10th–90th percentile bar, median marker) comparing the synthetic 10-s Makkah training set against real 1-min Sandia 2020 data (all valid daytime rows and spike-onset medians). Severe shifts in `cusum_S`, `cusum_d`, `kc`, `excess_per_g`, and background `rise_2m` explain why frozen tree splits miscalibrate without site retraining.*

---

## 6. Limitations

1. **Different module technology, geometry, and mounting:** Sandia PSEL monitors centrally located `325 W` Panasonic HIT heterojunction modules (`1.674 m²`, 96 cells, $\eta = 19.4\%$) on a utility-scale open multi-row rack (`4.88 m` row spacing), whereas NASIM targets a single `100 W` mono c-Si module (`0.648 m²`) on a standalone rooftop stand. Thermal capacitance, convective boundary layers, and back-sheet heat loss ($u_0 = 29.44, u_1 = 2.94$ vs assumed $25.0, 6.84$) differ materially.
2. **1-minute averages vs 10-second sampling:** One-minute averaging quantizes all delays and lead times to 1-min increments (masking sub-minute early-warning differences of 20–50 s), attenuates sub-minute cloud ramps in `g_range_10m` and `dG/dt`, requires disabling the 3-sample (`30 s`) median pre-filter (`MEDIAN_N = 1`), and changes persistence from `20 s` (`2 × 10 s`) to `60 s` (`persist = 1`).
3. **Different climate, elevation, and tilt:** Albuquerque (`35.05° N`, `1660 m` elevation, `35°` tilt) is a high-altitude semi-arid climate with freezing winter mornings (`T_air` down to `−9.9 °C`), strong down-welling IR sky cooling (`104–411 W/m²`), gusty spring winds, and July monsoon clouds — markedly different from low-altitude hot-dry Makkah (`21.42° N`, `277 m`, `20°` tilt). The Meinel clear-sky model in `detect/features.py` has no altitude correction, shifting `kc` upward by ~20% at `1660 m`.
4. **Wind sensor height and multi-module RTD average:** Wind is measured at `10 m` height (not module height), and the 4 RTDs span upper and lower modules rather than 5 probes on a single back-sheet.
5. **Chronological split seasonality:** Because `val` (`Feb–Jul`, `6.7 spikes/day`) spans Albuquerque's windier spring season while `test` (`Jul–Dec`, `3.5 spikes/day`) spans the calmer autumn season, thresholds selected to meet `val FA <= budget` produce roughly 40% lower test FA/day (`0.43 → 0.23/day` for `CUSUM`); full 11-month results confirm the exact same ranking (`CUSUM F1 = 0.949` at `0.33 FA/day` vs `NASIM-GBT F1 = 0.772` at `1.38 FA/day`).
6. **Zero retraining by design:** This test measures *zero-shot transfer* of a synthetic-trained model, not the upper bound of `NASIM-GBT` if retrained on real outdoor data from the target site and sampling rate.

---

## Reproducibility

Download `tmod_sample_data.nc` from DuraMAT DataHub (DOI `10.21948/2204673`) into `data/external/sandia/` and run:

```bash
python -m analysis.sandia_spikes      # Step 3: monthly/cause spike rates & wind profile -> out/transfer_sandia/
python -m analysis.sandia_transfer    # Step 4: zero-retraining detector benchmark & sensitivities -> out/transfer_sandia/
python -m analysis.sandia_figures     # Step 5: figures stamped "real data, Sandia 2020" -> docs/transfer_sandia/
```
