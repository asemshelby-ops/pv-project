# Handover 08 — Multi-year 1-min DL vs NASIM benchmark on NREL PVDAQ System 4

Date: 2026-12-07. Branch: local `main` (uncommitted new docs; raw data and parquet git-ignored).
**TEST fold stays LOCKED** (validation-only run; `--unlock-test` was NOT run).

## What was done

1. **Acquired 2 full years of open 1-minute crystalline-silicon PV data (NREL OEDI PVDAQ):**
   - System: **NREL PVDAQ System 4 (`NREL x-Si -1`)**, Golden, CO (`BSk` semi-arid, fixed ground mount, 40° tilt, 180° south, 39.7406° N, −105.1774° E, fixed MST UTC−7 = no DST).
   - Reproducible fetch/convert script: `python -m dl.nrel_sys4_fetch --start 2015-01-01 --end 2016-12-31 --out data/external/nrel_pvdaq_sys4/nrel_sys4_2015_2016.parquet` (downloads 731 daily OEDI Parquet files, **1,052,639 1-min rows**, masking Campbell Scientific `-7999` open-circuit/fault sentinels and partial-minute contaminated values `≤ −1000` per individual sensor before `dl.ingest` averages `module_temp_1..3`).
2. **Ingested & validated via `dl.ingest` (`out/dl_readiness/nrel_sys4_1min.parquet`):**
   - Command: `python -m dl.ingest --src data/external/nrel_pvdaq_sys4/nrel_sys4_2015_2016.parquet --out out/dl_readiness/nrel_sys4_1min.parquet --tz -7 --lat 39.7406 --lon -105.1774 --tilt 40 --azimuth 180 --map Tm=module_temp_1,module_temp_2,module_temp_3 --map Ta=ambient_temp --map G=poa_irradiance --map P=dc_power`
   - Verdict: `required_columns: PASS`, `resolution: PREFERRED (60 s, 100%)`, `length: PASS`, `spikes: PASS`.
   - **696 complete days**, **485,419 usable daytime 1-min rows**, **0 flat `Tm` runs ≥ 60 min**, **3,083 valid spikes** (657 non-irradiance / 1,594 irradiance / 832 mixed = 4.43/day, **3.4× Sandia**).
3. **Scored via pre-registered `dl.score_all` (D3 split 50/15/15/20, TEST locked):**
   - Folds: **348 fit days** (`2015-01-01…2015-12-30`, full calendar year — **3.3× Sandia's 106 fit days**), **104 tune days** (`2015-12-31…2016-04-12`), **104 val days** (`2016-04-13…2016-07-25`), **140 locked TEST days** (`2016-07-26…2016-12-12`).
   - Full results copied to `docs/dl_readiness/nrel_sys4_1min/results.md` and `fig_scores.png`.

## Key findings (val fold, 104 days, descriptive — TEST locked)

| Detector | Val Recall | Val FA/day (tune → val) | Delay (min) | Matched recall FA ≤ 0.10 | Size (KB) |
|---|---:|---|---:|---:|---:|
| Threshold rule (10 min, 3.0 °C) | 80.6 % | 0.398 → 0.452 | 9.0 | — (unreachable) | — |
| CUSUM | 77.0 % | 0.167 → 0.356 | 5.0 | — | — |
| Threshold rule re-tuned * | 54.5 % | 0.094 → 0.260 | 9.0 | — | — |
| **NASIM-GBT** | **79.3 %** | **0.188 → 0.645** | **5.0** | **61.2 %** | **10.8** |
| **1D-CNN (3 seeds: 77.9 / 80.0 / 65.9 %)** | **74.6 %** | **0.160 → 0.343** | **5.0** | **57.8 % (s0: 63.9 %)** | **26.7** |
| **GRU (3 seeds: 74.7 / 71.5 / 73.0 %)** | **73.1 %** | **0.171 → 0.427** | **5.0** | **54.2 % (s0: 62.6 %)** | **7.8** |

1. **Consistent with the data-volume hypothesis (`docs/DL_READINESS_REPORT.md` §3), though not a controlled proof:** On NREL (348 full-year fit days vs Sandia's 106), the 1D-CNN vs NASIM-GBT validation gap is smaller (**−4.7 pp, 95% CI −6.3 to −3.0 pp**, vs **−20.9 pp** on Sandia) and GRU is **−6.2 pp (−8.0 to −4.4 pp)** vs **−26.5 pp** on Sandia. Because NREL also differs in site, climate, 3-thermocouple averaging, and spike rate (4.43/day, **3.4× Sandia**), this cross-site comparison fits the data-volume hypothesis without proving it; isolating data volume would require a within-site subset curve on NREL. On the secondary `val`-swept matched-FA ≤ 0.10 metric, the 1D-CNN 3-seed mean (**57.8%**, seeds 63.9 / 58.5 / 51.1%) still trails NASIM-GBT (**61.2%**).
2. **Seasonal threshold drift is real and asymmetric:** Moving from winter/early-spring tuning (`Jan–Apr`) to spring/summer validation (`Apr–Jul`) pushed every model over the 0.20 FA/day budget — and **NASIM-GBT drifted nearly 2× more than 1D-CNN** (`0.645` vs `0.343` FA/day). Read alongside the recall gap (`−4.7 pp`), NASIM-GBT's raw-recall lead on val comes partly from operating at a higher false-alarm rate.
3. **Engineering takeaway for ESP32:** Even with a full year of 1-min training data, DL still does **not** beat NASIM-GBT under the pre-registered rule, shows 14.1 pp seed variance (1D-CNN 65.9–80.0%), and is 2.5× larger (26.7 vs 10.8 KB) — while both detect spikes **4 min earlier** than the threshold rule (5.0 vs 9.0 min) and both require seasonal threshold recalibration.
4. **Circularity caveat unchanged:** Labels are still the temperature-rise rule (`docs/DL_READINESS_REPORT.md` §6); independent marker-button labels from tomorrow's UQU rig remain essential.

## Files created / updated

- Reproducible scripts: `dl/nrel_sys4_fetch.py` (NREL OEDI S3 fetch + sentinel conversion), `dl/exploratory_ensemble_drift.py` (exploratory validation-only ensemble & rolling-threshold check)
- Raw & run outputs (git-ignored): `data/external/nrel_pvdaq_sys4/nrel_sys4_2015_2016.parquet`, `out/dl_readiness/nrel_sys4_1min.parquet`, `out/dl_readiness/nrel_sys4_1min.report.json`, `out/dl_readiness/nrel_sys4_1min/20261207-202436/`, `out/dl_readiness/nrel_sys4_1min/exploratory/exploratory_summary.json`
- Committed-ready docs: `docs/dl_readiness/nrel_sys4_1min/{results.md, fig_scores.png, exploratory_ensemble_drift.md, fig_exploratory_drift.png}`, `handover/08-nrel-sys4-1min-dl.md`, `docs/progress.md`

## Decisions & open questions

1. **Decision — keep `nrel_sys4_1min` TEST fold locked:** NREL remains a validation-only public-data check (still using circular temperature-rise labels, not Makkah rig data). Pre-registered confirmatory H4 stays reserved for the supervisor's / UQU Makkah rig dataset.
2. **Open:** Commit `docs/reports/UQU-KACARE-Climate-Brief.pdf` alongside `docs/dl_readiness/nrel_sys4_1min/`, `dl/{nrel_sys4_fetch,exploratory_ensemble_drift}.py`, and `handover/08`? (Nothing pushed until approved.)
