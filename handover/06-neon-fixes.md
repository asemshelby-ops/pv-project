# Handover 06 — fixes after the independent audit (Neon, `docs/NEON_AUDIT_DL.md`)

Date: 2026-12-05. Branch `dl-readiness` (pushed). The audit lives on the LOCAL branch
`neon-audit-dl` (commit `51a54a2`), read with `git show`, not merged. TEST of Sandia and Jeddah
still locked: `--unlock-test` was never run. No dl_readiness `TEST_EVALUATED.json` exists; the
only marker in the repo is `docs/jeddah_transfer/TEST_EVALUATED.json` from the earlier
`jeddah-transfer` study (`1e69def`) — this corrects "no `TEST_EVALUATED.json` anywhere" in
handover 05 (handover 05 itself is left as written).

## What was done (Part A)

Every finding was re-checked against the file:line Neon cites before acting.

| Finding | Check | Result |
|---|---|---|
| HIGH-1 asymmetric verdict rule | `dl/score_all.py:190-199`, prereg §6 Step 4 + D3 §3; FA values in `step4/repro_sandia` (NASIM 0.357, GRU 0.050, rule 0.208) and `d3_dryrun_sandia_preTEST` (rule 0.280) | holds → **fixed** (report §1 text; both sides' FA/day next to every "beats" in §1, §2, §4) |
| HIGH-2 NASIM circularity | label `analysis/jeddah_transfer.py:70`; feature list `detect/features.py:23-27` (`rise_10m` line 24), order `analysis/sandia_transfer.py:44`; filled `analysis/jeddah_transfer.py:159` (5 min) and `analysis/sandia_transfer.py:313` (1 min); rule rows `step2/results.md` (Jeddah 94.8 % at 0.000, Sandia 97.1 % at 0.000) | holds → **fixed** (report §2 rule row + disclosure, §4, §6) |
| HIGH-3 CI scope + bootstrap mean | `dl/baselines.py:198` returned the bootstrap mean; `dl/diagnostics.ci` (Steps 3–4, `dl.score_all`) already used row 0 = observed; seed spread Sandia 1D-CNN 79.8 / 57.7 / 69.2 % = 22.1 pp | holds → **fixed** (D4, code, re-run, report §1/§2/§8) |
| MED-1 size proxy | LightGBM 4.7.0 toy run: `num_trees 16 = best_iteration 16`, 36 eval rounds; every NASIM trial in `step2/{jeddah,sandia}.json` has `trees == best_iteration` | holds → **fixed** (report §8) |

Commits, in order:
1. `efc781d` — **D4** in `docs/DL_READINESS_PREREG.md`, committed and pushed alone, before any
   new number.
2. `b9ac1f8` — code: `dl.baselines.mean_diff` adds `"observed"` (difference on the scored days,
   all weights 1) next to the unchanged `[bootstrap mean, lo, hi]`; `--out` folder; table gets
   an "observed (D4)" column only when the field exists. Unit test
   `test_mean_diff_adds_observed_difference_and_keeps_bootstrap_triple`;
   `tests/test_dl_baselines.py`: 3 passed.
3. D4 re-run `python -m dl.baselines --out docs/dl_readiness/step2_D4` → new files
   `docs/dl_readiness/step2_D4/{jeddah,sandia}.json, results.md`. Step 2 files untouched.
4. Report (`docs/DL_READINESS_REPORT.md`) and this handover + napkin.

D4 re-run check (`python -m dl.baselines --out docs/dl_readiness/step2_D4`, Jeddah + Sandia,
~14 min): the validation rows and **every bootstrap triple [mean, lo, hi] are exactly equal**
(`==`) to `docs/dl_readiness/step2/*.json`; better DL by tune is unchanged (Jeddah GRU, Sandia
1D-CNN). Observed vs bootstrap mean, recall (pp):

| Pair | Jeddah obs / boot mean | Sandia obs / boot mean |
|---|---|---|
| GRU − NASIM | −27.083 / −27.052 | −15.385 / −15.250 |
| 1D-CNN − NASIM | −30.729 / −30.717 | −27.244 / −27.366 |
| GRU+wind − NASIM | −31.944 / −31.969 | −25.321 / −25.397 |
| GRU+wind − GRU | −4.861 / −4.917 | −9.936 / −10.148 |

No reported number changed: the report keeps the bootstrap mean and CI and gains the observed
value next to it (§2: Sandia −27.2 obs vs −27.4 mean; GRU+wind Sandia −9.9 vs −10.1). Handover 02's
Sandia GRU − NASIM "−15.2 pp" is the bootstrap mean; observed −15.4 (= Step 3's value).

## Decisions and why

- The verdict rule was **not** changed (pre-registered; changing it now would be a post-hoc
  change). The report now states the asymmetry and shows both FA/day values instead.
- The observed difference is added next to the bootstrap mean (not in its place), so the
  pre-registered Step 2 output stays reproducible from the same code.
- Only Step 2 was re-run: Steps 3, D1, D2, Step 4 already report the observed value (their JSONs
  store [observed, lo, hi]; no bootstrap mean was stored there, so the report shows "observed"
  only for them and says so in §1).
- No PDF regenerated: the repo has no PDF tool for this report (`docs/reports/src/build_report.py`
  builds only the NASIM model report).

## Disagreements

None of the four Part A findings was disputed. One nuance on HIGH-1: Neon's line reference
"`dl/score_all.py:247-248`" points at the report-header text of `dl.score_all`, which already
states the asymmetry; the gap was only in `DL_READINESS_REPORT.md`.

## Before H4 (Part B — not done; ask first)

1. **MED-2, 1-min thermal parameters.** `dl/diagnostics.py:54` calls
   `sandia_transfer.build_features_1min(frame, site=site)` without `model_params`, so 1-min
   `cusum_d`/`cusum_S` use `config.FAIMAN_U0/U1, AREA_M2, HEAT_CAPACITY_J_K` (synthetic Makkah
   values). Plan: deviation D5 committed alone ("at 1 min, Faiman U is fitted on the fit days as
   at 5 min, `jt.fit_u`, and passed as `model_params`"); pass it through `prepare_1min`; unit
   test that the fitted U reaches `thermal.step`; re-check that Sandia D2 numbers are only
   reproduced with the old flag (keep the old path selectable so D2 stays reproducible).
2. **MED-3, `better_dl` from seed 0 only.** `dl/score_all.py:311` (and `dl/baselines.py:221`)
   rank GRU vs 1D-CNN by the seed-0 best trial. Plan: D5/D6 deviation committed alone
   ("better DL = higher 3-seed mean tune-fold recall at the tune-chosen points, ties → fewer
   FA/day"); code change in `dl.score_all` only (Step 2 stays as run); unit test with seeds that
   flip the choice (as `repro_sandia` would: GRU 47.9 % vs 1D-CNN 51.7 % mean).
3. **MED-5, small/odd splits.** `default_split` gives empty folds for < 7 complete days;
   `--split` takes all calendar days, not `ingest.complete_days`. Plan: `SystemExit` with a clear
   message when any of fit/tune/val(/test) is empty; filter `--split` days to complete days with a
   printed note of the dropped days (deviation note: Step 2/D2 Sandia included 2 incomplete days,
   as pre-registered via `sandia_frame`); tests for n = 6, 7 and an incomplete day in `--split`.

## Remaining MEDIUM and LOW findings

| Finding | Agree? | Action | Reason |
|---|---|---|---|
| MED-4 prereg calls the CUSUM baseline a Faiman-residual CUSUM | Agree (verified: `analysis/jeddah_transfer.py:184-185` → `analysis/sandia_transfer.py:346-366`, raw `Tm` increments) | **Done (step 2)**: prereg erratum E1.1 (original §3 text kept) + note under report §5 table | Wording only |
| MED-6.1 handover 05 "no TEST_EVALUATED.json anywhere" | Agree | Done here (A5 in report §1; this handover) | — |
| MED-6.2 "Primary pre-registered" for the D1 −27.7 pp | Agree (prereg D2 item 6 calls the D1 row primary; literal run NASIM 0.0 %, `step3/results.md`) | **Done (step 2)**: report §4 "Primary result (D1-corrected, 5-min settings…)" + the invalid literal run named | Contradicted §8 |
| MED-6.3 "learned models ~4 min earlier (5.0 vs 9.0)" | Agree (D2 table: NASIM 5.0, GRU 4.3 / 5.3, rule 9.0) | **Done (step 2)**: report §4 "3.7–4.7 min earlier" with all four delays | Wording |
| MED-6.4 §5 "(identical to Step 2 and D2)" | Agree (`handover/04-dl-score-all.md:54-58`: Sandia 1-min 1D-CNN and CUSUM new in Step 4) | **Done (step 2)**: report §5 says which rows reproduce what | Wording |
| MED-6.5 citations (handover 02 instead of `frozen_val_selections.json`; 0.8 KB uncited) | Agree (`frozen_val_selections.json` gru seeds 0/1/2 val recall 32.6 / 37.2 / 34.1 %) | **Done**: 0.8 KB in step 1; 33–37 % now cites `frozen_val_selections.json` and `step2/results.md` with the seed values (step 2) | Wording |
| LOW-1 mid-segment NaN in `b.windows` | Agree (did not trigger on Jeddah/Sandia, per Neon) | Before H4 | Supervisor data may have intermittent channels; add `isfinite(W[fit])` assert |
| LOW-2 `--unlock-test` overwrite / git failure fails open | Agree | Before H4 | The unlock is the H4 audit trail; check `returncode`, append instead of overwrite |
| LOW-3.1 all trials over budget → highest recall wins | Partly (prereg §2 "fewest FA" is for thresholds; trial ranking "same key" is ambiguous) | Before H4, as a deviation if changed | Only matters if no trial meets the budget |
| LOW-3.2 `underpowered` counts rule spikes with `--labels` | Agree | Before H4 | Wrong flag on the H4 report with external labels |
| LOW-3.3 mutable `dg.MINOR_NEGATIVE` | Agree | Never (unless refactoring) | Works; style only |
| LOW-3.4 matched recall "0.0 %" when the 0.10 cap is unreachable | Agree | Before H4 | Print "—"; secondary metric only |
| LOW-4 5-min `start < t` vs 1-min `start <= t` | Agree (`analysis/jeddah_transfer.py:204`, `analysis/metrics.py:55`; 1-min `end` = peak) | **Done (step 2)**: prereg erratum E1.2 | Disclosure only |
| LOW-5 test gaps (TEST-corruption invariance, `--labels` end to end) | Agree | Before H4 | Protects the one confirmatory run |
| LOW-6 7-day GRU runs hit the 60-epoch cap | Agree (`learning_curve_runs.csv`: three 7-day GRU rows best_epoch 60.0; 14–216 days 7–30) | **Done (step 2)**: note in report §3 (generated `step3/results.md` left as committed) | Only the 7-day point |

## Step 2 (same day, after the lead's go): wording fixes, final check, full tests

- Wording fixes MED-4, MED-6.2–6.5, LOW-4, LOW-6 applied (table above); none disputed. No code
  change, no new number. Prereg: erratum E1 appended after D4, original text untouched.
- "beats" check (`beat|better than|outperform|win|tie`): 12 hits; lines with a definition or a
  question (rule text in §1, the §1 question, "AI beats a rule" in §6) need no FA. Five claims
  lacked both FA/day and were fixed: §2 heading, §2 "NASIM beats the better DL", §2 "rule ties
  NASIM", §2 "far better than the DL models", §6 "the rule wins". All claims now show both sides.
- Source check: added paths for the D3 dry-run file (§1), split shares (§7), fold sizes,
  bootstrap draws, 64 KB budget and the 30-min `--labels` window (§8).
- Full suite: `.venv/Scripts/python.exe -m pytest -q` → **705 passed, 1 skipped, 0 failed**
  (8.5 min). The skip was not named (rerun not worth 8.5 min); every skip marker in the suite
  is a gcc / optional-dependency gate.

## Open questions

1. Part B (MED-2, MED-3, MED-5) and the "before H4" LOW items: do them now, before the
   supervisor's data arrive?

## Exact next step

Report is ready for the PDF (made outside this session). Part B (MED-2, MED-3, MED-5) waits
for the supervisor's data; each item starts with its own deviation committed and pushed alone.
