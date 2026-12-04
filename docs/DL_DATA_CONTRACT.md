# Data contract for new data (deep-learning readiness)

Date: 2026-12-05. Branch `dl-readiness` (from `jeddah-transfer`).
Purpose: any new data set (for example the supervisor's) can be checked and turned into our
internal format with one command, before anyone trains or scores a model on it.

```
python -m dl.ingest --src <folder or file> --out out/dl_readiness/<name>.parquet \
    --tz <hours east of UTC> --lat <deg> --lon <deg> [--tilt <deg> --azimuth <deg>] \
    [--map Tm="<column>" --map wind="<column>"] [--sheet <Excel sheet>]
```

It writes the parquet file, a `<name>.report.json` next to it, and prints the same report.
Raw files and the parquet output stay on the laptop (`data/` and `out/` are git-ignored).

## 1. Columns

| Internal name | Meaning | Unit | Needed |
|---|---|---|---|
| `t_local` | timestamp, converted to local **standard** time at one fixed UTC offset | — | **required**, with its time zone (§2) |
| `Tm` | module temperature, back sheet (several sensors → `--map Tm=A,B,C` gives their mean) | °C | **required** |
| `G` | irradiance, plane of array preferred; global horizontal accepted | W/m² | **required** |
| `Ta` | ambient air temperature | °C | **required** |
| `wind` | wind speed | m/s | optional (NaN if absent) |
| `P` | PV power | W | optional (NaN if absent) |

Columns are found by name (for example "Module temperature", `temp_pv`, `T_ambient`,
"Irradiation", `poa_global`; the text after a `|` in a header is ignored). If no column or
more than one column matches, the run stops and asks for `--map <target>=<column>`; it never
guesses between two candidates. Our own logger layout (`date`, `time`, `T1`…`T5`) works with
`--map Tm=T1,T2,T3,T4,T5`.

Accepted files: `.csv` / `.txt` (separator detected), `.xlsx` / `.xls` (first sheet or
`--sheet`), `.parquet`, and the Sandia NetCDF layout through its existing loader. A folder
means "all tables in it, one site"; rows are merged and duplicate timestamps dropped.
Unit rows under the header (as in the Jeddah workbook) are dropped automatically, because
their timestamp does not parse.

## 2. Time zone and site

- Timestamps with an offset (`…+03:00`, `…Z`) are converted to one fixed offset (`--tz`, or
  the most common offset in the file). Several offsets in one file (daylight saving time) are
  reported and converted to the fixed one.
- Timestamps without an offset need `--tz`; they are taken as local standard time. The run
  stops without it. If such a file actually uses daylight saving time, nothing in the data
  can show it: ask the data owner.
- `--lat`, `--lon` are required: the spike label uses the sun height (cos zenith ≥ 0.20).
  `--tilt` / `--azimuth` feed only the clear-sky index; when missing they are set to 20° / 180°
  and the report says "ASSUMED".

## 3. Resolution and length

| Item | Rule | Why |
|---|---|---|
| Resolution | **1 min or finer preferred; 5 min accepted; coarser refused** (nothing written) | The label is a 3 °C rise within 10 min. At 5 min it is seen with three samples, it equals one of NASIM's inputs, and nothing shorter than 5 min can be timed (`docs/JEDDAH_TRANSFER_REPORT.md` §1, §6). |
| Length | **at least 60 complete days and at least 100 valid spikes**; one full year preferred | Chronological whole-day splits need events in train, validation and test. With ~2–3.7 spikes per day (Sandia, Jeddah), 60 days give roughly 120–220 events. These two numbers are a team choice [EST], not a literature value; the learning-curve experiment (Step 3b) will say how many days each model needs. |
| Complete day | ≥ 80 % of the daytime rows (06:00–18:00 local) present with `Tm`, `Ta`, `G` | Same day window as every other study in this repo (`config.DAY_START`, `DAY_END`). |

The report marks each item PASS / PREFERRED / ACCEPTED / SHORT / LOW. Only a resolution
coarser than 5 min stops the run; a short or low-spike data set is still written, with the
warning, so it can be inspected.

## 4. Gaps and bad values

- **Gaps are never filled or interpolated.** A gap longer than 1.5 samples starts a new
  segment; a detector window never crosses a segment, so a gap cannot create or hide a spike.
- Daytime gaps are counted and the longest is reported.
- Physically impossible values become NaN and are counted per column (same limits as the
  Sandia ingest: `Tm` −40…120 °C, `Ta` −40…80 °C, `G` 0…2000 W/m², wind 0…60 m/s).
- Warnings, not corrections: daytime `G` median below 5 (probably kW/m²), `Tm` median above
  150 (probably kelvin), timestamps that only parse day-first, share of whole-degree `Tm`
  values (integer sensors: a "3 °C" rise is then three counts).

## 5. Spike count in the report

Spikes are labelled with the existing 5-min labeller (`analysis.jeddah_transfer.label`) on
5-min means (a bin needs ≥ 80 % of its samples), for every data set, so counts are comparable
between sites. For 1-min data the resampling is exactly `analysis.jeddah_after.resample_5min`
(checked in `tests/test_dl_ingest.py`). A spike is valid when cos zenith ≥ 0.20; its cause
(non-irradiance / irradiance / mixed) comes from the same rule as before. A native-resolution
count is not in this report yet (open question for Step 3a).

## 6. Checked on the data on this laptop (2026-12-05)

| Source | Command input | Rows | Resolution | Complete days | Daytime gaps (longest) | Valid spikes (non-irr / irr / mixed) | Verdict |
|---|---|---:|---|---:|---|---|---|
| Jeddah villa 1 (cached CSV) | `met_villa1_5min.csv --tz 3 --lat 21.5 --lon 39.2` | 210,816 | 300 s | 732 | 6 (50 min) | 2,704 (1,012 / 618 / 1,074) | ACCEPTED, PASS |
| Jeddah villa 2 (original workbook) | `JeddahPV.xlsx --sheet met_villa2_5min --map wind="Digital 2"` | 210,816 | 300 s | 732 | 8 | 2,347 (847 / 677 / 823) | ACCEPTED, PASS |
| Jeddah villa 2 (cached CSV) | `met_villa2_5min.csv` | 210,816 | 300 s | 732 | 8 | 2,347 | same as the workbook |
| Sandia 2020 (NetCDF) | `tmod_sample_data.nc` | 240,692 daytime | 60 s | 333 | 6 (223 min) | 918 (139 / 509 / 270) | PREFERRED, PASS |
| Jeddah weather mast `met.csv` | — | — | — | — | — | — | refused: no module or ambient temperature column found |

Cross-checks against earlier results: villa 1 gives 2,704 = 973 + 384 + 1,347 (TRAIN + VAL +
TEST in `docs/JEDDAH_TRANSFER_REPORT.md` §2), with the same cause split; Sandia gives
918 = 462 + 104 + 352 (fit + validation + TEST at 5 min, same report §2), with the same cause
split. The adapter does not apply the Jeddah-only cleaning (Ta 0…55 °C, flat `Tm` ≥ 60 min);
on villa 1 this changes no spike count. The whole-degree share printed for villa 1 (0.77) is
computed on all daytime rows and is not the 86.4 % of the Jeddah report, which used the
cleaned rows.

## 7. What this contract does not do

- It does not choose train / validation / test splits; they will be fixed in
  `docs/DL_READINESS_PREREG.md` and done by `dl.score_all`.
- It does not apply site-specific cleaning (flat-line removal, January 2020 at Sandia is
  excluded only because the Sandia loader does it).
- It cannot detect wrong units beyond the two warnings, a sensor in the wrong place, or
  daylight saving time in files without offsets. The data owner must confirm these.
