# UQU Makkah K.A.CARE 15-Minute Ground Climate Audit & Twin Sensitivity

Date: 2026-12-07. Script: `analysis/uqu_kacare.py` (tests: `tests/test_uqu_kacare.py`).
Raw data (git-ignored): `data/external/uqu_kacare/Umm Al Qura University/Umm Al Qura University_15-Minute Data 03-01-2015_05-31-2022.csv` (35.3 MB, 251,328 rows × 57 columns) and `data/external/uqu_kacare/Solar Resource Data Documentation.pdf`.
Cleaned output (git-ignored): `out/uqu_kacare/uqu_15min_clean.parquet`, `audit.json`, `monthly_uqu_*.csv`, `december_day1_reference.csv`, `twin_comparison.json`.

> **Not for spike-detector / DL training.** This dataset fails two hard gates of `docs/DL_DATA_CONTRACT.md`: (1) no PV module temperature (`Tm`) or power (`P`) column (meteorological/radiometry station only), and (2) 15-minute (900 s) averaging, coarser than the 5-minute (300 s) contract limit needed to resolve 10-minute ≥ 3 °C spikes.

---

## 1. Plain-language summary (for the supervisor & paper)

1. **Same campus, Tier-1 sensors:** The K.A.CARE station is located directly at **Umm Al-Qura University, Makkah (295 m)**, with research-grade thermopile GHI/DHI/DNI radiometers (< 1 W/m² closure error, median U95 = 2.5% in clean years) and a **3 m anemometer** (much closer to PV module height than PVGIS's 10 m reanalysis wind).
2. **Quality audit caught 4 material issues:** Effective clean coverage is **4.19 years** out of 7.17 (2019 is empty; 395-day and 481-day outages). We flagged and masked a **23-day zero-fill fault** (`2020-01-01 → 2020-01-24`, `Ta = RH = W = 0`), a **24-day GHI closure fault** in 2020 (822 rows with `|closure| > 50 W/m²`), and high-uncertainty/anomalous GHI spikes (2,367 rows). We also discovered a **15× jump in `W3m == 0` stalls after the 2019 outage** (0.80% in 2015–2018 → 12.36% in 2020–2022), so **2015–2018 clean** is used as the primary climate baseline and all-years 2015–2022 is shown alongside for sensitivity.
3. **Real UQU weather is hotter and calmer at module height than PVGIS v5.3 (`config.py`):** Midday air temperature is **+1.5 to +3.0 °C hotter** every month (`28.7–42.0 °C` vs `26.2–40.3 °C`), 3 m midday wind is **0.7–1.3 m/s lower** (`2.47–3.74 m/s` vs PVGIS 10 m `3.2–4.7 m/s`), and midday RH spans **35.2% in December** down to **12.8% in June** (replacing the fixed 20% assumption in `docs/TWIN_MAKKAH.md`).
4. **Nearly 2× more spike-prone hours per year:** At the rig's actual **20° south** tilt (Hay–Davies transposition from measured GHI/DHI/DNI), calm-sunny hours (`G_poa ≥ 700 W/m²` and `W_3m ≤ 1.5 m/s`) total **199.1 h/yr** in clean 2015–2018 (**1.84×** PVGIS's 108.0 h/yr; **249.5 h/yr** across all masked years), and July is **3.1 h** rather than 0.
5. **Digital-twin sensitivity `[SIM]` (`control/sim.py`, placeholder pump):** Replacing PVGIS inputs with clean UQU 2015–2018 measurements increases simulated annual net energy from **11.72 Wh** (6.74…16.70) to **32.49 Wh** (20.95…44.04) across γ −0.30…−0.50 %/°C (**2.77×**), with higher per-spray cooling (**4.41 °C** Dec, **5.46 °C** Mar, **7.32 °C** Jul). December's higher measured humidity (35.2% vs assumed 20%) cuts December evaporation cooling by **−0.32 °C** (−9.6% net Wh), confirming `docs/TWIN_MAKKAH.md`'s warning, but the calmer real 3 m wind more than offsets it. Absolute annual energy remains small (~20 min of 100 W full-sun output), and the pump remains `[LIT-PLACEHOLDER]` until the bucket test.

---

## 2. Forensic data quality audit

- **Timestamp & timezone verification (`n = 78,974` daytime rows with `ZenithAngle < 89°`):**
  - Arabia Standard Time (**UTC+3, no DST**), **end-of-interval labeled** (`12:15 PM` = 12:00–12:15 AST, matching `Solar Resource Data Documentation.pdf` p. 1).
  - Midpoint (`t − 7.5 min`, AST) vs CSV `ZenithAngle`: **0.0946° MAE** (vs 1.3281° right-edge and 36.5° UTC).
- **Masked hard faults:**
  - `flag_zero_block`: **2,208 rows** (exact 23.00 days, `2020-01-01 00:15 → 2020-01-24 00:00`) with `Ta = 0 °C`, `RH = 0%`, `W3m = 0 m/s` while `GHI` reached 821 W/m².
  - `flag_ghi_closure`: **822 rows** (`zenith < 85°` and `|GHI − (DHI + DNI·cos Z)| > 50 W/m²`), concentrated in a 24-day September 2020 radiometer fault.
  - `flag_ghi_high_unc`: **2,367 rows** (`GHI > 1200 W/m²` or daytime `GHIUncertainty / GHI > 25%`).
- **Anemometer stall shift (`flag_post_outage_wind`, 2020–2022 vs 2015–2018):**
  - Pre-outage (2015–2018, `n = 86,794`): mean 3 m wind **2.49 m/s**, `W3m == 0` share **0.80%**.
  - Post-outage (2020–2022, `n = 67,666`): mean 3 m wind **2.00 m/s**, `W3m == 0` share **12.36%** (**15× jump**), indicating worn bearings / higher starting threshold or post-2019 sheltering.

| Year | Valid clean core (%) | Median daytime GHI U95 (%) | Median closure (W/m²) | `\|closure\| > 50` (%) | Mean `W3m` (m/s) | `W3m == 0` (%) | Notes |
|---:|---:|---:|---:|---:|---:|---:|---|
| 2015 | 98.6 | 2.50 | +0.02 | 0.00 | 2.50 | 0.96 | Mar–Dec, Tier-1 clean |
| 2016 | 100.0 | 2.53 | +0.01 | 0.00 | 2.40 | 0.92 | Full calendar year, Tier-1 clean |
| 2017 | 7.8 | 17.98 | 0.00 | 0.00 | 2.19 | 1.15 | Jan only; 395-day outage starts Jan 30 |
| 2018 | 55.7 | 2.51 | +0.02 | 0.00 | 2.67 | 0.27 | Mar–Sep; 481-day clean-data gap starts Oct 1 |
| 2019 | 0.0 | — | — | — | — | — | Entire year empty |
| 2020 | 63.0 | 19.81 | +0.03 | 7.09 | 2.00 | 15.75 | Jan zero-block, Jun–Aug gap, Sep closure fault, high U95, wind stalls |
| 2021 | 77.6 | 18.53 | +0.01 | 0.00 | 1.96 | 10.76 | Jun & Aug gaps, high U95 (likely missed cleanings), wind stalls |
| 2022 | 96.5 | 2.73 | +0.02 | 0.00 | 2.08 | 9.75 | Jan–Apr; U95 restored to Tier-1, wind stalls persist |

![UQU station coverage and post-outage anemometer stall shift](uqu_kacare/fig2_uqu_quality_and_anemometer.png)

---

## 3. Monthly UQU climatology vs PVGIS v5.3 (`config.py`)

Primary ground baseline: **2015–2018 clean** (healthy anemometer, Tier-1 radiometry; Hay–Davies transposition to the rig's **20° south** tilt). All-years (2015–2022 masked) spike-prone hours are shown beside it.

| Month | Eff. yrs (15–18) | `Ta` UQU (°C) | `Ta` PVGIS (°C) | `RH` UQU (%) | `W3m` UQU (m/s) | `W10` PVGIS (m/s) | Spike-prone UQU clean @20° (h) | Spike-prone UQU all @20° (h) | Spike-prone PVGIS @35° (h) | 15-min cloud rebounds/mo | 15-min wind drops/mo |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Jan | 1.92 | 28.7 | 26.2 | 34.7 | 2.48 | 3.3 | 23.3 | 30.5 | 20.0 | 30.2 | 0.5 |
| Feb | 1.03 | 31.1 | 28.4 | 29.0 | 2.61 | 3.7 | 21.2 | 26.9 | 13.0 | 24.4 | 4.9 |
| Mar | 2.99 | 35.1 | 31.6 | 22.7 | 3.01 | 4.2 | 21.3 | 24.2 | 6.0 | 20.1 | 1.3 |
| Apr | 2.87 | 36.3 | 34.9 | 21.4 | 3.22 | 4.3 | 13.6 | 16.3 | 2.0 | 30.0 | 2.4 |
| May | 3.00 | 40.9 | 38.3 | 15.7 | 3.21 | 4.1 | 10.5 | 13.4 | 3.0 | 8.3 | 3.0 |
| Jun | 3.00 | 42.0 | 40.3 | 12.8 | 3.74 | 4.6 | 5.2 | 5.2 | 2.0 | 6.0 | 1.7 |
| Jul | 3.00 | 40.9 | 38.7 | 14.6 | 3.73 | 4.7 | 3.1 | 3.7 | 0.0 | 18.7 | 1.0 |
| Aug | 3.00 | 40.5 | 38.1 | 23.1 | 3.16 | 4.5 | 6.7 | 6.7 | 1.0 | 20.0 | 2.0 |
| Sep | 2.64 | 40.6 | 38.1 | 25.2 | 2.90 | 4.1 | 13.5 | 15.6 | 4.0 | 10.6 | 3.4 |
| Oct | 2.00 | 38.6 | 35.6 | 20.2 | 2.92 | 3.9 | 26.4 | 38.5 | 17.0 | 11.0 | 1.0 |
| Nov | 2.00 | 33.7 | 31.1 | 30.1 | 2.52 | 3.5 | 30.4 | 34.8 | 17.0 | 23.5 | 1.5 |
| Dec | 2.00 | 29.5 | 28.0 | 35.2 | 2.47 | 3.2 | 23.9 | 33.7 | 23.0 | 39.0 | 2.5 |
| **Year** | — | — | — | — | — | — | **199.1** | **249.5** | **108.0** | **241.8** | **25.2** |

*Definitions: Midday = 11:00–15:00 AST. Spike-prone = `G_poa ≥ 700 W/m²` and `W ≤ 1.5 m/s`. Cloud rebounds = consecutive 15-min step with `Gcs_poa20 ≥ 300`, `ΔG_poa20 ≥ +150 W/m²`, `Δkt ≥ +0.20`. Wind drops = consecutive 15-min step with `G_poa20 ≥ 600`, `ΔW3m ≤ −1.0 m/s`, ending `W3m ≤ 1.5 m/s` (note: 15-min averages severely under-count short 5–10 min lulls; these are lower-bound synoptic shifts).*

![UQU ground climatology vs PVGIS v5.3](uqu_kacare/fig1_uqu_vs_pvgis.png)

---

## 4. Digital-twin sensitivity: PVGIS vs UQU 2015–2018 clean `[SIM]`

Run with `analysis/uqu_kacare.py` (exact frozen C NASIM detector + firmware C controller + `twin/` plant, 16 days per month, same seeds and arms as `docs/TWIN_MAKKAH.md`, without modifying `config.py`). **All twin pump and spray values remain `[LIT-PLACEHOLDER]` until the bucket test.**

| `[SIM]` Metric | PVGIS Dec / Mar / Jul | UQU clean Dec / Mar / Jul |
|---|---|---|
| Midday `Ta` / Tank water (°C) | 28.0 / 31.6 / 38.7 | **29.5 / 35.1 / 40.9** |
| Midday wind used (m/s) | 3.20 / 4.20 / 4.70 (10 m) | **2.47 / 3.01 / 3.73** (3 m) |
| Midday RH (%) | 20.0 / 20.0 / 20.0 (assumed) | **35.2 / 22.7 / 14.6** (measured) |
| Detected wind lulls | 20/20 · 6/6 · 0/0 | **19/20 · 15/15 · 3/3** |
| Detected shade-cloth tests | 15/16 · 16/16 · 15/16 | **14/16 · 16/16 · 16/16** |
| False alarms / day (controller starts/d) | 0.00 / 0.00 / 0.00 (0.00) | **0.00 / 0.06 / 0.00** (0.00) |
| Cooling drop vs arm 0 (°C) | 4.00 / 5.09 / 6.64 | **4.41 / 5.46 / 7.32** |
| Gain per sprayed event, Wh (γ −0.40) | 0.143 / 0.200 / 0.237 | **0.195 / 0.218 / 0.295** |
| Pump energy per sprayed event, Wh `[PLACEHOLDER]` | 0.071 / 0.071 / 0.071 | **0.071 / 0.071 / 0.067** |
| **Net energy per sprayed event, Wh (γ −0.40)** | **0.072 / 0.129 / 0.167** | **0.123 / 0.147 / 0.227** |
| **Yearly `[SIM]` (weighted by spike-prone hours)** | | |
| Wind-lull spikes / detected | 108.0 / 108.0 | **199.1 / 195.7** |
| False alarms / false-alarm sprays | 0.0 / 0.0 | **5.7 / 0.0** |
| Pump energy, Wh `[PLACEHOLDER]` | 7.68 | **13.67** |
| **Net energy, Wh (γ −0.40; −0.30 … −0.50)** | **11.72 (6.74 … 16.70)** | **32.49 (20.95 … 44.04)** |

**December humidity ablation `[SIM]` (UQU Dec weather held fixed):**
- Assumed `RH = 20.0%`: drop = **4.73 °C**, net = **0.136 Wh/spray**.
- Measured `RH = 35.2%`: drop = **4.41 °C** (**−0.32 °C**), net = **0.123 Wh/spray** (**−9.6%**).
- Conclusion: real winter humidity noticeably dampens evaporative cooling, as predicted in `docs/TWIN_MAKKAH.md`, yet real calmer 3 m wind raises the pre-spray module temperature enough that net per-spray cooling is still higher than the PVGIS estimate (`4.41 °C` vs `4.00 °C`).

---

## 5. Day-1 December Hardware Validation Reference (`2026-12-08`, 20° South)

Based on **124 clean UQU December days** (2015, 2016, 2020, 2021) + Ineichen clear-sky model for **2026-12-08** at UQU (21.3316° N, 39.9498° E, 295 m, 20° tilt due south).

- **Exact solar noon (`2026-12-08`):** **12:12 AST (09:12 UTC)**, minimum zenith **44.05°**.
- **Clear-sky PYR20 peak (20° south):** **929 W/m²** (measured December 12:15 AST median **869 W/m²**, p90 **952 W/m²**).
- **RTC & orientation check:** On a clear morning/afternoon, logged PYR20 irradiance (after adding +3 h to the logger's UTC timestamps) should peak symmetrically around **12:12 AST** within ~5% of the clear-sky column below. If the peak is shifted by 3 hours, the UTC/AST conversion is wrong; if it peaks near ~700 W/m² instead of ~900 W/m², the PYR20 is level (horizontal GHI) rather than coplanar at 20° south.

| Time (AST) | Clear-sky 20° POA (W/m²) | UQU Dec 20° POA med (p10–p90) | UQU Dec GHI med (W/m²) | `Ta` med (p10–p90) (°C) | `RH` med (%) | `W3m` / Gust med (m/s) | Bare `Tm` Faiman `[EST]` med (p10–p90) (°C) |
|---|---:|---|---:|---|---:|---:|---|
| 08:00 | 238 | 181 (85–254) | 132 | 22.8 (20.0–24.3) | 55.5 | 1.4 / 2.4 | 27.8 (24.7–30.9) |
| 09:00 | 507 | 431 (210–525) | 331 | 25.0 (22.1–26.9) | 48.7 | 1.3 / 2.7 | 37.2 (30.8–42.2) |
| 10:00 | 717 | 645 (358–730) | 507 | 26.8 (24.1–29.0) | 43.1 | 1.2 / 2.7 | 46.1 (34.6–52.2) |
| 11:00 | 859 | 793 (452–878) | 636 | 28.6 (25.5–30.9) | 38.2 | 1.4 / 3.2 | 50.3 (38.5–58.7) |
| **12:00** | **925** | **860 (447–956)** | **695** | **29.8 (26.8–32.4)** | **35.0** | **1.9 / 4.0** | **52.1 (37.5–60.4)** |
| **12:15** | **929** | **869 (456–952)** | **700** | **30.1 (26.6–32.6)** | **34.5** | **1.8 / 4.3** | **52.6 (37.9–60.2)** |
| 13:00 | 911 | 844 (356–946) | 680 | 30.4 (27.1–33.4) | 32.8 | 2.3 / 5.1 | 50.6 (38.1–58.2) |
| 14:00 | 818 | 757 (384–849) | 608 | 31.0 (27.4–34.1) | 31.1 | 2.7 / 5.6 | 47.5 (37.3–54.0) |
| 15:00 | 651 | 581 (234–664) | 464 | 31.1 (27.8–34.1) | 31.3 | 3.0 / 5.9 | 43.4 (34.0–49.6) |
| 16:00 | 419 | 354 (174–444) | 275 | 30.6 (27.6–33.4) | 32.1 | 3.1 / 5.9 | 38.4 (33.0–42.7) |
| 17:00 | 134 | 108 (49–168) | 89 | 29.5 (27.0–31.6) | 35.6 | 3.3 / 5.9 | 32.3 (28.5–34.6) |

![Day-1 December PYR20, RTC, Ta, RH, and bare Tm reference curves](uqu_kacare/fig3_december_day1_reference.png)

---

## 6. Limitations

- **15-minute resolution** smooths out 5–10 minute wind lulls and rapid cloud transients; the calm-hour counts and 15-min wind-drop counts cannot replace 10 s or 1 min wind measurements.
- **No module temperature (`Tm`)** in the K.A.CARE dataset; all `Tm` numbers in §5 are Faiman steady-state `[EST]` values using default `u0 = 25`, `u1 = 6.84`, not measured on the BANINUAN 100 W panel.
- **Partial years in 2015–2018 clean baseline:** February has `1.03` effective years and Jan/Oct/Nov/Dec have `~2.0` effective years; summer months (May–Aug) have `3.0` effective years.
- **Twin sensitivity `[SIM]`** keeps `control/sim.py`'s placeholder pump/spray curves, McAdams evaporation upper bound, synthetic clear-sky days, and 1 lull per spike-prone hour assumption. `config.py` defaults were intentionally left unchanged so existing `twin-makkah` baselines and tests stay reproducible.
