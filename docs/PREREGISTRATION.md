# NASIM Pre-Registration — Analysis Plan and Experimental Protocol

**Date frozen:** `2026-11-28` (before any outdoor field logging data exist)  
**Branch / commit freezing the labelling and analysis scripts:** `neon-audit`, commit `14c36ad2cc36b608465a1f047b0144ce13029388`  
**Status:** Draft frozen by external audit for supervisor and team sign-off. Every item marked `[TEAM DECIDES]` MUST be resolved, recorded in git, and tagged before Day 1 of outdoor logging. No parameter, metric, or hypothesis below may be changed after inspecting field data; any post-hoc change must be explicitly labelled *exploratory*.

**Scope boundary (decided 2026-11-22):** Daily load mode only (100 W module → PWM charge controller → 12 V 9 Ah AGM battery + 12 V lamp). Power and energy gains are **computed** from temperature drop via $\Delta P = |\gamma| \cdot \Delta T \cdot P_{\text{ref}}$ with central $\gamma = -0.40\ \%/^\circ\text{C}$ and sensitivity bounds $[-0.30, -0.50]\ \%/^\circ\text{C}$, never claimed as directly measured electrical gain.

---

## 1. Reference Spike Definition, Labelling Script, and Cause Rule (C3)

- **Label script (frozen path + commit):** `analysis/events.py` at commit `14c36ad2cc36b608465a1f047b0144ce13029388` (non-causal, offline, run once on full daily traces after data collection; never executed on the ESP32).
- **Input trace:** Mean of the five back-sheet DS18B20 sensors (`T1..T5`), smoothed offline by a centred 3-sample median followed by a centred 7-sample (1 min at 10 s period) moving mean (`events.smooth`).
- **Spike definition:** Any monotonic climb in the smoothed back-sheet trace with rise $\ge \theta = 3.0\ ^\circ\text{C}$ within $W = 10\text{ min}$ (60 samples), where onset $t_{\text{on}}$ is the latest minimum in $[t_\theta - W, t_\theta]$ and peak $t_{\text{pk}}$ is the last sample not exceeded within `SPIKE_PEAK_HOLD_MIN = 5 min` (`events.find_rises`). Rises of $2.0$–$3.0\ ^\circ\text{C}$ within 10 min are labelled `minor` and treated as neutral in detector scoring.
- **Solar validity filter:** Spikes with onset solar zenith $\cos\theta_z < 0.20$ (`config.SPIKE_MIN_COS_ZENITH`) are flagged `valid = False` (`sun too low`).
- **No-spray censoring rule (C3):** Reference spike labelling and detector evaluation are **strictly restricted to uncensored no-spray periods**:
  1. Initial no-spray characterization weeks (`CTRL OFF`, pump disabled), AND
  2. During active control-loop operation (`CTRL AUTO`), **only** periods outside `ingest.spray_windows(df)` (i.e., the randomized `0 %` no-spray arm and periods prior to any active spray burst + washout). Any trace following an active spray (`arm > 0` or `CTRL MANUAL`) is excluded from detection validation because spraying alters the post-alarm temperature trajectory.
- **Cause classification rule (`events._describe` + `events.cause_from_fraction`):**
  - Irradiance step $\Delta G = \bar{G}_{\text{event}} - \min(G_{\text{1-min}}[t_{\text{on}}-10\text{ min},\, t_{\text{on}}+1\text{ min}])$.
  - Expected irradiance-driven temperature rise under first-order thermal lag:
    $$\Delta T_G = \frac{\Delta G}{U_{\text{eff}}} \left(1 - e^{-\Delta t / \tau}\right), \quad U_{\text{eff}} = 35.26\ \text{W m}^{-2}\text{K}^{-1},\ \tau = 6.3\ \text{min}\ \text{[ASSUMPTION / literature]}$$
  - Explained fraction $f_G = \Delta T_G / \Delta T_{\text{spike}}$:
    - `irradiance`: $f_G \ge 0.60$
    - `non_irradiance`: $f_G \le 0.40$
    - `mixed`: $0.40 < f_G < 0.60$
  - Sensitivity check (`events.cause_sensitivity`) reported over `[(0.35, 0.65), (0.40, 0.60), (0.25, 0.75), (0.50, 0.50)]`.
- **Controlled spikes:** `ctl_mesh` (shade mesh removed), `ctl_windbreak` (windbreak installed), and `negative_control` are tagged via hardware marker presses + daily log sheets (`ingest.controlled_tests`) and **reported separately** from natural spikes.
  - `[TEAM DECIDES]` Whether controlled spikes may be pooled into training/test counts for the detector precondition or kept strictly in a separate controlled-spike validation table (recommended: keep natural and controlled spikes strictly separate in primary tables; report controlled-spike detection separately).

---

## 2. Detection Study — Detectors, Metrics, and Matched-FAR Procedure (C1, C2)

- **Train / validation / test split:** Strictly chronological by whole local days (Makkah time, UTC+3, DST-free), ratio `60 % / 20 % / 20 %` (`config.PAPER_SPLIT`). Features and detector state reset at every day boundary and after `DET_RESET_AFTER_FAILS = 5` consecutive missing/invalid rows; zero cross-day window leakage.
- **Detectors compared (all causal, same 10-min warm-up and 10-min post-alarm silence):**
  1. `Threshold (fixed 3.0)` — 10-min rise $\ge 3.0\ ^\circ\text{C}$ (no irradiance gate).
  2. `Threshold (tuned)` — 10-min rise $\ge \theta_a$, tuned over `1.0..4.0 °C` step `0.1 °C`.
  3. `CUSUM` — increment CUSUM (`detect/cusum_inc.py`), tuned over $\kappa \in \{0.005, 0.01, 0.02, 0.03, 0.05, 0.08\}\ ^\circ\text{C/sample}$ and $h \in \{0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0\}\ ^\circ\text{C}$.
  4. `Irradiance step` — relative 2-min irradiance jump `g_change_2m >= x`, tuned over `config.G_STEP_GRID`.
  5. `Irradiance step (dG/dt)` — absolute 2-min irradiance jump (`detect/baselines.py:IrradianceStepDetector`), tuned over $\{30, 50, 75, 100, 150, 200, 250, 300, 400, 500\}\ \text{W/m}^2$ per 2 min.
  6. `Short-window slope` — 2-min temperature rise (`detect/baselines.py:ShortSlopeDetector`, e.g., $0.5\ ^\circ\text{C}$ in 2 min), tuned over `0.25..2.00 °C` step `0.05 °C`.
  7. `NASIM-GBT` — LightGBM (50 trees, max depth 4, $\le 15$ leaves, hybrid features without wind, `persist = 2`), probability threshold tuned over `P_GRID` (`0.05..0.995`).
  - `[TEAM DECIDES]` Whether `NASIM-GBT` is evaluated as (a) **pre-trained on synthetic data only** (testing zero-shot transfer) or (b) **re-trained on the field training split** once $\ge 50$ field training spikes exist (recommended: report both if $\ge 50$ field spikes occur; if $< 50$, evaluate pre-trained synthetic model + zero-training baselines only and shrink paper claim).
- **Primary detection metric (frozen before data):** **Median lead time before the $3.0\ ^\circ\text{C}$ threshold crossing (`lead_median_min`, equivalent to minimizing `delay_median_min`) at matched false-alarm rate budgets**, evaluated **both overall and split by cause** (`irradiance`, `non_irradiance`, `mixed`) via `analysis/detection.py:matched_by_cause` and `lead_vs_fa_curves_by_cause`.
- **Secondary detection metrics:** Event-level recall, precision, F1, false alarms per 12 valid daytime hours (`FA_per_day`) and per 100 valid hours (`FA_per_100h`), fraction of temperature rise remaining at alarm (`remaining_median`), and chance recall.
- **Matched false-alarm procedure (`analysis/detection.py`):**
  1. Budgets: `MATCH_FA_PER_DAY = [0.05, 0.1, 0.2, 0.5, 1.0]` false alarms per 12 valid daytime hours. Primary decision budget: `PREREG_BUDGET_FA_PER_DAY = 0.2` (`[TEAM DECIDES]` confirm `0.2` or tighten to `0.1`).
  2. For each detector and budget, select on the **validation split only** the setting with shortest median delay (longest median lead time) among settings satisfying `val FA_per_day <= budget` and `val recall >= 0.90` (for per-cause curves: `val recall_{cause} >= 0.90`).
  3. Evaluate that single frozen setting **once** on the held-out **test split**.
  4. Compute 95 % confidence intervals and paired differences (`NASIM minus baseline`) by **day-level bootstrap** (`n = 2000` whole-day resamples, `analysis/metrics.py`).
- **Precondition to test the learned detector claim (`analysis/verdict.py`):**
  - Training split: $\ge 50$ valid natural spikes; Test split: $\ge 20$ valid natural spikes including $\ge 8$ non-irradiance/mixed spikes.
  - If the precondition is **not met**, the learned detector claim is reported strictly as `"The number of spikes was too small to test the claim"` and the paper scope narrows to instrument validation + site spike characterization + controlled-spike evaluation.
- **Event matching window note:** Current `analysis/metrics.py:55` matches alarms inside `[onset, peak + 2 min]`. `[TEAM DECIDES]` Whether to retain `0 s` pre-onset tolerance or allow a fixed pre-onset tolerance (e.g., `[-60 s, peak + 2 min]`) so irradiance-step alarms occurring 10–30 s before the smoothed back-sheet minimum are not misclassified as false alarms (recommended: freeze `[-60 s, peak + 2 min]` or report both as sensitivity before any field data are scored).

---

## 3. Control-Loop Cooling Experiment — Outcomes, Model, Arms, and Power (C4, C5, C6)

### 3.1 Outcomes
- **Primary outcome:** Post-spray temperature drop per randomized event, $\Delta T_{\text{drop}} = \bar{T}_{\text{pre}} - \bar{T}_{\text{post}}$ (`drop_C`, positive = cooler), where $\bar{T}_{\text{pre}}$ is the mean of `T1..T5` over `[-180 s, 0 s)` before alarm $t_0$ and $\bar{T}_{\text{post}}$ is the mean over `[+60 s, +180 s]` after $t_0$ (`control/analyze.py`).
- **Secondary outcomes:**
  1. Computed electrical energy recovered over 15 min vs arm 0 (`gain_J`, **computed** via $\gamma = -0.40\ \%/^\circ\text{C}$ with sensitivity bounds $[-0.30, -0.50]\ \%/^\circ\text{C}$, `gain_lo_J..gain_hi_J`).
  2. Measured pump electrical energy (`pump_J` from pump INA226) and computed net energy (`net_J = gain_J - pump_J`, with sensitivity range).
  3. Measured water consumed (`litres`, once `FLOW_PULSES_PER_L` is calibrated in the bucket test).
  4. Event completion / fault rate (`end` code: `done`, `pump_fault`, `no_flow`, `reboot`), analysed strictly by **intention to treat** (every randomized event stays in its assigned arm).

### 3.2 Statistical Analysis Model and Covariates (`control/analyze.py:ancova`)
- **Primary model:** Ordinary least-squares **ANCOVA** comparing each spray arm against the `0 %` (no-spray) reference arm:
  $$\Delta T_{\text{drop}, i} = \beta_0 + \sum_{a \neq 0} \beta_a \,\mathbf{1}(\text{arm}_i = a) + \beta_1 T_{\text{pre}, i} + \beta_2 G_{\text{pre}, i} + \beta_3 \text{ToD}_i + \beta_4 \text{prev\_arm}_i + \varepsilon_i$$
  - Covariates (all measured strictly at or before $t_0$):
    - $T_{\text{pre}, i}$: pre-alarm mean module temperature (`[-180 s, 0 s)`), °C.
    - $G_{\text{pre}, i}$: pre-alarm in-plane irradiance at $t_0$, W/m².
    - $\text{ToD}_i$: local Makkah time of day at $t_0$, hours.
    - $\text{prev\_arm}_i$: duty (%) of the immediately preceding event on the same local day (`0` for first event of day) to adjust for residual carry-over.
- **Inference:** Two-sided 95 % confidence intervals and $t$-distribution $p$-values for each $\beta_a$ vs arm `0 %`, with Holm–Bonferroni adjustment across active spray arms (`m = K - 1` comparisons against `0 %`).
- **Explicitly prohibited design (C4):** Alternating-days assignment (spray days vs no-spray days) is **banned** and will not be used in any field phase.

### 3.3 Experimental Arms, Block Size, Washout, and Sample Size ($N$)
- **Recommended arm reduction (C4):** The current firmware default `{0, 30, 50, 70, 100}` % (5 arms) is underpowered for adjacent-arm differences (see power table below) and `30 %` is currently blocked by assumed `PUMP_D_MIN = 0.50`.
  - `[TEAM DECIDES]` Choose the final arm set **after** the R385 bucket test measures `PUMP_D_MIN`, and **before** enabling `CTRL AUTO`:
    - **Option A (recommended, 3 arms):** `{0, 50, 100}` % (or `{0, d_mid, 100}` % where `d_mid >= PUMP_D_MIN`), block size `6` (each arm appears twice per permuted block — note current `pv_ctrl_logic.c` uses `block_size = n_arms`, so block size 6 with 3 arms requires either a 2-line firmware update to repeat arms twice per block or choosing 2×3 balanced pairs).
    - **Option B (conservative, 2 arms):** `{0, 100}` % (or `{0, d_opt}` %), block size `6` (3 replicates per arm per block).
    - **Option C (only if multi-month $N > 150$ is guaranteed):** 5 arms `{0, 30, 50, 70, 100}` %.
  - `[TEAM DECIDES]` Final block size ($\ge 6$ recommended to prevent end-of-block predictability).
- **Washout / carry-over rule (C5):**
  - Fixed 15-min lockout (`CTRL_LOCKOUT_MIN = 15`, ≈ 2.4 thermal time constants) is a minimum floor, NOT a complete washout (`exp(-15/6.3) = 9.2 %` residual cooling; plus re-heating transient).
  - `[TEAM DECIDES]` Choose between: (a) extending lockout to $\ge 25\text{ min}$ ($\approx 4\tau$, $< 2\ \%$ residual) in `pv_config.h`, or (b) firmware return-to-baseline gate (next event eligible only once $T_{\text{mod}}$ returns within $0.5\ ^\circ\text{C}$ of its pre-spray Faiman/baseline trend) plus primary-analysis sensitivity check excluding `carryover_flagged` events (`control/analyze.py`).
- **Power calculation and how $N$ is fixed:**
  - From the control-loop simulator (`[COMPUTED: control/sim.py 20-day seed=5, n=73 usable events]`): pooled within-arm SD $= 0.97\ ^\circ\text{C}$; ANCOVA residual SD $= 0.84\ ^\circ\text{C}$ ($R^2 = 0.896$); simulated effects vs `0 %`: `30 %` $+3.19\ ^\circ\text{C}$, `50 %` $+5.00\ ^\circ\text{C}$, `70 %` $+6.13\ ^\circ\text{C}$, `100 %` $+6.05\ ^\circ\text{C}$ (`70 %` vs `100 %` $\approx 0.0\text{–}0.12\ ^\circ\text{C}$).
  - Two-sided 80 % power formula per arm: $n_{\text{arm}} = \lceil 2 [(z_{1-\alpha/2} + z_{0.80}) \cdot \sigma / \Delta]^2 \rceil$.
  - Under a conservative field-inflated residual SD $\sigma_{\text{field}} = 2.0\ ^\circ\text{C}$ `[ASSUMPTION]`:
    - Detecting spray vs `0 %` ($\Delta = 3.0\ ^\circ\text{C}$, $\alpha = 0.025$ for 2 comparisons in 3-arm design): $n_{\text{arm}} = 9$ (**27 total events** across 3 arms; 18 across 2 arms).
    - Detecting `50 %` vs `100 %` ($\Delta = 1.5\ ^\circ\text{C}$, $\alpha = 0.05$): $n_{\text{arm}} = 28$ (**84 total events** across 3 arms).
    - Detecting adjacent `50 %` vs `70 %` ($\Delta = 0.75\ ^\circ\text{C}$, $\alpha = 0.0125$ Bonf-4 in 5-arm design): $n_{\text{arm}} = 159$ (**795 total events** — infeasible in one semester).
  - **Procedure to freeze final $N$ from pilot data:** After the initial **2–3 weeks of no-spray logging** (before enabling `CTRL AUTO`), compute the empirical within-day residual SD $\hat{\sigma}_{\text{pilot}}$ of 3-min-to-POST temperature changes across natural/controlled no-spray events (and observed event rate $\hat{\lambda}$ events/day). Plug $\hat{\sigma}_{\text{pilot}}$ into the formula above for the minimum clinically relevant difference $\Delta_{\text{min}}$ `[TEAM DECIDES: e.g. 2.0 °C or 3.0 °C]` at 80 % power and family-wise $\alpha = 0.05$, rounded up to the next full randomization block, and record the resulting fixed $N_{\text{target}}$ in an addendum commit before turning on `CTRL AUTO`.
- **Stopping rule:**
  - Stop data collection when EITHER (a) $N_{\text{target}}$ completed randomized blocks are reached, OR (b) the hard project calendar cutoff date `[TEAM DECIDES: e.g. 2027-04-15]` is reached — **never** based on interim $p$-values or peeking at arm means.
  - Safety stop (non-statistical): immediately switch to `CTRL OFF` upon any unrecovered pump fault, enclosure overheating, water exhaustion, or electrical hazard; log the stop event and resume only after hardware inspection.

---

## 4. Exclusion Rules — Strictly Pre-Alarm Values Only (C6)

No event or observation may be excluded using any variable measured at or after alarm timestamp $t_0$ (including post-alarm `bat_V`, `power`, `T1..T5`, or spray failure — pump draw lowers `bat_V` and would create differential exclusion between sprayed and `0 %` arms).

Permitted **pre-alarm-only** exclusion rules:
1. **Pre-alarm charge-limited battery (`pre_charge_limited`, C6):** Excluded from electrical/energy analyses (and flagged in sensitivity for $\Delta T_{\text{drop}}$) **only if** `bat_V >= CHARGE_LIMIT_V` (`13.7 V`, `[TEAM DECIDES]` after measuring actual PWM controller float/absorption voltage on bench) for $> 2$ consecutive rows strictly within `[t_0 - 180 s, t_0)`. Post-alarm `bat_V` is NEVER checked.
2. **Pre-alarm sensor/data missingness:** Event excluded as `usable = False` only if pre-alarm `T1..T5` mean is missing, or if a hardware outage causes post-window telemetry loss (`post.empty` — missingness mechanism logged and reported per arm to check differential missingness).
3. **Scheduled maintenance / cleaning / gamma windows:** Periods marked in `logsheets/` before analysis (`cleaning`, `maintenance`, `gamma run`), plus a 10-min settling buffer.
4. **Hardware fault sentinels:** Any row containing unmasked DS18B20 power-on/fault sentinels (`85.0 °C` or `-127.0 °C`), out-of-range irradiance (`< 0` or `> 2000 W/m²`), or missing RTC timestamp (`RTC_INVALID`) not reconstructible from monotonic `uptime_ms`.
5. **Carry-over sensitivity (C5):** Primary analysis is intention-to-treat on all usable, pre-alarm-eligible events adjusting for `prev_duty_pct`; a pre-specified sensitivity analysis repeats ANCOVA excluding events with `carryover_flagged = True` (prior arm $> 0$ AND gap $< 25\text{ min}$ or $T_{\text{pre}}$ depressed $> 1.0\ ^\circ\text{C}$ below prior pre-spray baseline).

---

## 5. Negative-Result and Null-Result Reporting Commitment

Regardless of direction or statistical significance, the thesis and paper will report:
1. **If natural spikes are too rare** ($< 50$ train or $< 20$ test or $< 8$ non-irradiance test spikes): report the exact observed spike rate with 95 % Poisson CI, state explicitly *"The number of spikes was too small to test the learned detector claim"*, evaluate zero-training baselines (`Threshold`, `CUSUM`, `dG/dt`, `Short-window slope`) and pre-trained synthetic NASIM-GBT on the observed natural + controlled events separately, and frame the paper as an instrument, method, and Makkah characterization study.
2. **If a simple baseline matches or beats NASIM-GBT** at the matched false-alarm budget (e.g., `dG/dt` wins on irradiance/shade-cloth spikes, or `Short-window slope` / `CUSUM` matches NASIM-GBT overall): report the full per-cause matched-FAR curves and paired CIs verbatim, and state explicitly that the simpler zero-training rule is sufficient for this module.
3. **If spraying cools less than expected or computed net energy is negative** (`net_J <= 0` at central $\gamma = -0.40\ \%/^\circ\text{C}$ or at either bound `[-0.30, -0.50] %/°C`): report the exact ANCOVA temperature-drop estimate with 95 % CI, measured pump energy, measured litres, and full computed net-energy interval without hiding negative numbers or post-hoc changing the window (`POST_S`, `GAIN_S`) or exclusion rules.
4. **All randomized events (including `pump_fault`, `no_flow`, and `reboot`)** stay in the primary intention-to-treat analysis and are tabulated in `/ctrl_events.csv` and the final appendix.

---

## 6. Sign-Off Checklist (Complete Before Outdoor Day 1)

| Item | Current / Proposed Value | Decision |
|---|---|---|
| Controlled spikes in detector precondition? | Separate tables only (proposed) | `[TEAM DECIDES]` |
| NASIM-GBT mode if $< 50$ field spikes | Zero-shot synthetic eval + baselines | `[TEAM DECIDES]` |
| Primary FA budget (`PREREG_BUDGET_FA_PER_DAY`) | `0.2 / day` | `[TEAM DECIDES]` |
| Pre-onset alarm matching tolerance | `0 s` (code) vs `-60 s` (for `dG/dt`) | `[TEAM DECIDES]` |
| Control-loop arms (after bucket test `PUMP_D_MIN`) | `{0, 50, 100}` % or `{0, 100}` % | `[TEAM DECIDES]` |
| Randomization block size | $\ge 6$ | `[TEAM DECIDES]` |
| Washout policy (C5) | $\ge 25\text{ min}$ lockout or trend-return | `[TEAM DECIDES]` |
| Minimum relevant drop $\Delta_{\text{min}}$ & calendar cutoff | e.g. $2.0\text{–}3.0\ ^\circ\text{C}$; cutoff date | `[TEAM DECIDES]` |
| Measured `CHARGE_LIMIT_V` from PWM controller bench check | `13.7 V` `[ASSUMPTION]` | `[TEAM DECIDES]` |
| Final paper / thesis title (drop "Sudden Degradation" per C7) | Thermal-transient / spike scope | `[TEAM DECIDES]` |
