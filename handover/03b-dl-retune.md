# Handover 03b — DL readiness, D2: 1-min re-tune (VALIDATION ONLY)

Date: 2026-12-05. Branch `dl-readiness` (pushed). Results: section "D2: 1-min re-tune" and
"Label circularity at 1 min" in `docs/dl_readiness/step3/results.md`; data `retune_D2.json`.
TEST sets of Sandia and Jeddah stayed locked.

## Commits (one per step)

| Step | Commit | What |
|---|---|---|
| 1 | `a3a42ac` | Deviation D2 in `docs/DL_READINESS_PREREG.md` §6b, committed and pushed alone before any D2 number |
| 2 | `ddcfb6f` | Label circularity note (no training) |
| 3 | `bb20675` | `dl/diagnostics.py retune` + 2 tests, before the run |
| 4 | `29ffc5e` | D2 results |
| 5 | this commit | this handover, napkin |

## What was done

- Checked: the 1-min threshold rule had **not** been tuned in Step 3 (fixed 10 min, 3.0 °C), so
  D2 re-tuned it too (window {5, 10, 15, 20} min × θ {2.0 … 4.0} °C, 8 trials).
- NASIM-GBT and the GRU re-tuned at 1 min: 8 trials each, same space and selection rule,
  D1 labelling. GRU case "re-tuned" (estimate ≤ 75 min worst case; actual whole job 14.1 min).
- Same job re-ran the fixed rule and the Step 2 (5-min-settings) models: identical to D1.
- Tests: `tests/test_dl_diagnostics.py` 4 passed (`rise_1min` equals the `rise_10m` feature).

## Result

- **Verdict (b): no detectable difference after re-tuning.** NASIM re-tuned − rule re-tuned:
  +6.7 pp (−1.4 to +15.0) in recall, but NASIM at 0.357 FA/day (above budget) vs 0.119.
- Rule re-tuned 64.6 % (10 min, 3.5 °C); NASIM re-tuned 71.3 %; GRU re-tuned 44.8 % (0.050 FA/day).
- The untuned rule (89.2 %) still beats re-tuned NASIM by 17.9 pp (−25.5 to −11.1); the fixed rule
  was never held to the tune-fold budget (0.259 FA/day there).
- Matched FA ≤ 0.10 (secondary): rule 62.6 %, NASIM 52.3–57.4 %, GRU 45.0–46.2 %.
- Re-tuning NASIM is worth +9.7 pp (+4.7 to +15.7): about 10 of the 27.7 pp gap was its 5-min
  settings. The Step 3 −27.7 pp stays the primary pre-registered number.
- Delay (detected spikes only): rule 9.0 min, NASIM 5.0, GRU 4.3–5.3.
- **Circularity:** the 1-min label is T[i] − min(T[i−10 … i]) ≥ 3.0 °C; the rule is
  T[k] − T[k−w] ≥ θ on the same unsmoothed signal. The tuned rule kept w = 10 min, θ = 3.5 °C:
  a stricter endpoint copy of the label, so its advantage is partly by construction.

## Decisions and why

- Primary D2 comparison = re-tuned NASIM vs re-tuned rule (symmetric), as written in D2 before the run.
- GRU re-tuned because the estimate was under 2 h.

## Open questions

1. For the paper: at 1 min no learned model is shown to beat a stricter copy of the label. A
   label not built from the same 10-min rise (e.g. a physics residual or an independent
   reference) is needed before "AI beats a rule" can be tested without circularity.
2. NASIM's re-tuned operating point misses the FA budget on the report fold (0.357): the
   1-min threshold does not carry from tune (May–June) to report (June–July) days.

## Exact next step

Step 4 (`python -m dl.score_all --data <parquet>`) — NOT started, waits for the lead.
