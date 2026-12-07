# Handover 07 — UQU K.A.CARE 15-min climate audit, twin sensitivity & Day-1 reference

Date: 2026-12-07. Branch: local `main` (uncommitted new files; `config.py` and existing pipelines untouched).

## What was done

1. **Moved raw data out of tracked tree:** `firmware/Solar/` → `data/external/uqu_kacare/` (git-ignored, matching `jeddah_kau/` and `sandia/`).
2. **Built and ran `analysis/uqu_kacare.py`** (`out/uqu_kacare/uqu_15min_clean.parquet`, `audit.json`, `monthly_uqu_*.csv`, `december_day1_reference.csv`, `twin_comparison.json`):
   - Verified timestamps against K.A.CARE's own `ZenithAngle` (`n = 78,974`): **AST (UTC+3), end-of-interval labeled** (`t − 7.5 min` midpoint MAE = **0.0946°** vs 1.33° right-edge, 36.5° UTC).
   - Audited availability: **4.19 effective valid core years** out of 7.17 (2019 empty; 395-day and 481-day gaps).
   - Flagged & masked hard faults: 2,208-row (23-day) `Ta = RH = W = 0` block (`2020-01-01 → 2020-01-24`), 822-row GHI closure fault (`|closure| > 50 W/m²`, Sep 2020), 2,367-row high-uncertainty / > 1200 W/m² GHI rows.
   - Identified **15× post-outage anemometer stall jump**: `W3m == 0` rose from **0.80%** (2015–2018) to **12.36%** (2020–2022). Used **2015–2018 clean** as primary climate baseline and reported all-years (2015–2022) beside it.
   - Transposed measured GHI/DHI/DNI via Hay–Davies to the rig's **20° south** tilt (`config.TILT_DEG`).
3. **UQU vs PVGIS comparison & `[SIM]` twin sensitivity (`docs/UQU_KACARE_CLIMATE.md` + 3 figures in `docs/uqu_kacare/`):**
   - Midday `Ta` +1.5 to +3.0 °C hotter than PVGIS every month; 3 m midday wind 0.7–1.3 m/s lower than PVGIS 10 m; real midday RH 12.8% (Jun) – 35.2% (Dec) vs fixed 20% assumption.
   - Spike-prone hours (`G_poa20 ≥ 700`, `W3m ≤ 1.5`): **199.1 h/yr** (2015–2018 clean) vs **108.0 h/yr** PVGIS (and 249.5 h/yr all-years).
   - Live C twin sensitivity `[SIM]` (reproducing PVGIS baseline to every decimal: 11.72 Wh/yr): UQU clean increases annual net energy to **32.49 Wh/yr (20.95…44.04 Wh)** with higher cooling per spray (4.41 °C Dec, 5.46 °C Mar, 7.32 °C Jul). Dec RH ablation (35.2% vs 20%) reduces Dec cooling by **−0.32 °C** (−9.6% net Wh), confirming `docs/TWIN_MAKKAH.md`'s caveat.
4. **Day-1 December hardware validation reference (`2026-12-08`, 124 clean UQU December days):**
   - Exact solar noon **12:12 AST (09:12 UTC)**, clear-sky 20° POA peak **929.1 W/m²** (measured Dec 12:15 median **869 W/m²**, p90 **952 W/m²**), midday `Ta` **~30 °C**, `RH` **~33–35%**, bare `Tm` Faiman `[EST]` **~50–53 °C**.
5. **Unit tests:** `tests/test_uqu_kacare.py` (5 tests) + `tests/test_twin_makkah.py` (8 tests) → **13 passed, 0 failed**.

## Decisions made and why

- **Did NOT train DL or NASIM on this dataset:** fails two hard gates of `docs/DL_DATA_CONTRACT.md` (no `Tm`, 15-min > 5-min limit).
- **Kept `config.py` PVGIS tables untouched:** overrides are scoped cleanly inside `analysis/uqu_kacare.py`'s context manager so `docs/TWIN_MAKKAH.md` and `tests/test_twin_makkah.py` stay byte-identical and reproducible.
- **Used 2015–2018 clean as primary baseline:** prevents the post-2019 anemometer stall artifact (12.36% zeros) from inflating Makkah calm hours.

## Files changed / created

- Moved: `firmware/Solar/*` → `data/external/uqu_kacare/` (git-ignored)
- Created: `analysis/uqu_kacare.py`, `tests/test_uqu_kacare.py`, `docs/UQU_KACARE_CLIMATE.md`, `docs/uqu_kacare/fig1_uqu_vs_pvgis.png`, `docs/uqu_kacare/fig2_uqu_quality_and_anemometer.png`, `docs/uqu_kacare/fig3_december_day1_reference.png`, `handover/07-uqu-kacare-climate.md`
- Generated (git-ignored): `out/uqu_kacare/{uqu_15min_clean.parquet, audit.json, monthly_uqu_2015_2018_clean.csv, monthly_uqu_2015_2022_all.csv, december_day1_reference.csv, twin_comparison.json, twin_pvgis/, twin_uqu_clean/, twin_uqu_dec_rh20/}`
- Updated: `docs/progress.md`

## Open questions

1. Commit these new files on `main` (or a new branch `uqu-climate`)?
2. Should `config.py`'s `MAKKAH_*` tables eventually be updated to UQU 2015–2018 clean values (requiring a `docs/TWIN_MAKKAH.md` v2 update), or kept as PVGIS baseline alongside `docs/UQU_KACARE_CLIMATE.md`?
3. K.A.CARE 1-min data request: `atlasinfo@energy.gov.sa` bounced on their Zoho Desk forwarder (`554 5.7.1`); submit via the Renewable Resource Atlas web portal (`rratlas.kacare.gov.sa`) or `info@energy.gov.sa`.

## Exact next step

1. Tomorrow (`2026-12-08`): collect Day-1 rig CSV from the SD card and verify RTC + PYR20 against `docs/UQU_KACARE_CLIMATE.md` §5 (`12:12 AST` solar noon, ~929 W/m² clear-sky 20° POA peak).
2. Optional (Path B): if a multi-year 1-min DL re-test is still wanted, pull 1-min module-temperature data from NIST (`pvdata.nist.gov`) and run `dl.ingest` + `dl.score_all`.

## For MAIN (paste)
- Audited K.A.CARE 15-min UQU Makkah ground dataset (2015–2022, moved to `data/external/uqu_kacare/`). Cannot train DL/NASIM (no `Tm`, 15-min > 5-min contract limit).
- Caught 4 data issues: 4.19 effective clean years (2019 empty), 23-day Jan 2020 zero-fill block, 24-day Sep 2020 GHI closure fault, and 15× post-2019 anemometer stall jump (0.80% → 12.36% zeros).
- Clean UQU 2015–2018 ground climate at 20° south shows **199.1 spike-prone h/yr** (vs PVGIS 108.0), +1.5…+3.0 °C hotter midday `Ta`, 0.7…1.3 m/s lower 3 m wind, and real midday RH 12.8–35.2%.
- `[SIM]` twin sensitivity (placeholder pump): annual net energy rises 11.72 → **32.49 Wh/yr** (20.95…44.04); real Dec RH (35.2% vs 20%) cuts Dec cooling by −0.32 °C (−9.6% net), outweighed by calmer 3 m wind. Energy remains small (~20 min of 100 W sun); bucket test still decides sign.
- Day-1 Dec 8 reference card ready (`docs/UQU_KACARE_CLIMATE.md` §5): solar noon 12:12 AST, clear-sky 20° POA peak 929 W/m².
