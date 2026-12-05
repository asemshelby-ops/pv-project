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
| MED-4 prereg calls the CUSUM baseline a Faiman-residual CUSUM | Agree (verified: `jeddah_transfer.cusum_alarms` → `sandia_transfer.cusum_inc_alarms_1min`, raw `Tm` increments) | Now-able: erratum line in prereg §6b + one line in report | Wording only; no number changes. Not in Part A, so left for the next step |
| MED-6.1 handover 05 "no TEST_EVALUATED.json anywhere" | Agree | Done here (A5 in report §1; this handover) | — |
| MED-6.2 "Primary pre-registered" for the D1 −27.7 pp | Agree | Now-able: say "primary (D1-corrected, 5-min settings)" | Contradicts §8 wording |
| MED-6.3 "learned models ~4 min earlier (5.0 vs 9.0)" | Agree (GRU 4.3 / 5.3 min, NASIM 5.0) | Now-able: quote both | Wording |
| MED-6.4 §5 "(identical to Step 2 and D2)" | Agree (Sandia 1-min 1D-CNN and CUSUM rows are new in Step 4) | Now-able | Wording |
| MED-6.5 citations (handover 02 instead of `frozen_val_selections.json`; 0.8 KB uncited) | Agree | 0.8 KB citation done (§8, with MED-1); the 33–37 % citation now-able | Wording |
| LOW-1 mid-segment NaN in `b.windows` | Agree (did not trigger on Jeddah/Sandia, per Neon) | Before H4 | Supervisor data may have intermittent channels; add `isfinite(W[fit])` assert |
| LOW-2 `--unlock-test` overwrite / git failure fails open | Agree | Before H4 | The unlock is the H4 audit trail; check `returncode`, append instead of overwrite |
| LOW-3.1 all trials over budget → highest recall wins | Partly (prereg §2 "fewest FA" is for thresholds; trial ranking "same key" is ambiguous) | Before H4, as a deviation if changed | Only matters if no trial meets the budget |
| LOW-3.2 `underpowered` counts rule spikes with `--labels` | Agree | Before H4 | Wrong flag on the H4 report with external labels |
| LOW-3.3 mutable `dg.MINOR_NEGATIVE` | Agree | Never (unless refactoring) | Works; style only |
| LOW-3.4 matched recall "0.0 %" when the 0.10 cap is unreachable | Agree | Before H4 | Print "—"; secondary metric only |
| LOW-4 5-min `start < t` vs 1-min `start <= t` | Agree | Now-able: disclose in prereg §6a.4 note | Disclosure; does not change conclusions |
| LOW-5 test gaps (TEST-corruption invariance, `--labels` end to end) | Agree | Before H4 | Protects the one confirmatory run |
| LOW-6 7-day GRU runs hit the 60-epoch cap | Agree | Now-able: one note in step3 results/report | Only the 7-day point |

## Open questions

1. Part B (MED-2, MED-3, MED-5) and the "before H4" LOW items: do them now, before the
   supervisor's data arrive?
2. The "now-able" wording items (MED-4, MED-6.2–6.5, LOW-4, LOW-6): one small report-only step?

## Exact next step

Ask the lead which of Part B / the wording items to do; each Part B item starts with its own
deviation committed and pushed alone.
