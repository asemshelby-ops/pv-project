# Independent Audit — `dl-readiness` Branch (`76234c1`)

**Verdict: YES AFTER FIXES (not safe to send as-is).**
No CRITICAL data-integrity, TEST-leakage, or pre-registration-order failure was found: Jeddah and Sandia TEST sets were never loaded or scored on `dl-readiness`, every pre-registration/deviation commit strictly precedes its results, and Step 4 reproductions match Step 2 and D2 to `0.00e+00`.
However, `docs/DL_READINESS_REPORT.md` has three HIGH issues that would invite sharp supervisor/reviewer pushback: it omits the asymmetry of the verdict rule (which lets NASIM or the threshold rule "beat" a rival while exceeding 0.20 FA/day), omits NASIM-GBT's own 5-min label-copy circularity (`rise_10m`) and the 5-min threshold-rule row in §2, and reports bootstrap-mean differences that disagree with its own table (`−27.4 pp` vs observed `−27.2 pp`) alongside CIs that exclude 3-seed variance.
It also contains a factual error in §8 claiming LightGBM keeps 20 post-early-stopping trees in the booster (LightGBM 4.7.0 rolls back to `best_iteration`), plus several MEDIUM code/protocol gaps for future 1-min supervisor data (hardcoded Makkah thermal parameters, seed-0-only `better_dl` selection, and small-N split crashes).
Fix the report's text/table discrepancies (HIGH-1 to HIGH-3, MED-1, MED-6) before sending to the supervisor, and address the `dl.score_all` issues (MED-2, MED-3, MED-5) before running `--unlock-test` on the supervisor's data.

---

## Audit Scope and Read-Only Verification Summary

- **Audited target:** `dl-readiness` at commit `76234c10cec65b8b7f317d5f0e287db6217e6d14` (audit branch `neon-audit-dl`).
- **Tests run (read-only):** `.venv\Scripts\pytest.exe tests/test_dl_ingest.py tests/test_dl_baselines.py tests/test_dl_diagnostics.py tests/test_dl_score_all.py tests/test_dl_models.py -v` → **23 passed in 4.64s**.
- **Read-only scripts run:** In-memory/temp-dir checks against `out/dl_readiness/*.parquet`, `docs/dl_readiness/*`, LightGBM 4.7.0 early stopping, D3 split rounding, `--labels` end-to-end synthetic run in `tempfile.TemporaryDirectory()`, and TEST-row corruption invariance. No existing workspace file was modified; `--unlock-test` was never invoked on real data.

### Quick Status by Audit Check (Checks 1–8)

| Check | Status | Summary with Evidence |
|---|---|---|
| **1. TEST leakage & lock integrity** | **PASS (with minor notes)** | No `dl_readiness` `TEST_EVALUATED.json` exists in git history or `out/dl_readiness/`. Note: `docs/jeddah_transfer/TEST_EVALUATED.json` exists from prior branch `jeddah-transfer` (`1e69def`, 2026-12-03), making `handover/05-dl-d3-report.md:4` ("no `TEST_EVALUATED.json` anywhere") imprecise. In-memory TEST-row corruption (`Tm=Ta=G=999` on TEST days) leaves `u`, `X`, `W`, `y`, `use` bit-identical for both 5-min and 1-min paths (both `unlock=False` and non-TEST rows under `unlock=True`). Segments break at every day and gap (`jeddah_ingest.py:92`, `dl/score_all.py:120`). Lock guard works as tested, with minor edge cases (LOW-2). |
| **2. Split & D3** | **PASS (with MEDIUM gaps)** | `default_split` (`dl/score_all.py:46-50`) uses whole-day chronological 50/15/15/20 % of `ingest.complete_days(df)` (no floating-point rounding drift for `n ≤ 1000`), but yields empty fold(s) when `n < 7` (MED-5). Step 2 / D2 / `repro_*` followed pre-registered splits (`jeddah_v1` 216/55/92; `sandia` 106/27/34, which includes 2 incomplete days via `sandia_frame` and `--split`, MED-5). D3 dry-run parquets genuinely stop before locked TEST (`jeddah_v1_preTEST.parquet`: max `2023-05-31 23:55:00`; `sandia_preTEST.parquet`: max `2020-07-16 17:59:00`). |
| **3. Pre-registration order** | **PASS** | Every pre-registration, addendum, and deviation commit strictly precedes its results commit (full list below). Zero `dl/` code diffs between each code commit and its results commit. |
| **4. Report numbers** | **PASS WITH FLAGS** | All primary values match their cited `results.md`/`.json` files, except: Step 2 Sandia paired diffs (`−27.4 pp`, `−10.1 pp`) are bootstrap means rather than observed diffs (`−27.2 pp`, `−9.9 pp`, HIGH-3); §8 LightGBM "20 extra rounds" claim is factually false (MED-1); several minor citation/rounding/wording slips (MED-6). Full table below. |
| **5. Verdict rule: code vs text** | **FAIL (Report text)** | Code matches prereg D3 §3 verbatim (`dl/score_all.py:190-199`), including the asymmetry ("A beats B" requires `FA_a ≤ 0.20`, "B beats A" has no FA check). `DL_READINESS_REPORT.md:16-18` omits the asymmetry (HIGH-1). |
| **6. Statistics** | **CONCERNS** | Day-block bootstrap (`n = 2000`, `seed = 0`) handles within-day clustering, but averaging 3 fixed seeds inside each day-resample omits seed variance (up to 22.1 pp spread on Sandia 1D-CNN), threshold-tuning variance, and multi-day autocorrelation; Step 2 `mean_diff` reports bootstrap mean instead of observed diff (HIGH-3). Recall, FA/day (per 12 observed daytime hours), matched recall (oracle sweep on scored fold), and median delay (detected spikes only) verified in code. |
| **7. Label circularity** | **PARTIAL** | 1-min label vs rule statement is mathematically accurate (0 cases of `rule_fires & ~label_cond` on Sandia; all 7 fixed-rule FAs occur 3–5 min after a real spike peak due to `GRACE = 2 min` vs 10-min silence). However, `DL_READINESS_REPORT.md` §2/§4 omits that NASIM-GBT itself receives `rise_10m` directly (exact 5-min label copy) and hides the 5-min threshold rule from §2 (HIGH-2). |
| **8. Other pitfalls** | **ISSUES FOUND** | Hardcoded Makkah thermal parameters at 1 min (MED-2), seed-0-only `better_dl` selection (MED-3), CUSUM misdescribed in prereg as Faiman-residual CUSUM (MED-4), mid-segment NaN bug in `b.windows` (LOW-1), `--unlock-test` overwrite/git-error edge cases (LOW-2), unit-test gaps (LOW-5). |

---

## Findings (Ranked by Severity)

### CRITICAL

*None.* No TEST-set leakage, fabricated numbers, or post-hoc pre-registration reordering was found.

---

### HIGH

#### HIGH-1: Asymmetric verdict rule allows models over the 0.20 FA/day budget to "beat" rivals, and `DL_READINESS_REPORT.md` §1 omits this asymmetry
- **Evidence:**
  - Pre-registered rule (`docs/DL_READINESS_PREREG.md:142-145`, confirmed in D3 §3 lines 241–247):
    > "**DL beats NASIM** if the lower 95 % bound > 0 **and** DL's FA/day on TEST ≤ 0.20; **NASIM beats DL** if the upper 95 % bound < 0; otherwise **no difference shown**."
  - Code (`dl/score_all.py:190-199`):
    ```python
    if lo > 0 and fa_a <= jt.BUDGET + 1e-12:
        out = f"{a} beats {ref}" ...
    if hi < 0:
        return f"{ref} beats {a}"
    ```
    Notice `verdict()` never even receives `fa_ref`!
  - Real consequences already in committed outputs:
    - `docs/dl_readiness/step4/repro_sandia/results.md:59-61`: `"NASIM-GBT beats GRU"` and `"NASIM-GBT beats 1D-CNN"` even though NASIM-GBT has **0.357 FA/day** (nearly 2× the 0.20 budget) while GRU has 0.050 and 1D-CNN has 0.198.
    - `docs/dl_readiness/step4/repro_sandia/results.md:62` and `docs/dl_readiness/step4/d3_dryrun_sandia_preTEST/results.md:62`: `"Threshold rule (10 min, 3.0 °C) beats NASIM-GBT"` even though the threshold rule exceeds budget at **0.208** and **0.280 FA/day** respectively.
  - Report (`docs/DL_READINESS_REPORT.md:16-18`):
    > `A model "beats" NASIM only if the 95 % interval of the recall difference is above 0 **and** it stays within 0.20 false alarms per day; the false-alarm rates of both sides are always shown next to the verdict.`
    This states only the one-sided rule for beating NASIM and hides the fact that the reverse verdict (`NASIM beats DL` / `B beats A`) has **no** FA/day ≤ 0.20 requirement.
- **Why it matters:** A supervisor or reviewer reading §1 will assume the 0.20 FA/day budget applies symmetrically to both sides, and will immediately challenge `repro_sandia/results.md` where NASIM "beats" GRU at 0.357 vs 0.050 FA/day.
- **Suggested fix:** State the asymmetry explicitly in `docs/DL_READINESS_REPORT.md` §1 (matching D3 §3 and `dl/score_all.py:247-248`), noting that "NASIM beats DL" checks only `CI < 0` with no FA cap and why both FA rates must be read alongside any verdict. For future non-H4 comparisons (or via a pre-registered D4 before supervisor data), consider requiring `FA ≤ 0.20` symmetrically for any "beats" claim.

#### HIGH-2: Report omits that NASIM-GBT itself receives the 5-min label copy (`rise_10m`) and omits the 5-min threshold rule from §2
- **Evidence:**
  - At 5 min, the label crossing condition (`analysis/jeddah_transfer.py:70`) is `tm[i] - tm[i - 2] >= 3.0 °C` (`N10 = 2`). NASIM-GBT's feature column 2 (`analysis/jeddah_transfer.py:159`) is literally `X[i, 2] = tm[i] - tm[i - 2]` (`rise_10m`), and at 1 min (`analysis/sandia_transfer.py:313`) `X[i, 2] = tf - t_hist[-1 - 10]` (`rise_10m`) — the exact quantity of the threshold rule (`tests/test_dl_diagnostics.py:35-49`).
  - `docs/dl_readiness/step2/results.md:12,14,48,50`: on the 5-min validation folds, the untrained threshold rule gets **94.8 % at 0.000 FA/day** on Jeddah (identical to NASIM-GBT) and **97.1 % at 0.000 FA/day** on Sandia (ahead of NASIM-GBT's 96.2 % at 0.150 FA/day).
  - `docs/DL_READINESS_PREREG.md:110-111` and `handover/02-dl-fair-baselines.md:52-53` explicitly warn about this, yet `docs/DL_READINESS_REPORT.md` §2 (`lines 20-32`) drops the threshold rule (and CUSUM) from the table entirely and never mentions that `rise_10m` is one of NASIM's 10 input features. Even §4 (`lines 58-62`) attributes circularity only to the threshold rule ("Why the rule looks so good").
- **Why it matters:** Without disclosing that `rise_10m` is a direct input to NASIM-GBT (and that the 0-parameter threshold rule ties/beats NASIM at 5 min), §2 and §3b make NASIM-GBT look dramatically superior to DL on general thermal physics when at 5 min a decision tree can trivially split on the exact label formula `X[:, 2] >= 3.0` from just 14 days of data. (Note: DL models also receive `rise_10m` as 1 of 13 channels across 6 or 30 steps, so the fair comparison shows trees isolate a single crisp threshold feature far better than neural nets on small data — a valid, honest conclusion that becomes much stronger when stated plainly.)
- **Suggested fix:** Add the Threshold rule (and CUSUM) row to the §2 table in `docs/DL_READINESS_REPORT.md`, and state explicitly in §2 and §4 that `rise_10m` is one of NASIM-GBT's 10 input features (and one of DL's 13 channels), so 5-min NASIM recall is also aided by having the label formula as a feature.

#### HIGH-3: Confidence intervals understate total uncertainty (fixed 3 seeds, no tuning variance, small-N autocorrelation), and Step 2 reports bootstrap-mean differences that disagree with its own table
- **Evidence:**
  - **Bootstrap structure (`dl/baselines.py:186-198`, `dl/diagnostics.py:145-175`, `dl/score_all.py:206-224`):** All 95 % CIs use 2,000 paired whole-day percentile bootstrap draws (`seed = 0`). Resampling whole days properly accounts for within-day spike clustering (verified in `tests/test_dl_diagnostics.py:18-24`). However:
    1. Inside each day resample, the 3 DL seeds (`s0, s1, s2`) are averaged as **fixed fitted models** (`np.mean([st[k][c] for k in a])`, `dl/baselines.py:195`; `mean_frame`, `dl/diagnostics.py:175`). This excludes training-seed variance, hyperparameter-search variance, and tune-fold threshold variance. For example, on Sandia Step 2 (`docs/dl_readiness/step2/results.md:54-56, 67`), 1D-CNN seeds span **22.1 pp** (`79.8 %, 57.7 %, 69.2 %`), yet the 95 % CI for `1D-CNN − NASIM` is only **13.0 pp** wide (`−34.3` to `−21.3`).
    2. Plain i.i.d. day resampling ignores multi-day synoptic/seasonal weather autocorrelation, and percentile intervals on small day counts (`n = 34` in Sandia Step 2/D2; `n = 25` in Sandia D3 dry run) tend to under-cover.
  - **Bootstrap mean vs observed difference bug in Step 2 (`dl/baselines.py:198`):** `mean_diff()` returns `[float(x[c].mean()), quantile(0.025), quantile(0.975)]` (the bootstrap mean, NOT the observed difference), whereas `dl/diagnostics.py:169-171` (Step 3 and Step 4) fixes this to `frame[c].iloc[0]` (exact observed difference). Because recall is a ratio of random sums (`Σ tp / Σ n`), finite-sample ratio bias shifts the bootstrap mean on 34 Sandia days:
    - Sandia `1D-CNN − NASIM` (`docs/DL_READINESS_REPORT.md:27`, `step2/sandia.json`): observed `68.910 % − 96.154 % = −27.244 pp` (`−27.2 pp`; rounded table `68.9 − 96.2 = −27.3 pp`), but report prints **`−27.4 pp`** (bootstrap mean `−27.366 pp`).
    - Sandia `GRU − NASIM`: Step 2 (`step2/results.md:66`, `handover/02:38`) prints **`−15.2 pp`** (bootstrap mean `−15.250`), while Step 3 (`step3/results.md:44`) on the exact same predictions prints **`−15.4 pp`** (observed `−15.385`).
    - Sandia `GRU+wind − GRU` (`docs/DL_READINESS_REPORT.md:29`, `step2/results.md:69`): observed `70.833 % − 80.769 % = −9.936 pp` (`−9.9 pp`), but report prints **`−10.1 pp`** (bootstrap mean `−10.148`).
- **Why it matters:** A supervisor checking `68.9 − 96.2` in the very first results table gets `−27.3` (exact `−27.2`), not `−27.4`, and the CIs can be misread as full model-class uncertainty rather than conditional day-sampling uncertainty for 3 fixed trained checkpoints.
- **Suggested fix:** Add a sentence in §1 or §8 of `docs/DL_READINESS_REPORT.md` clarifying that the day-block bootstrap CIs quantify evaluation-day sampling uncertainty for the 3 fixed trained models (excluding seed, training-set, and threshold-selection variance, and assuming day-to-day independence, so intervals are likely narrow on 25–34 days). Footnote or correct the Step 2 paired point estimates (reporting observed differences `−27.2 pp` / `−9.9 pp` alongside the bootstrap CIs, or fixing `dl/baselines.py:198` to use row 0 as `dl/diagnostics.py:170` does).

---

### MEDIUM

#### MED-1: Factual error in `DL_READINESS_REPORT.md` §8 claiming LightGBM's size proxy includes 20 post-early-stopping trees
- **Evidence:**
  - `docs/DL_READINESS_REPORT.md:111-112` (and `handover/04-dl-score-all.md:70-71`):
    > "NASIM's size is a proxy: all trees in the booster, including the 20 rounds trained after the best iteration (e.g. 0.8 KB for the re-tuned 1-min model)."
  - Verified empirically in `.venv` (`lightgbm==4.7.0`) with `LGBMClassifier(n_estimators=200, learning_rate=0.2, num_leaves=15)` and `callbacks=[lgb.early_stopping(20, verbose=False)]`:
    ```
    num_trees: 9 best_iteration: 9 clf.best_iteration_: 9 df_unique_trees: 9 n_eval_rounds: 29
    ```
  - Also verified in `docs/dl_readiness/step2/sandia.json`: every early-stopped NASIM trial has `trees == best_iteration` (e.g., `trees: 55, best_iteration: 55`; `trees: 18, best_iteration: 18`).
- **Why it matters:** In LightGBM 4.x, `early_stopping(20)` rolls back the booster to `best_iteration` (dropping the 20 trailing rounds). That is actually *why* the re-tuned 1-min NASIM is only 0.8 KB (~7–8 trees), not despite 20 extra trees. Claiming the opposite is an easily disprovable technical error.
- **Suggested fix:** Correct `docs/DL_READINESS_REPORT.md:111-112` to state that NASIM's size is a node-count proxy over the `best_iteration` trees retained after early stopping (not C code size or runtime RAM), and cite `docs/dl_readiness/step4/repro_sandia/results.md` for the `0.8 KB` figure.

#### MED-2: 1-minute path in `dl.score_all` silently uses hardcoded Makkah synthetic thermal parameters instead of fitting Faiman U on fit days
- **Evidence:**
  - 5-min path (`dl/baselines.py:73-74`, used by `dl/score_all.py:134`): calls `u = jt.fit_u(frame, frame["date"].isin(fit).to_numpy())` and passes `u` to `jt.features(frame, u, site)` (matching `docs/DL_READINESS_PREREG.md:56`).
  - 1-min path (`dl/score_all.py:132` → `dl/diagnostics.py:54` → `analysis/sandia_transfer.py:224-232, 290-291`): calls `sandia_transfer.build_features_1min(frame, site=site)` with `model_params=None`, which passes `**{}` to `sim.thermal.step(...)`, silently falling back to `config.FAIMAN_U0 = 25.0`, `config.FAIMAN_U1 = 6.84`, `config.AREA_M2 = 0.648`, `config.HEAT_CAPACITY_J_K = 8700.0` (`config.py:17-20`).
  - Neither `dl/score_all.py`'s generated `results.md` nor `docs/DL_READINESS_REPORT.md` mentions this hidden fallback for future 1-min datasets (only `DL_READINESS_PREREG.md:170` mentions it specifically for Step 3a Sandia).
- **Why it matters:** The supervisor's data are expected at 1-min resolution (`DL_READINESS_REPORT.md:101`). If the supervisor's module has a different thermal mass or Faiman U than the synthetic BANINUAN 100 W estimates, `cusum_d` and `cusum_S` will have uncalibrated thermal residuals on the confirmatory H4 test, contradicting the 5-min protocol ("Faiman U fitted on fit days") without disclosure.
- **Suggested fix:** Either document this fixed-parameter fallback explicitly in `docs/DL_READINESS_REPORT.md` §7–8 and `dl/score_all.py`'s report header, or (before supervisor data, via a preregistered deviation) fit Faiman `u` on `fit` days in the 1-min path as at 5 min.

#### MED-3: `better_dl` (H2.1 / H4 primary DL selection) chooses between GRU and 1D-CNN using seed 0 only, ignoring seeds 1 and 2
- **Evidence:**
  - `dl/baselines.py:221` and `dl/score_all.py:311`:
    ```python
    better = max((b.GRU, b.CNN), key=lambda k: b.key(sel[k]["best"]["tune"], sel[k]["best"]["met"]))
    ```
    where `sel[k]["best"]["tune"]` comes from the 8-trial search run with **seed 0 only** (`dl/diagnostics.py:251`, `dl/baselines.py:159`).
  - Concrete flips already observed in committed Step 4 reports:
    - `docs/dl_readiness/step4/repro_sandia/results.md:23-28, 65`: GRU tune recalls are `55.8 / 50.8 / 37.0 %` (3-seed mean **47.9 %**), 1D-CNN tune recalls are `54.7 / 47.5 / 53.0 %` (3-seed mean **51.7 %**). Code picks **GRU** solely because seed 0 was `55.8 > 54.7` (on val, 1D-CNN also outperformed GRU: `50.4 %` vs `44.8 %`).
    - `docs/dl_readiness/step4/d3_dryrun_sandia_preTEST/results.md:23-28, 65`: GRU tune mean **49.1 %** (`59.1 / 43.5 / 44.8`), 1D-CNN tune mean **47.0 %** (`60.4 / 39.6 / 40.9`). Code picks **1D-CNN** solely because seed 0 was `60.4 > 59.1`.
- **Why it matters:** `DL_READINESS_PREREG.md:108-109, 140-141` says "whichever has the better tune-fold score" while §4 states "DL results are the mean over the 3 seeds". Selecting the primary H4 DL model on a single noisy seed when seed spread is 15–22 pp increases the chance of promoting the weaker architecture to H4.
- **Suggested fix:** Disclose in `docs/DL_READINESS_REPORT.md` that `better_dl` is selected by seed-0 best tune trial (not 3-seed tune mean), or update `dl/score_all.py:311` (pre-registered before supervisor data) to rank GRU vs 1D-CNN by their 3-seed mean on the tune fold.

#### MED-4: Pre-registration misdescribes the CUSUM baseline as "residual of `Tm` vs Faiman model"
- **Evidence:**
  - `docs/DL_READINESS_PREREG.md:55`: `| CUSUM | residual of Tm vs Faiman model, κ/h grid of the Jeddah study, chosen on tune | jeddah_transfer.cusum_alarms |`
  - Actual implementation: `analysis/jeddah_transfer.py:184-185` (`cusum_alarms(tm, seg, kappa, h)`) calls `analysis/sandia_transfer.py:346-366` (`cusum_inc_alarms_1min`), which computes `S = max(0.0, S + (ti - prev) - kappa_1m)` — a **raw temperature-increment CUSUM** that never reads `Ta`, `G`, or Faiman `u`. (`dl/baselines.py:208` and `dl/score_all.py:139-142` both call this increment CUSUM.) The Faiman thermal residual is used only inside NASIM's features `cusum_d` and `cusum_S` (`analysis/jeddah_transfer.py:147-152`).
- **Why it matters:** A reviewer reading the preregistration and code side-by-side will catch that the baseline CUSUM has no Faiman thermal model at all, only raw `ΔTm`.
- **Suggested fix:** Add a brief clarification in `docs/DL_READINESS_PREREG.md` (erratum note) and `docs/DL_READINESS_REPORT.md` noting that the standalone CUSUM baseline is increment CUSUM on `Tm`, while the Faiman residual enters NASIM-GBT/DL via features `cusum_d` and `cusum_S`.

#### MED-5: `--split` bypasses the complete-day filter (unlike `default_split`), and `default_split` produces empty folds when `n_days < 7`
- **Evidence:**
  - `dl/score_all.py:46-50`: `default_split(df)` calls `days = ingest.complete_days(df)` (≥ 80 % daytime rows) and slices at `int(0.5 * n)`, `int(0.65 * n)`, `int(0.8 * n)`. For `n = 1..6`, at least one fold is empty (e.g., `n = 6` → `fit=3, tune=0, val=1, test=2`; `n = 4` → `fit=2, tune=0, val=1, test=1`), with no guard against empty `fit` or `tune` before training/early stopping crashes.
  - `dl/score_all.py:300-301`: `days = sorted(df["t_local"].dt.strftime("%Y-%m-%d").unique())`; `folds = split_from_file(split, days) if split else default_split(df)`. Because `split_from_file` receives ALL calendar days instead of `complete_days(df)` (and `dl/baselines.py:57` uses `sandia_frame()` which also takes all days), Sandia Step 2, Step 3, D2, and `repro_sandia` included **2 incomplete days** (`2020-02-27` with 498/720 = 69.2 % rows in `fit`, and `2020-06-16` with 539/720 = 74.9 % rows in `val` → 167 days), whereas `d3_dryrun_sandia_preTEST` (`default_split`) dropped them (165 complete days → 82/25/25/33).
- **Why it matters:** While Step 2/D2 matched the pre-registered Sandia row (`sandia_frame`, 133 + 34 = 167 days), any user passing `--split` on new data silently skips the ≥ 80 % complete-day rule of `DL_DATA_CONTRACT.md` §3, and running `dl.score_all` on a short pilot dataset (< 7 complete days, which `dl.ingest` explicitly allows with a warning) will crash in `gbt_fit`/`dl_fit`.
- **Suggested fix:** Add a minimum-day check in `default_split` (raise a clear `SystemExit` if any of `fit`/`tune`/`val`/`test` is empty, i.e. `< 7` complete days), and either filter `--split` to `complete_days(df)` by default or print a warning when incomplete days are included.

#### MED-6: Imprecise wording and citation slips across `DL_READINESS_REPORT.md` and `handover/05`
- **Evidence:**
  1. `handover/05-dl-d3-report.md:3-4`: claims `(no TEST_EVALUATED.json anywhere)`. Actually `docs/jeddah_transfer/TEST_EVALUATED.json` exists in the repo (commit `1e69def`, 2026-12-03, from the prior `jeddah-transfer` study — not `dl-readiness`).
  2. `docs/DL_READINESS_REPORT.md:52`: labels the `−27.7 pp` D1 result `"Primary pre-registered result"`, whereas the literal pre-registered run (`docs/dl_readiness/step3/resolution.json`) gave 0.0 % recall for NASIM due to the D1 training/scoring bug; §8 (`lines 109-110`) correctly calls D1 a deviation, creating a wording contradiction between §4 and §8.
  3. `docs/DL_READINESS_REPORT.md:61-62`: says `"The learned models alarm about 4 min earlier (delay 5.0 vs 9.0 min, detected spikes only)"` — `5.0 min` is NASIM only; re-tuned GRU is `5.3 min` (3.7 min earlier) and 5-min-settings GRU is `4.3 min` (4.7 min earlier) (`docs/dl_readiness/step3/results.md:124-126`).
  4. `docs/DL_READINESS_REPORT.md:68`: parenthetical `"(identical to Step 2 and D2)"` covers a table containing Sandia 1-min 1D-CNN and CUSUM, which were **not** in D2 (`handover/04-dl-score-all.md:57-58` notes they are new).
  5. `docs/DL_READINESS_REPORT.md:30-31`: cites `handover/02-dl-fair-baselines.md` for `33–37 %` instead of the primary committed file `docs/jeddah_transfer/frozen_val_selections.json:643,667,691` (`32.6 / 37.2 / 34.1 %`), and §8 (`line 112`) gives `0.8 KB` with no file citation (`docs/dl_readiness/step4/repro_sandia/results.md:22`).
- **Why it matters:** Supervisors and reviewers check exact wording and citations; small contradictions like "Primary pre-registered" vs "labelled deviation" or "no `TEST_EVALUATED.json` anywhere" undermine trust in an otherwise disciplined workflow.
- **Suggested fix:** Tighten these five sentences in `docs/DL_READINESS_REPORT.md` (and note the prior `jeddah_transfer` marker separately if `handover/05` is shared): call `−27.7 pp` "Primary (D1-corrected, 5-min settings)", quote both NASIM (`5.0`) and GRU (`4.3–5.3`) delays, clarify which §5 rows are new vs reproduced, and cite primary JSON/MD result files directly.

---

### LOW

#### LOW-1: Latent mid-segment NaN propagation bug in `dl/baselines.py:86-95` (`windows`)
- **Evidence:** `b.windows(feats, ok, seg, n)` computes only `first = min(idx where ok)` per segment and indexes `take = max(idx - arange(n-1, -1, -1), first)`. Verified with a minimal 5-row test (`feats=[1, 2, nan, 4, 5]`, `ok=[F, T, F, T, T]`, `n=3`): row 3 (`ok=True`) receives `[2.0, nan, 4.0]` and row 4 receives `[nan, 4.0, 5.0]`. Because `dl_models.fit_scaler(W, fit)` (`analysis/dl_models.py:94-95`) uses `np.mean`/`np.std` (not `nanmean`), any single mid-segment NaN inside `fit` poisons the scaler with `NaN`. Confirmed empirically that this did **not** trigger on Jeddah or Sandia Step 2 (`nan_in_W=False`, `nan_in_Ww=False`).
- **Why it matters:** On any future dataset with an intermittent missing optional channel (e.g., `wind`) inside a contiguous segment, `GRU+wind` (or any model with a mid-segment `~ok` row) would silently zero out that channel via `np.nan_to_num`.
- **Suggested fix:** Treat `~ok` rows as segment breaks when building windows (or forward-fill/mask `~ok` before windowing and verify `np.isfinite(W[fit]).all()` inside `dl_fit`).

#### LOW-2: `--unlock-test` lock guard edge cases (`dl/score_all.py:68-84`)
- **Evidence:**
  1. `dl/score_all.py:83`: `marker.write_text(json.dumps(rec, indent=1))` **overwrites** `TEST_EVALUATED.json` on `--unlock-test --force`, erasing the original unlock's `commit`, `time_utc`, and `run_dir`.
  2. `dl/score_all.py:68-69, 73`: `_git()` does not check `returncode`; if `git` fails (e.g., run outside a git repo or `git` missing), `stdout` is `""`, which passes the clean-tree check (`if git("status", "--porcelain").strip():`).
  3. `dl/score_all.py:303`: the marker path depends only on `data.stem` (`out/dl_readiness/<stem>/TEST_EVALUATED.json`), not a file hash, and locked runs (`unlock=False`, line 313) record `HEAD` without noting dirty-tree status.
- **Why it matters:** A forced re-run loses the audit trail of the first TEST evaluation, and a failed `git` invocation fails open instead of failing closed.
- **Suggested fix:** Check `returncode == 0` in `_git()` (raise `SystemExit` on failure), append each unlock to a list in `TEST_EVALUATED.json` rather than overwriting, and append `-dirty` to `res["commit"]` when `git status --porcelain` is non-empty on locked runs.

#### LOW-3: Minor fallback, global-state, and `--labels` edge cases in `dl/`
- **Evidence:**
  1. **Budget-miss fallback (`dl/baselines.py:141-144`):** `key(stats, met)` returns `(met, recall, lull, -FA_per_day)`. If all 8 trials fail to meet `FA/day <= 0.20` (`met == False` for all), `max(trials, key=...)` picks the highest `recall` rather than the fewest `FA/day` as required by `docs/DL_READINESS_PREREG.md:46` and `analysis/jeddah_transfer.py:300`.
  2. **External `--labels` ignored by `underpowered` (`dl/score_all.py:299, 318`):** `q = ingest.quality(df)` always counts spikes via the automatic 5-min temperature-rise labeller, so passing `--labels` still sets `underpowered` from the temperature-rise count rather than the external label count. (End-to-end synthetic check of `--labels` in a temp dir passed for both 5-min and 1-min tuning/scoring, though `dl/diagnostics.py:160` emits a `RuntimeWarning: invalid value encountered in divide` for `recall_non_irradiance` since external events have `cause="external"`.)
  3. **Mutable global flag (`dl/diagnostics.py:44, 262`, `dl/score_all.py:131`):** `dg.MINOR_NEGATIVE` is mutated in place without being passed as a parameter.
  4. **Silent `0.0 %` matched recall (`dl/diagnostics.py:99-100`):** When no threshold in `P_GRID_DENSE` (up to `0.999`) meets `FA/day ≤ 0.10`, `best_at()` returns `recall: 0.0, FA_per_day: np.nan`, printed as `0.0 %` in `results.md` without noting the cap was unreachable (seen in `docs/dl_readiness/step4/d3_dryrun_jeddah_v1_preTEST/results.md:26` and `d3_dryrun_sandia_preTEST/results.md:52`).
- **Why it matters:** Small surprises when running `dl.score_all` on new supervisor data with `--labels` or poorly calibrated DL models.
- **Suggested fix:** Return `(False, -FA_per_day, recall, ...)` when `not met` in `b.key()`, pass `minor_negative` as an explicit argument to `prepare_1min`, compute the `--labels` spike count for `underpowered` when `--labels` is set, and print `—` (not `0.0 %`) when `best_at` finds no threshold under the 0.10 cap.

#### LOW-4: Undisclosed strict vs inclusive onset matching boundary between 5-min and 1-min scorers
- **Evidence:** 5-min `analysis/jeddah_transfer.py:204` matches `(s0 < t) & (t <= s1)` (strict `<` on `start`), whereas 1-min `analysis/metrics.py:55` (called via `Scorer1Min`) matches `(s0 <= t) & (t <= s1 + GRACE)` (inclusive `<=` on `start`, crediting a delay-0 alarm at the onset minimum before temperature has risen). Meanwhile `docs/DL_READINESS_PREREG.md:175-176` discloses only the trailing grace-window difference (+5 min vs +2 min).
- **Why it matters:** Minor comparability asymmetry between 5-min and 1-min arms in Step 3a (unlikely to change conclusions, since 1-min median delays are 4–9 min).
- **Suggested fix:** Mention the `start <= t` vs `start < t` boundary next to the grace-window note in `docs/DL_READINESS_PREREG.md` §6a.4 (or align when refactoring scorers).

#### LOW-5: Unit-test coverage gaps in `tests/test_dl_*.py`
- **Evidence:** All 23 tests in `tests/test_dl_*.py` pass and contain real assertions (no empty/no-op tests). However, `tests/test_dl_baselines.py` has only 2 tests (no tests for `prepare`, `gbt_fit`, `dl_fit`, or `mean_diff`), and `tests/test_dl_score_all.py` has no end-to-end test of `run()`, no TEST-row corruption invariance test, no test of `--labels` through `detector_data()`/`score_fold()`, and `test_verdict_needs_ci_above_zero_and_fa_within_budget` (`tests/test_dl_score_all.py:75-80`) never tests the asymmetric `FA_ref > 0.20` case.
- **Why it matters:** Regressions in TEST isolation, `--labels` integration, or bootstrap aggregation would not be caught by `pytest`.
- **Suggested fix:** Add a fast synthetic TEST-corruption invariance test for `detector_data()` (5-min and 1-min) and an end-to-end `--labels` test to `tests/test_dl_score_all.py`.

#### LOW-6: Step 3b 7-day GRU subsets hit the 60-epoch cap
- **Evidence:** `docs/dl_readiness/step3/learning_curve_runs.csv:3,5,7`: all three 7-day GRU subsets ended with `best_epoch = 60.0` (the maximum in `dl/baselines.py:130`). All 14–216-day subsets stopped early (`best_epoch` 7–30).
- **Why it matters:** Strictly speaking, only the 7-day GRU learning-curve point was epoch-capped; the 14–216-day plateau and "not reached" conclusion are unaffected.
- **Suggested fix:** Note in `docs/dl_readiness/step3/results.md` (if revised) that 7-day GRU runs hit the 60-epoch cap.

---

## Check 4: Number-Check Table (`docs/DL_READINESS_REPORT.md`)

Every numerical claim in `docs/DL_READINESS_REPORT.md` checked against its cited committed file(s) and underlying `.json`:

| Report Section (Line) | Number in Report | Cited File | Value Found (MD / JSON) | Match? |
|---|---|---|---|---|
| §1 (L12) | Prereg commit `466a18f` | `docs/DL_READINESS_PREREG.md` / git | `466a18f` | Yes |
| §1 (L14–17) | `8` trials, `3` seeds, `≤ 0.20` FA/day, `95 %` CI | `docs/DL_READINESS_PREREG.md` | `8`, `0,1,2`, `0.20`, `95 %` | Yes |
| §2 (L26) | Jeddah `92 days` | `docs/dl_readiness/step2/results.md:8` | `92 days` / `92` | Yes |
| §2 (L26) | Jeddah NASIM `94.8 %` at `0.000` FA/day | `step2/results.md:14` (`jeddah.json`) | `94.8 %`, `0.000` (`0.947917`, `0.000000`) | Yes |
| §2 (L26) | Jeddah GRU `67.7 %` at `0.435` | `step2/results.md:24` (`jeddah.json`) | `67.7 %`, `0.435` (`0.677083`, `0.434783`) | Yes |
| §2 (L26) | Jeddah 1D-CNN `64.1 %` at `0.341` | `step2/results.md:25` (`jeddah.json`) | `64.1 %`, `0.341` (`0.640625`, `0.340580`) | Yes |
| §2 (L26) | Jeddah Better DL−NASIM `GRU −27.1 pp (−32.7 to −21.9)` | `step2/results.md:8,30` (`jeddah.json`) | `GRU`, `-27.1 pp (-32.7 to -21.9)` (`-27.052` boot mean; `-27.083` obs) | Yes |
| §2 (L27) | Sandia `34 days` | `step2/results.md:44` (`sandia.json`) | `34 days` / `34` | Yes |
| §2 (L27) | Sandia NASIM `96.2 %` at `0.150` | `step2/results.md:50` (`sandia.json`) | `96.2 %`, `0.150` (`0.961538`, `0.149750`) | Yes |
| §2 (L27) | Sandia GRU `80.8 %` at `0.220` | `step2/results.md:60` (`sandia.json`) | `80.8 %`, `0.220` (`0.807692`, `0.219634`) | Yes |
| §2 (L27) | Sandia 1D-CNN `68.9 %` at `0.170` | `step2/results.md:61` (`sandia.json`) | `68.9 %`, `0.170` (`0.689103`, `0.169717`) | Yes |
| §2 (L27) | Sandia Better DL−NASIM `1D-CNN −27.4 pp (−34.3 to −21.3)` | `step2/results.md:44,67` (`sandia.json`) | `1D-CNN`, `-27.4 pp (-34.3 to -21.3)` (`-27.366` boot mean; **obs diff `-27.244` = `-27.2 pp`**) | **Yes (flagged: bootstrap mean ≠ obs diff; HIGH-3)** |
| §2 (L29) | GRU+wind Jeddah `−4.9 pp` | `step2/results.md:33` (`jeddah.json`) | `-4.9 pp` (`-4.917` boot mean; `-4.861` obs) | Yes |
| §2 (L29) | GRU+wind Sandia `−10.1 pp` | `step2/results.md:69` (`sandia.json`) | `-10.1 pp` (`-10.148` boot mean; **obs diff `-9.936` = `-9.9 pp`**) | **Yes (flagged: bootstrap mean ≠ obs diff; HIGH-3)** |
| §2 (L30–31) | Old→new GRU `33–37 % → 67–70 %` | `handover/02-dl-fair-baselines.md:50` | `33–37 %` (`frozen_val_selections.json`: `32.6–37.2 %`) → `67–70 %` (`jeddah.json`: `66.7–69.5 %`) | **Yes (rounded whole %; cites handover not primary JSON)** |
| §2 (L31) | `about 27 pp` below NASIM | `step2/results.md` | `-27.1 pp` / `-27.4 pp` (`-27.2` obs) | Yes (approx.) |
| §3 (L36) | 5→1 min costs GRU `30.5 pp (−42.5 to −20.8)` | `docs/dl_readiness/step3/results.md:41` (`resolution_D1_minor_negative.json`) | `−30.5 pp (−42.5 to −20.8)` (`[-30.513, -42.536, -20.804]`) | Yes |
| §3 (L36) | 5→1 min costs NASIM `34.6 pp (−43.0 to −28.0)` | `step3/results.md:41` (`resolution_D1_minor_negative.json`) | `−34.6 pp (−43.0 to −28.0)` (`[-34.615, -43.046, -28.049]`) | Yes |
| §3 (L37–38) | `106` to `14` days costs GRU `26.9 pp (+20.4 to +34.9)` | `step3/results.md:14,42` (`resolution_D1_minor_negative.json`) | `106`, `14`, `+26.9 pp (+20.4 to +34.9)` (`[26.923, 20.429, 34.867]`) | Yes |
| §3 (L38) | `106` to `14` days costs NASIM `4.5 pp (+2.7 to +6.6)` | `step3/results.md:42` (`resolution_D1_minor_negative.json`) | `+4.5 pp (+2.7 to +6.6)` (`[4.487, 2.667, 6.579]`) | Yes |
| §3 (L42–43) | 3b NASIM `94.5 %` at `14` days, `0` FA/day from `60` days | `step3/results.md:72,74-77` (`learning_curve.json`, `.csv`) | `94.5 %` (`94.531 %`), `0.000` (all subsets at 60–216d) | Yes |
| §3 (L43–44) | 3b GRU `37.0 %` (`7` d) → `72.4 %` (`90` d), `66–67 %` (`180–216` d) | `step3/results.md:71,75-77` (`learning_curve.json`) | `37.0 %` (`36.979`), `72.4 %` (`72.396`), `66.4 %` & `66.9 %` | Yes (66–67 % rounded) |
| §3 (L45) | Never within `5 pp` up to `216` days | `step3/results.md:82-83` (`learning_curve.json`) | `"not reached"`, `216` | Yes |
| §4 (L52–53) | Primary NASIM − rule `27.7 pp` fewer (`≥ 3.0 °C` / `10 min`), `(−38.1 to −18.9)` | `step3/results.md:45,138` (`resolution_D1_minor_negative.json`) | `−27.7 pp (−38.1 to −18.9)` (`[-27.692, -38.122, -18.875]`) | **Yes (flagged: from D1 run, not literal prereg run; MED-6)** |
| §4 (L54–56) | D2 NASIM − re-tuned rule `+6.7 pp (−1.4 to +15.0)` | `step3/results.md:136` (`retune_D2.json`) | `+6.7 pp (−1.4 to +15.0)` (`[6.667, -1.442, 14.952]`) | Yes |
| §4 (L55–56) | D2 FA/day NASIM `0.357` vs rule `0.119` (budget `0.20`) | `step3/results.md:122,124` (`retune_D2.json`) | `0.357` (`0.3569`), `0.119` (`0.1190`) | Yes |
| §4 (L56–57) | Untuned rule `89.2 %`, `17.9 pp` more than re-tuned NASIM | `step3/results.md:121,137` (`retune_D2.json`) | `89.2 %` (`89.231`), `−17.9 pp` (`-17.949`) | Yes |
| §4 (L58–59) | Label `≥ 3.0 °C` / `10 min`; re-tuned rule `3.5 °C` | `step3/results.md:93,122` (`retune_D2.json`) | `3.0 °C`, `10 min`, `3.5 °C` | Yes |
| §4 (L61–62) | Learned models `4 min` earlier (`5.0` vs `9.0 min`) | `step3/results.md:121-126` (`retune_D2.json`) | NASIM `5.0`, Rule `9.0`; **GRU `4.3` (5m) / `5.3` (re-tuned)** | **Partial (5.0 is NASIM only, not GRU; MED-6)** |
| §5 (L73) | Jeddah NASIM FA `0.000 → 0.000` | `docs/dl_readiness/step4/repro_jeddah_v1/results.md:22,47` | `0.000 → 0.000` | Yes |
| §5 (L74) | Jeddah GRU FA `0.182 / 0.164 / 0.109 → 0.435 / 0.467 / 0.402` | `repro_jeddah_v1/results.md:23-25,48-50` | `0.182 / 0.164 / 0.109 → 0.435 / 0.467 / 0.402` | Yes |
| §5 (L75) | Jeddah 1D-CNN FA `0.164 / 0.182 / 0.182 → 0.315 / 0.370 / 0.337` | `repro_jeddah_v1/results.md:26-28,51-53` | `0.164 / 0.182 / 0.182 → 0.315 / 0.370 / 0.337` | Yes |
| §5 (L76) | Jeddah CUSUM FA `0.182 → 0.413` | `repro_jeddah_v1/results.md:20,45` | `0.182 → 0.413` | Yes |
| §5 (L73) | Sandia NASIM FA `0.185 → 0.357` | `docs/dl_readiness/step4/repro_sandia/results.md:22,47` | `0.185 → 0.357` | Yes |
| §5 (L74) | Sandia GRU FA `0.111 / 0.148 / 0.111 → 0.030 / 0.089 / 0.030` | `repro_sandia/results.md:23-25,48-50` | `0.111 / 0.148 / 0.111 → 0.030 / 0.089 / 0.030` | Yes |
| §5 (L75) | Sandia 1D-CNN FA `0.111 / 0.111 / 0.185 → 0.327 / 0.059 / 0.208` | `repro_sandia/results.md:26-28,51-53` | `0.111 / 0.111 / 0.185 → 0.327 / 0.059 / 0.208` | Yes (note: new in Step 4, not in D2) |
| §5 (L76) | Sandia CUSUM FA `0.185 → 0.178` | `repro_sandia/results.md:20,45` | `0.185 → 0.178` | Yes (note: new in Step 4, not in D2) |
| §7 (L102) | Split `50 % / 15 % / 15 % / 20 %` | `docs/DL_READINESS_PREREG.md:234`, `dl/score_all.py:49` | `50 / 15 / 15 / 20 %` | Yes |
| §8 (L108) | Sandia `34 days`, Jeddah `92 days` | `step2/results.md`, `repro_*/results.md` | `34`, `92` | Yes |
| §8 (L111–112) | `20 rounds trained after the best iteration` included in size | *(no source cited)* | **False in LightGBM 4.7.0** (`num_trees == best_iteration == df_trees`; MED-1) | **NO (factual error)** |
| §8 (L112) | `0.8 KB` for re-tuned 1-min NASIM | *(no source cited)* | `0.8` in `repro_sandia/results.md:22,47` (`0.793 KB`) | **Yes (uncited in §8)** |
| §8 (L112) | `64 KB` ESP32 budget | `docs/DL_READINESS_PREREG.md:100`, `dl/baselines.py:31` | `64.0 KB` | Yes |
| §8 (L115) | `30 min` default window for start-only `--labels` | `dl/score_all.py:41` | `pd.Timedelta(minutes=30)` | Yes |

---

## Check 3: Pre-Registration vs Results Commit Order

Exact chronological order from `git log --format='%h %ad %s' --date=iso -- docs/DL_READINESS_PREREG.md docs/dl_readiness/ docs/DL_READINESS_REPORT.md` (oldest to newest), verified against file contents at each commit:

1. `466a18f` `2026-12-05 02:08:32 +0300` — **PREREG committed alone** (`docs/DL_READINESS_PREREG.md`, 158 lines).
   *(Code `09fc058` at `02:12:38`, zero `dl/` diff to results.)*
2. `6a204e4` `2026-12-05 02:21:44 +0300` — **First Step 2 results** (`docs/dl_readiness/step2/{jeddah.json,sandia.json,results.md}`). **✓ After `466a18f`.**
3. `34faee8` `2026-12-05 13:54:58 +0300` — **Prereg addendum §6a committed alone** (`docs/DL_READINESS_PREREG.md`, +32 lines).
   *(Code `a9c11d4` at `13:59:00`, zero `dl/` diff to results.)*
4. `04e6081` `2026-12-05 14:09:31 +0300` — **First Step 3 pre-registered results** (`docs/dl_readiness/step3/{resolution.json,learning_curve.json,learning_curve_runs.csv,fig_learning_curve.png}`). **✓ After `34faee8`.**
5. `3f61c65` `2026-12-05 14:09:31 +0300` — **Deviation D1 + `--minor-negative` flag** (`docs/DL_READINESS_PREREG.md` +15 lines, `dl/diagnostics.py`; parent `04e6081`, zero `dl/` diff to results).
6. `19d56cb` `2026-12-05 14:19:40 +0300` — **First D1 results** (`docs/dl_readiness/step3/{resolution_D1_minor_negative.json,results.md}`). **✓ After `3f61c65` (10 min 9 s later; matches 8.6 min runtime).**
7. `a3a42ac` `2026-12-05 14:44:03 +0300` — **Deviation D2 committed alone** (`docs/DL_READINESS_PREREG.md`, +33 lines).
   *(Label circularity note `ddcfb6f` at `14:44:31`, no training; code `bb20675` at `14:47:44`, zero `dl/` diff to results.)*
8. `29ffc5e` `2026-12-05 15:02:24 +0300` — **First D2 results** (`docs/dl_readiness/step3/{retune_D2.json,results.md}`). **✓ After `a3a42ac` (14 min 40 s after code; matches 14.1 min runtime).**
   *(Step 4 code `dfa2fbf`–`ab1c25a` `16:29:54`–`16:48:14`; Step 4 reproduction reports `9e22d53` at `17:10:03`, recording `commit: ab1c25a`, run start `16:48:17` and `16:53:07`.)*
9. `d8a8712` `2026-12-05 17:31:47 +0300` — **Deviation D3 committed alone** (`docs/DL_READINESS_PREREG.md`, +20 lines).
10. `7bd253e` `2026-12-05 17:31:58 +0300` — **D3 wording fix committed alone** (`docs/DL_READINESS_PREREG.md`, `0.36–0.47` → `0.34–0.47`).
    *(Code `a9049f6` at `17:32:26`, zero `dl/` diff to results.)*
11. `1afc589` `2026-12-05 17:56:07 +0300` — **First D3 dry-run results** (`docs/dl_readiness/step4/d3_dryrun_*`, recording `commit: a9049f6`, run start `17:32:30` and `17:36:29`). **✓ After `d8a8712` and `7bd253e`.**
12. `b30d220` `2026-12-05 17:56:08 +0300` — **Report** (`docs/DL_READINESS_REPORT.md`).
13. `76234c1` `2026-12-05 17:56:28 +0300` — **Handover 05** (`handover/05-dl-d3-report.md`).

All pre-registration ordering claims hold cleanly.

---

## Not Verified

1. **Full training re-execution from scratch:** I did not re-run `python -m dl.baselines`, `python -m dl.diagnostics`, or `python -m dl.score_all` on the full Jeddah or Sandia datasets (each takes 5–15 min and writes into `docs/` or `out/`); instead, I verified exact parity between committed Step 2/D2/Step 4 JSONs, code diffs, and in-memory `detector_data` invariance.
2. **`--unlock-test` on real data:** Forbidden by audit hard rules. Lock behavior was verified by code inspection (`dl/score_all.py:68-84, 305-307`) and unit tests (`tests/test_dl_score_all.py:47-58`).
3. **Working-tree cleanliness during historical locked runs:** `dl/score_all.py:313` records `git rev-parse --short HEAD` without a `-dirty` indicator, and `dl/baselines.py`/`dl/diagnostics.py` do not record `HEAD` at all. Commit timestamps and zero `dl/` diffs between code and result commits are consistent with clean runs, but cannot cryptographically prove working-tree cleanliness at runtime.
4. **Raw external source files vs ingested parquets:** I did not re-ingest `JeddahPV.xlsx` or `tmod_sample_data.nc` from scratch (verified `out/dl_readiness/*_preTEST.parquet` date bounds and completeness directly).
5. **Visual inspection of committed PNG figures:** I did not render/visually audit `fig_learning_curve.png` or `step4/*/fig_scores.png` pixel-by-pixel (verified the plotting code in `dl/diagnostics.py:354-378` and `dl/score_all.py:272-292`).
6. **ESP32 hardware fit (≤ 64 KB SRAM/flash):** Cannot be verified without hardware compilation/measurement; as the report states, 64 KB is an `[EST]` proxy.
