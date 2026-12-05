# Handover 04 — DL readiness, Step 4: `python -m dl.score_all`

Date: 2026-12-05. Branch `dl-readiness` (pushed). Sandia and Jeddah TEST were **not** unlocked
(no `TEST_EVALUATED.json` exists).

## What the command does

```
python -m dl.ingest --src <folder> --out out/dl_readiness/<name>.parquet --tz <h or Asia/Riyadh> --lat .. --lon ..
python -m dl.score_all --data out/dl_readiness/<name>.parquet [--split folds.json] [--labels labels.csv]
python -m dl.score_all --data ... --unlock-test          # once, clean tree, recorded
```

1. Reads the parquet from the data-contract adapter and re-runs its checks (complete days,
   flat-line flags, 60-day / 100-spike warning → "underpowered"); `--tz`/DST handling is in the
   adapter. Resolution from the data: ≤ 60 s → 1-min path (finer data are averaged to 1 min) with
   D1 labelling; otherwise the 5-min path (Step 2).
2. Folds as pre-registered (§1): complete days, chronological, 60 % fit / 20 % tune / 20 % TEST;
   or `--split` date ranges (fit / tune / val / test). TEST is locked: only tune (selection fold)
   and val (if given) are scored. `--unlock-test` refuses a dirty tree, writes commit + UTC time to
   `out/dl_readiness/<name>/TEST_EVALUATED.json` before scoring, and refuses a second unlock
   unless `--force` (reported as a forced re-run = deviation).
3. Detectors, all re-tuned on the tune days: threshold rule (fixed, pre-registered), CUSUM
   (κ × h grid), NASIM-GBT, GRU and 1D-CNN (8 trials, 3 seeds, √-class weighting, early
   stopping on tune days, pick = highest tune recall at FA/day ≤ 0.20), no wind. Extra rows
   (marked *): rule re-tuned with the D2 method, NASIM-GBT with its default settings.
4. Labels: the temperature-rise label (circularity note printed) or `--labels <csv>` with
   `start` (and optional `end`, default start + 30 min [ASSUMPTION]); the label source is
   written in the output.
5. Output `out/dl_readiness/<name>/<run time>/`: `results.md`, `results.json`,
   `fig_scores.png` — per fold: recall, FA/day (tune and val/TEST, to show drift), median
   delay (detected spikes only), matched recall at FA ≤ 0.10 (secondary), size KB; recall
   difference CI vs NASIM for every model and NASIM vs the rule; verdict per the prereg H4 rule;
   H4 primary row (better DL by tune fold vs NASIM) on TEST only.

## Where the prompt and the pre-registration differ (pre-registration followed)

| Prompt | Pre-registration (followed) |
|---|---|
| tune / validation / test split, validation scored by default | fit 60 / tune 20 / TEST 20 %, **no validation fold**; a locked default run scores the tune (selection) fold only; a val fold only via `--split` |
| `python -m dl.score_all <dataset>` | `--data <parquet>` |
| threshold rule re-tuned (8 trials) | rule fixed (§4 "no setting"); the re-tuned rule is an extra row *, never used for H4 |
| CUSUM not listed | CUSUM included (§3, §4) |
| "beats only if CI > 0 AND validation FA ≤ 0.20" | same for "A beats B" (FA on the scored fold: TEST); "B beats A" needs only CI < 0 (H4 as written) |
| TEST unlock recorded once | same, plus the prereg `--force` re-run path, flagged as a deviation |

Additions not in the pre-registration, marked as such: `--labels`, NASIM default reference row,
tune-vs-val FA drift, model size per row.

## Reproduction check (validation only)

| Run | Reproduces | Result |
|---|---|---|
| Jeddah villa 1, 5 min, `split_jeddah_step2.json` | Step 2 | **exact** for rule, CUSUM, NASIM, GRU s0–2, 1D-CNN s0–2 (recall and FA/day), same settings, better DL = GRU |
| Sandia, 1 min, `split_sandia_D2.json` | D2 | **exact** for fixed rule, re-tuned rule, re-tuned NASIM, GRU s0–2, same settings |

Each was run twice (before and after the report fix); identical. New at 1 min (no earlier
number): CUSUM 77.9 % at 0.178, 1D-CNN 46.2–52.8 %, NASIM default 61.0 %.
Reports: `docs/dl_readiness/step4/repro_jeddah_v1/`, `repro_sandia/`.

## Commits

`a6753e3` reuse hooks · `dfa2fbf` score_all + 7 unit tests + split files · `6ba9502` dash for
nan · `ab1c25a` one comparison row per pair + both FA rates · reproduction reports · this file.

## Decisions and why

- Fixed after the first reproduction: mirrored comparison rows gave contradictory verdicts
  (rule over the FA budget). Now one row per pair with both FA/day values; decision rule unchanged.
- NASIM size is a proxy over all trees in the booster (early stopping keeps 20 extra rounds);
  re-tuned 1-min NASIM is tiny (0.8 KB).

## Open questions

1. Validation fold for new data: the pre-registration has none. If wanted, it needs deviation D3
   (e.g. 50 / 15 / 15 / 20 %) **before** the supervisor's data are scored.
2. `--labels` with start only uses a 30-min window [ASSUMPTION]; confirm with the bench protocol.

## Exact next step

When new data arrive: `dl.ingest` → `dl.score_all` (locked) → read the tune-fold report →
`--unlock-test` once → H4 verdict. Otherwise Step 5 (`docs/DL_READINESS_REPORT.md`).
