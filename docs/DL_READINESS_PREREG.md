# Pre-registration — deep-learning readiness (fair DL vs NASIM test)

Date: 2026-12-05. Branch `dl-readiness` (from `jeddah-transfer`). Written and committed
**before any number of Steps 2–4 exists.** Decisions of the project lead of 2026-12-05 are
marked [LEAD]. Anything not fixed here and decided later is reported as a deviation.

## 0. Why this exists

The GRU numbers so far (wind-lull recall: 14.6 % on the Jeddah TEST year, against NASIM-GBT
92.0 %) came from a GRU trained without class weighting, without tuning, capped at 25 epochs
(best epochs 22–24, so still improving), on raw `Tm, Ta, G, wind` only
(`docs/JEDDAH_TRANSFER_REPORT.md` §5 H4). Before the supervisor's data arrive, this plan fixes
a test in which deep learning gets the same inputs, the same budget and the same splits as
NASIM-GBT, so a result either way cannot be blamed on the set-up.

## 1. Data, splits and folds

All splits are chronological and use **whole local days**; no day is in two folds.

| Data set | fit | tune | report / TEST | Locked, never used here |
|---|---|---|---|---|
| Jeddah villa 1, 5 min (`dl.ingest` of `met_villa1_5min.csv`) | first 80 % of TRAIN days (2022-06-03 … 2023-01-04, 216 days) | last 20 % of TRAIN days (2023-01-05 … 2023-02-28, 55 days) | **report fold** = VAL, 2023-03-01 … 2023-05-31 (92 days) | Jeddah TEST year 2023-06-01 … 2024-06-03 (villa 1 and villa 2) |
| Sandia 2020, 5 min (`analysis.jeddah_after.sandia_frame`) | first 80 % of its fit days (the 133 days 2020-02-01 … 06-12) | last 20 % of those 133 days | **report fold** = its validation days 2020-06-13 … 07-16 (34 days) | Sandia TEST 2020-07-17 … 12-31 |
| New data (Step 4, `dl.score_all`) | first 60 % of complete days | next 20 % | **TEST** = last 20 %, scored once | — |

- "Complete day" = ≥ 80 % of daytime rows present (`docs/DL_DATA_CONTRACT.md` §3).
- The report folds of Steps 2–3 are **validation-only numbers**: those days were seen by
  earlier studies (thresholds of the frozen models), never by the models trained here.
  Every table that shows them is labelled "validation only".
- The Jeddah and Sandia TEST sets are **not scored** by any model in this branch.
- New data: the TEST fold is scored once; `dl.score_all` writes a marker
  `out/dl_readiness/<dataset>/TEST_EVALUATED.json` and refuses a second run without `--force`.
  A forced re-run is reported as a deviation.

## 2. Labels and scoring (unchanged, reused)

- Spike: rise ≥ 3 °C within 10 min with cos zenith ≥ 0.20 (`analysis.jeddah_transfer.label`
  at 5 min). Causes non-irradiance ("wind-lull") / irradiance / mixed by the existing rule.
- Training target: the first 10 min of each valid rise; the rest of the event window and
  low-sun events are masked out of training (`jeddah_transfer.targets`).
- Alarms: score ≥ threshold, then 10-min silence (`jeddah_transfer.score_alarms`).
- Scoring: `jeddah_transfer.score` with the scorer of the primary Jeddah result (an alarm in
  two overlapping windows goes to the earlier event); FA/day per 12 h of observed daytime.
- Operating point: on the **tune** fold, the threshold with the highest event recall at
  FA/day ≤ 0.20 (ties → wind-lull recall → fewer FA → stricter), `jeddah_transfer.pick`.
  If no threshold meets the budget, the one with the fewest FA/day, flagged.

## 3. Models

All models see **no wind** in the primary comparison [LEAD]: our rig has no anemometer.

| Model | Input at each 5-min step | Code |
|---|---|---|
| Threshold rule | 10-min rise of `Tm` ≥ 3 °C (this **is** the label at 5 min) | `jeddah_transfer.features(...)[:, 2]` |
| CUSUM | residual of `Tm` vs Faiman model, κ/h grid of the Jeddah study, chosen on tune | `jeddah_transfer.cusum_alarms` |
| NASIM-GBT | the 10 v1.0 no-wind features of the current step (`jeddah_transfer.features`, Faiman U fitted on fit days) | LightGBM |
| GRU | a **30-min window** (6 steps) of 13 channels: the same 10 features + `Tm`, `Ta`, `G` | `analysis.dl_models.CausalGRUNet` |
| 1D-CNN | the same 30-min window of the same 13 channels | `analysis.dl_models.CausalConv1DNet` (reused, no new model code [LEAD]) |

- The DL models therefore see everything NASIM sees, plus 30 min of history and the raw
  signals. Window steps before the first valid feature step of a segment are filled with
  that first valid step (edge padding, causal), so DL and NASIM can alarm on exactly the
  same rows. Windows never cross a segment (gap or day boundary).
- Input scaling: mean/std of the fit rows only.
- Class weighting for all trained models: positive weight √(n_neg / n_pos)
  (`weighting="sqrt"` in `dl_models.train_network`, `scale_pos_weight` in LightGBM).
- Seeds: trial sampler 0; final DL models seeds 0, 1, 2; LightGBM seed 0 (deterministic);
  bootstrap 2,000 day-block draws, seed 0; day subsets seeds 100, 101, 102.

## 4. Equal tuning budget

**8 trials per model per data set**, no more. Trial 0 is the model's existing default;
trials 1–7 are drawn at random from its space (sampler seed 0). Each trial trains on the fit
fold, early-stops on the **tune** fold only, picks its operating point on the tune fold, and is
ranked by its tune-fold operating point (same key as §2). The best trial's settings are final.

| Model | Trial 0 (default) | Search space |
|---|---|---|
| GRU | hidden 32, head 32, lr 2e-3, weight decay 1e-4 | hidden {16, 32, 64}; head {16, 32}; lr {1e-3, 2e-3, 5e-3}; weight decay {1e-4, 1e-3} |
| 1D-CNN | channels (24, 24, 24), kernel 3, dilations (1, 1, 1), head 32, lr 2e-3, wd 1e-4 | channels {(16,16,16), (24,24,24), (32,32,32)}; dilations {(1,1,1), (1,2,4)}; lr {1e-3, 2e-3, 5e-3}; weight decay {1e-4, 1e-3} |
| NASIM-GBT | `config.GBT_*`: 50 trees, depth 4, 15 leaves, lr 0.1, min child 50 | trees ≤ {50, 100, 200} with early stopping; depth {3, 4}; leaves {7, 15}; lr {0.05, 0.1, 0.2}; min child {20, 50, 100} |

- DL training: batch 512, at most 60 epochs, cosine learning rate, AdamW, patience 8 on the
  tune-fold loss; the best epoch is kept.
- LightGBM: early stopping 20 rounds on the tune-fold log loss.
- Threshold rule: no setting. CUSUM: the Jeddah κ × h grid (a grid, not trials; it is a
  baseline, not part of the DL-vs-NASIM budget).
- After selection, the DL model is retrained with seeds 0, 1, 2 (same settings); each seed gets
  its own tune-fold threshold. DL results are the mean over the 3 seeds, each seed also shown.

## 5. Metrics (all on the report fold in Steps 2–3, on TEST in Step 4)

1. **Event recall** (all valid spikes) at the tune-chosen operating point — primary.
2. **FA/day** (per 12 h daytime) — must be ≤ 0.20 on the scored fold to count as a win.
3. Wind-lull (non-irradiance) recall; recall by cause; precision; F1.
4. **Detection delay**: median minutes from the rise start (`start` of the event) to the first
   alarm, detected events only; also alarm → peak lead (existing).
5. **Size**: float32 weight bytes / 1024 (DL: `n_params × 4`; GBT: `(3 × internal nodes +
   leaves) × 4`, a proxy for threshold, feature index, child index and leaf value).
6. **ESP32 fit**: "fits" if the size is ≤ 64 KB [EST budget, about 1/8 of the ESP32's 520 KB
   SRAM and far below its 4 MB flash]. Not measured on the board in this branch.
7. 95 % intervals: day-block bootstrap; paired differences (DL − NASIM) on the same resampled
   days.

## 6. Hypotheses and decision rule

**Step 2 — fair baselines on existing data (descriptive, validation only).**
- **H2.1**: On the Jeddah and Sandia 5-min report folds, the better DL model (GRU or 1D-CNN,
  whichever has the better **tune**-fold score, chosen before the report fold is scored) vs
  NASIM-GBT, event recall. Prediction written now: NASIM-GBT ≥ DL (difference CI includes 0 or
  is negative), because at 5 min the label equals one NASIM input.
- **H2.2 (exploratory, [LEAD])**: GRU **with wind** (14 channels, its own 8 trials, same
  protocol) vs GRU without wind, on both report folds. Validation only, labelled exploratory;
  it exists so that removing wind cannot be blamed for a weak GRU.
- Also reported: threshold rule and CUSUM on the same folds.

**Step 3a — resolution vs amount of data (Sandia, validation only).**
- Sandia at native 1 min and at 5-min means; same day folds as §1.
- Each resolution uses its own labels: 1 min `analysis.sandia_spikes.label_1min`, NASIM 1-min
  features `analysis.sandia_transfer.build_features_1min` (no wind), DL window 30 min = 30
  steps of the same channels; 5 min as in §3. Scored with the same event-window rule and FA/day
  per 12 h.
- Training amount: all fit days, and 14 fit days (3 random subsets, seeds 100–102).
- Models: GRU and NASIM-GBT with the settings chosen in Step 2 on Sandia 5 min (no re-tuning).
- Reading rule: resolution effect = recall(1 min, all) − recall(5 min, all);
  amount effect = recall(5 min, all) − recall(5 min, 14 days). The larger one (outside the
  other's bootstrap interval) is named as the main cause of the GRU's drop; otherwise "not
  separable with these data".

**Step 3b — learning curve (Jeddah villa 1, validation only).**
- Training days {7, 14, 30, 60, 90, 180, all 216 fit days}; 3 random day subsets per size
  (seeds 100–102) from the fit fold; tune and report folds fixed; settings from Step 2 (no
  re-tuning per size); GRU and NASIM-GBT.
- Output: one matplotlib figure, recall vs training days (median, min–max) per model, FA/day in
  a second panel. The smallest size at which the GRU's median recall is within 5 pp of
  NASIM-GBT's at FA/day ≤ 0.20 is reported as "days DL needs here", or "not reached".
- This replaces the provisional 60-day / 100-spike minimum of the data contract.

**Step 4 — new data (the only confirmatory test).**
- **H4 (primary)**: on the TEST fold of the new data, the better DL model (chosen on the tune
  fold) vs NASIM-GBT, event recall, all models re-tuned on the new data's tune fold with §4.
- **Decision rule**, paired day-block bootstrap of (DL mean over 3 seeds − NASIM):
  - **DL beats NASIM** if the lower 95 % bound > 0 **and** DL's FA/day on TEST ≤ 0.20;
  - **NASIM beats DL** if the upper 95 % bound < 0;
  - otherwise **no difference shown**.
  - A DL win with size > 64 KB is reported as "better on the PC, not deployable on the ESP32".
- If the new data are at 5 min, the threshold rule is reported next to H4; if it is not
  beaten by either model, that is stated (the label equals an input).
- If the data are below the provisional minimum, H4 is still run and labelled
  "underpowered".

## 6a. Addendum for Step 3 — 2026-12-05, after Step 2, before any Step 3 number

Added at the lead's request [LEAD] or to fix details §6 left open. Step 2 results were known
when this was written; no Step 3 number was.

1. **Threshold rule in 3a and 3b** [LEAD], next to NASIM-GBT and the GRU: 10-min rise of `Tm`
   ≥ 3 °C (5 min: `features[:, 2]`; 1 min: the `rise_10m` feature), 10-min silence, no
   training. Question: does NASIM pull ahead of the rule at 1 min?
2. **Timing at 1 min** [LEAD]: in 3a, detection delay (rise start → first alarm) and alarm →
   peak lead, median with 95 % day-block bootstrap interval, for every detector and both
   resolutions.
3. **Secondary analysis, not in the original plan** [LEAD]: recall at a matched false-alarm
   level — each model's highest recall with FA/day ≤ 0.10 on the report fold, its threshold
   swept on the report fold itself (p for NASIM-GBT and DL, θ = 2.0 … 5.0 °C in 0.1 steps for
   the threshold rule). This is an oracle operating point, used only to compare models at the
   same false-alarm rate; it is labelled "secondary" wherever shown.
4. **1-min arm with the existing 1-min Sandia tools** [LEAD] (frozen 5-min Jeddah code not
   edited): labels `sandia_spikes.label_1min`; features `sandia_transfer.build_features_1min`
   (fixed v1.0 thermal parameters, no fitted Faiman U); training targets
   `detect.gbt.sample_targets` (minor rises and low-sun events neutral in training); alarms
   score ≥ threshold, 10-min silence; scoring `sandia_transfer.Scorer1Min`.
   **Parity rule:** minor rises (2–3 °C) are removed from the scored events, so an alarm on a
   2.9 °C rise is a false alarm at both resolutions, as in the 5-min scorer (in the Sandia §7
   study they were neutral). The grace windows stay each scorer's own (5 min: event end +
   5 min; 1 min: peak + 2 min); disclosed, not changed.
5. **Replicates:** "all fit days" = seeds 0, 1, 2; each random day subset = one model (seed 0),
   the 3 subsets being the replicates. 3a reports means; 3b median and min–max.
   In 3b the Faiman U of the 5-min features is fitted on the subset's own days. DL window at
   1 min: 30 steps of 13 channels (the 10 one-min features + `Tm`, `Ta`, `G`).
6. 3b's reading rule is unchanged (GRU median within 5 pp of NASIM-GBT at FA/day ≤ 0.20 on
   the report fold); the matched-FA version is given next to it as secondary.

## 6b. Deviations

**D1 — 2026-12-05, after the pre-registered 3a run, before the corrected run.**
Found: addendum §6a.4 made minor rises (2–3 °C) **neutral in 1-min training**
(`detect.gbt.sample_targets`) but **false alarms in 1-min scoring** (parity rule). The 1-min
models were never shown minor rises as negatives and were then charged for alarming on them.
Evidence (NASIM-GBT, all fit days, tune fold, 181 spikes and 172 minor rises): at p ≥ 0.95,
recall 89.5 % with 1.44 FA/day under the parity scorer, 0.07 FA/day with minor rises neutral.
The pre-registered tune rule then chose p = 0.999 (recall 0 %). The 5-min arm has no such
mismatch: there, minor rises are ordinary negatives in training and false alarms in scoring.
Change: a second, labelled run of 3a (`python -m dl.diagnostics resolution --minor-negative`)
where minor rises are ordinary negatives in 1-min training, as at 5 min; scoring unchanged.
Both runs are reported: the pre-registered one (`resolution.json`) and D1
(`resolution_D1_minor_negative.json`). Nothing else changes.

**D2 — 2026-12-05, after Step 3, before any D2 number [LEAD]: 1-min re-tune.**
Question: is "the threshold rule beats NASIM-GBT at 1 min" (D1: −27.7 pp, −38.1 to −18.9) real,
or an artefact of NASIM using its 5-min settings? Sandia only, validation and tuning days only,
TEST locked. Same folds as 3a, **all 106 fit days only** (no 14-day subsets). D1 labelling
throughout (minor 2–3 °C rises are ordinary negatives in training and false alarms in scoring).

1. **NASIM-GBT re-tuned at 1 min**: 8 trials (default first, 7 random, sampler seed 0) from the
   same space as §4, trained on the 1-min fit days, early stopping on the 1-min tune days,
   each trial's operating point and the trial ranking by the same rule (highest tune-fold
   recall at FA/day ≤ 0.20, `jeddah_transfer.pick` order).
2. **Threshold rule — checked: it was NOT tuned at 1 min.** In Step 3 it was fixed at
   T[k] − T[k−10] ≥ 3.0 °C (10-min silence). So D2 re-tunes it the same way: 8 trials (default
   (10 min, 3.0 °C) first, 7 random, seed 0) from window w ∈ {5, 10, 15, 20} min ×
   θ ∈ {2.0, 2.5, 3.0, 3.5, 4.0} °C, rise = T[k] − T[k−w] within a segment, ranked by the
   same tune-fold rule. The fixed rule is reported too.
3. **GRU — case "re-tuned".** Estimate before running: one 1-min epoch at hidden 64 (largest
   setting) = 7.5 s on this laptop (Step 3 smoke run); D1 1-min GRUs stopped at best epoch 2–4,
   so a run ends by ~12 epochs (~1.5 min). The §4 protocol is 8 trials (seed 0) + seeds 1, 2 of
   the best = 10 runs: ~15 min typical, ≤ 75 min if every run used all 60 epochs; under the
   2-hour limit. So the GRU is re-tuned at 1 min under the same rules (space of §4).
4. Also re-run in the same job (same resampled days, so all differences are paired): the
   fixed rule, NASIM-GBT and GRU with their Step 2 (5-min) settings.
5. **Reading rule, fixed now.** Primary D2 comparison: re-tuned NASIM-GBT − re-tuned rule,
   recall at the tune-chosen points on the report fold (34 days), 95 % day-block bootstrap:
   (a) CI entirely below 0 → "the rule beats NASIM at 1 min" stands;
   (b) CI includes 0 → "no detectable difference after re-tuning";
   (c) CI entirely above 0 → NASIM beats the rule at 1 min.
   Reported next to it: re-tuned NASIM − fixed rule, and the secondary matched-FA (≤ 0.10)
   recall of every detector. Median detection delay (rise start → first alarm) is given for
   detected spikes only.
6. The Step 3 result with 5-min settings (D1 row) stays the primary pre-registered number;
   D2 is reported next to it, never in its place.

**D3 — 2026-12-05, after Step 4, before any new data are scored [LEAD]: validation fold.**
1. **New-data split** (replaces the "New data" row of §1): complete days in date order,
   **50 % fit / 15 % tune / 15 % validation / 20 % TEST**. The TEST share is unchanged. Models
   and thresholds are selected on the tune days only; the default (TEST-locked) report scores
   the validation days; TEST is scored once with `--unlock-test`, as before.
2. **Reason:** in Step 2 and D2 the false alarms of the learned models were within the
   0.20 budget on the tune days (where the thresholds were chosen) but rose to 0.34–0.47 per
   day on the later report days (Step 2 Jeddah GRU 0.435, 1D-CNN 0.341; D2 re-tuned NASIM
   0.357), so a report on the selection days alone is optimistic.
3. **Verdict rule, checked, unchanged.** The pre-registered text (§6, Step 4) reads:
   "**DL beats NASIM** if the lower 95 % bound > 0 **and** DL's FA/day on TEST ≤ 0.20;
   **NASIM beats DL** if the upper 95 % bound < 0; otherwise **no difference shown**."
   It does include the FA condition for a DL win, and `dl.score_all` applies it (to the
   scored fold: validation days in the locked report, TEST when unlocked). The reverse
   direction has no FA condition, as written; it is not changed. The FA/day of both sides is
   always shown next to every verdict.
4. `--split` keeps working for explicit date ranges. The hypothesis H4 itself is unchanged.
5. The D3 dry runs on Jeddah and Sandia use only days before their locked TEST periods
   (Jeddah up to 2023-05-31, Sandia up to 2020-07-16), so no locked day is scored.

**D4 — 2026-12-05, after the independent audit (`docs/NEON_AUDIT_DL.md`, HIGH-3, on the local
branch `neon-audit-dl`), before any new number: point estimate of paired differences.**
1. Point estimates are reported as the observed difference with the day-block bootstrap 95 %
   interval. The pre-registered output (bootstrap mean) is kept next to it. No verdict rule
   changes.
2. Scope: only Step 2 (`dl/baselines.mean_diff`) reported the bootstrap mean as the point
   estimate; Step 3, D1, D2 and Step 4 (`dl/diagnostics.ci`, used by `dl.score_all`) already
   report the observed difference (bootstrap row 0, all days weight 1). The intervals are
   unchanged (same 2,000 draws, seed 0).
3. The Step 2 outputs are re-generated into new files (`docs/dl_readiness/step2_D4/`) with the
   observed difference added; the committed Step 2 files are not overwritten, and the bootstrap
   means in the new files must equal the committed ones.

**Erratum E1 — 2026-12-05, after the independent audit (MED-4, LOW-4). Wording only: no code,
no number and no rule changes; the text above is left as written.**
1. §3, CUSUM row: the baseline is **not** a residual of `Tm` vs the Faiman model. It is the
   increment CUSUM on `Tm`, S = max(0, S + (T[k] − T[k−1]) − κ), alarm at S ≥ h
   (`jeddah_transfer.cusum_alarms` → `sandia_transfer.cusum_inc_alarms_1min`); it reads no `Ta`,
   `G` or Faiman U. The Faiman residual enters NASIM-GBT and the DL models only through the
   features `cusum_d` and `cusum_S`. This is what every CUSUM number in this branch measured.
2. §6a.4, scorers: besides the grace windows, the two scorers also differ at the event start.
   The 5-min scorer counts an alarm for an event only after its start, start < t ≤ end
   (`analysis/jeddah_transfer.py:204`); the 1-min scorer includes the start itself,
   start ≤ t ≤ peak + 2 min (`analysis/metrics.py:55`). Disclosed, not changed.

## 7. Reporting commitments

- Every pre-registered number is reported, including failures, without re-splitting,
  re-tuning on report/TEST folds, adding features or changing budgets after seeing them.
- Any later change is listed as a deviation with its reason and date.
- Raw data and parquet files are never committed; only code, this plan, small result tables
  and figures (`out/` is git-ignored; committed copies go to `docs/dl_readiness/`).
