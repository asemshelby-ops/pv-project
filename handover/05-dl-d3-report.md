# Handover 05 — DL readiness: D3 (validation fold), Step 5 report, Step 6 push

Date: 2026-12-05. Branch `dl-readiness` (pushed). Sandia and Jeddah TEST still locked (no
`TEST_EVALUATED.json` anywhere). No new data scored.

## What was done

- **D3** (`d8a8712`, pushed alone; wording fix `7bd253e` before any D3 number): new-data split
  50 % fit / 15 % tune / 15 % validation / 20 % TEST; selection on tune days only; the locked
  report scores the validation days.
- **Verdict rule check:** the pre-registered text (§6, Step 4) already contains the FA condition
  for a DL win ("lower 95 % bound > 0 **and** DL's FA/day on TEST ≤ 0.20"); the reverse
  ("NASIM beats DL if the upper bound < 0") has none. The code already applied this; nothing
  changed. Both FA rates are always shown next to each verdict (D3 §3).
- **Code** (`a9049f6`): `dl.score_all` default split per D3; test updated (4-way split, TEST
  locked by default); `tests/test_dl_*`: 20 passed.
- **D3 dry runs** (`1afc589`, `docs/dl_readiness/step4/d3_dryrun_*`): default split on copies of
  the data cut before the locked TEST periods (Jeddah ≤ 2023-05-31, Sandia ≤ 2020-07-16; files
  `out/dl_readiness/*_preTEST.parquet`, git-ignored). Validation days only:
  Jeddah 5 min (55 days): NASIM 94.4 % at 0.000, GRU −44.4 pp (−51.9 to −37.2), 1D-CNN −58.1 pp.
  Sandia 1 min (25 days): NASIM 64.4 % at 0.080, chosen DL (1D-CNN) −15.3 pp (−25.2 to −7.5),
  GRU −16.9 pp; rule ahead of NASIM by 20.1 pp (−32.5 to −10.7) with the rule at 0.280 FA/day.
- **Step 5 report** (`b30d220`): `docs/DL_READINESS_REPORT.md`.

## Open items

1. H4 on the supervisor's data (the only confirmatory test) — waits for the data.
2. Independent labels (`--labels`: bench markers / controlled spike starts) — needed before
   "AI beats a rule" is a fair question; untested end to end.
3. 64 KB ESP32 budget and NASIM size proxy — measure on the board.

## Exact next step

When the supervisor's data arrive: `dl.ingest` → `dl.score_all` (locked, validation days) →
read it → `dl.score_all --unlock-test` once → H4 verdict.

## For MAIN

Branch `dl-readiness` (not merged), pre-registration `docs/DL_READINESS_PREREG.md` (`466a18f`, deviations D1–D3).
Decisions: no wind for any model; 8-trial budget per model; D3 split 50/15/15/20 with a validation fold; TEST of Sandia/Jeddah never unlocked.
DL vs NASIM (validation): Jeddah GRU −27.1 pp (−32.7 to −21.9), Sandia 1D-CNN −27.4 pp (−34.3 to −21.3) — NASIM wins on both.
Data vs resolution: 1-min costs GRU −30.5 pp and NASIM −34.6 pp alike; 106→14 days costs GRU 26.9 pp, NASIM 4.5 pp → mainly data amount.
Learning curve (Jeddah): GRU never within 5 pp of NASIM up to 216 days; NASIM 94.5 % from 14 days.
NASIM vs rule at 1 min: −27.7 pp primary (5-min settings); after equal re-tuning +6.7 pp (−1.4 to +15.0), no detectable difference, NASIM at 0.357 FA/day.
The rule is a near-copy of the label (same signal, 10 min, 3.0–3.5 °C): its recall is partly by construction.
False alarms drift across seasons (e.g. Jeddah GRU 0.11–0.18 → 0.40–0.47 FA/day), hence the validation fold.
Tool: `python -m dl.score_all` reproduces Step 2 and D2 exactly; report `docs/DL_READINESS_REPORT.md`.
Waiting on the supervisor's data: H4 (dl.ingest → dl.score_all → --unlock-test once).
Open: independent labels (--labels) for a non-circular test; ESP32 size measured on the board; ≥ 1 year of 1-min Makkah data.
