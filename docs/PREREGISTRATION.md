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

---

## 7. Exploratory Transfer Analysis — Sandia PSEL 2020 (Added 2026-12-01)

**Date frozen:** `2026-12-01` (added on branch `transfer-sandia` from `neon-audit` commit `9b71d5b`, **before downloading, opening, or inspecting any row of the Sandia dataset**)  
**Status:** Pre-registered *exploratory external transfer test*. Tests whether the frozen synthetic-trained `NASIM-GBT` detector and zero-training physics baselines transfer to real outdoor PV measurements from a different site, module technology, tilt, climate, and sampling period — **without retraining `NASIM-GBT`**.

### 7.1 External Dataset
- **Source:** Sandia National Laboratories, *"PV Module Operating Temperature Data"* (Driesse, Theristis, & Stein), Photovoltaic Systems Evaluation Laboratory (PSEL), Albuquerque, New Mexico, calendar year 2020.
- **Repository / DOI:** DuraMAT DataHub (`datahub.duramat.org/dataset/module-temperature`), DOI `10.21948/2204673`.
- **Channels & resolution:** 1-minute averages of plane-of-array (POA) irradiance, back-of-module temperature from 4 RTDs, ambient air temperature, and wind speed (10 m).
- **Storage & licensing:** Raw external data files are stored locally under `data/external/sandia/` and are **never committed to git** (ignored via `.gitignore`). Exact dataset license, file checksums/names, site coordinates, module technology, and rack tilt/azimuth will be verified from the dataset metadata upon download and reported verbatim in `docs/TRANSFER_SANDIA.md`.

### 7.2 Pre-Specified Exclusions
1. **January 2020 excluded in full (`2020-01-01` through `2020-01-31`):** Excluded from all primary spike-rate and detection metrics because the inverter was turned off from 15 Jan 2020 (open-circuit heating alters thermal dynamics independent of weather) and a logging gap spans 20–30 Jan 2020. Primary analysis covers February–December 2020 (11 calendar months); January row counts and anomalies are documented separately in the data-quality summary only.
2. **Daytime window and solar-elevation validity:** Timestamps are converted to Albuquerque local standard time (`MST`, UTC−7, DST-free) and restricted to the same 12-hour daytime window `06:00:00`–`18:00:00` (`DAY_H = 12.0 h`, preserving the `FA_per_day` denominator of 12 valid daytime hours). Spikes whose onset solar zenith has $\cos\theta_z < 0.20$ (`config.SPIKE_MIN_COS_ZENITH`), computed with PSEL Albuquerque site geometry, are flagged `valid = False` (`sun too low`).
3. **Missing / out-of-range rows and segment resets:** Any 1-minute row with missing/NaN POA irradiance, ambient temperature, or active back-of-module RTD, or out-of-range values ($G < 0$ or $G > 2000\ \text{W/m}^2$, $T < -40$ or $T > 120\ ^\circ\text{C}$), is excluded as unusable (`segment = -1`). Because a single missing 1-minute row already leaves a 120 s gap exceeding the 10-s protocol's `DET_RESET_AFTER_FAILS = 5` (50 s) bridging ceiling, every gap $> 90\ \text{s}$ and every local day boundary starts a new detector segment with full state reset. Any additional documented site outage or inverter-off window found in dataset metadata will be recorded transparently as an explicit deviation if excluded.

### 7.3 Reference Spike Definition and Cause Labelling at 1-Minute Resolution
- **Back-of-module temperature signal:** Arithmetic mean of the 4 back-of-module RTDs (mapped to `T1..T4`, with `T5` set to their row-wise mean so `mean(T1..T5)` equals the 4-RTD mean in the existing pipeline schema).
- **Smoothing:** Because each Sandia sample is already a 1-minute average (matching the 1-minute centred moving-mean bandwidth of `events.smooth` on 10-s data), primary labelling uses the 1-minute RTD mean directly (`median = 1, mean = 1`) without additional multi-minute smoothing that would clip short peaks.
- **Spike definition (identical physical criteria):** Any rise $\ge \theta = 3.0\ ^\circ\text{C}$ within $W = 10\ \text{min}$ (`10` samples at 1 min), onset $t_{\text{on}}$ = latest minimum in $[t_\theta - 10\ \text{min}, t_\theta]$, peak $t_{\text{pk}}$ = last sample not exceeded within `SPIKE_PEAK_HOLD_MIN = 5 min` (`5` samples). Rises of $2.0$–$3.0\ ^\circ\text{C}$ in 10 min are labelled `minor` and treated as neutral in detector scoring.
- **Cause classification:** Exact frozen `analysis/events.py` / `config.py` physical lag rule (`CAUSE_U_EFF = 35.0 W m⁻² K⁻¹`, `CAUSE_TAU_MIN = 6.3 min`; $f_G \ge 2/3 \rightarrow$ `irradiance`, $f_G \le 1/3 \rightarrow$ `non_irradiance`, else `mixed`), accompanied by (a) the full `CAUSE_SENSITIVITY` table over `[(0.25, 0.75), (1/3, 2/3), (0.40, 0.60), (0.50, 0.50)]`, (b) a sensitivity check using $U_{\text{eff}}$ fitted to Sandia steady-state data, and (c) wind-speed characterization (pre-onset wind, during-spike wind, wind change $\Delta v$, and $\Delta T_{\text{air}}$) to describe the non-irradiance spikes.

### 7.4 Handling 1-Minute Data in Baselines and Frozen `NASIM-GBT` (No Retraining)
All detectors preserve identical physical durations (`N2 = 2`, `N5 = 5`, `N10 = 10`, 10-min warm-up = 10 samples, `SILENCE_N = 10` = 10 min) and use the 1-minute averaged back-of-module temperature directly (`MEDIAN_N = 1`, avoiding a 3-minute causal median lag):
1. **`Threshold` (fixed `3.0 °C` and tuned `1.0..4.0 °C` step `0.1 °C`):** 10-min rise `T[k] - T[k - 10]`.
2. **`CUSUM` (increment CUSUM):** Drift allowance scaled by $6\times$ to preserve identical physical units in °C/min (`kappa_1m = 6 * kappa_10s` $\in \{0.03, 0.06, 0.12, 0.18, 0.30, 0.48\}\ ^\circ\text{C/min}$); accumulated threshold `h` unchanged in °C ($\{0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0\}\ ^\circ\text{C}$).
3. **`Short-window slope`:** 2-min temperature rise `T[k] - T[k - 2]`, swept over `0.25..2.00 °C` step `0.05 °C`.
4. **`Irradiance step (dG/dt)`:** Absolute 2-min POA rise `G[k] - G[k - 2]`, swept over `{30, 50, 75, 100, 150, 200, 250, 300, 400, 500} W/m²` per 2 min.
5. **`NASIM-GBT` (frozen synthetic model, zero retraining):** Uses the exact frozen 50-tree hybrid no-wind tree ensemble exported in `export/c/generated/nasim_model_nowind.c` (trained on synthetic 10-s Makkah hard-variant seed 5). Features are recomputed at 1-min resolution with every change explicitly logged:
   - `rise_2m`, `rise_5m`, `rise_10m`, `g_change_2m`, `g_range_10m`, `excess_per_g`: evaluated over `N2 = 2`, `N5 = 5`, `N10 = 10` samples (same physical windows and units; `g_range_10m` reflects min/max of 11 one-minute averages rather than 61 ten-second samples).
   - `cos_zenith`, `kc`: computed using PSEL Albuquerque latitude, longitude, `MST` (UTC−7), and rack tilt/azimuth rather than Makkah coordinates.
   - `cusum_d`, `cusum_S`: `sim.thermal.step(..., dt=60.0)` and `a_res = 1 - exp(-60 / 1800)` with the **frozen** Makkah thermal parameters (`C = 8700 J/K`, `A = 0.648 m²`, `u0 = 25.0`, `u1 = 6.84`, `v_const = 1.5 m/s` — not refitted to Sandia); `cusum_S` integrates `(d - 0.2)` scaled by `60 / 10 = 6.0` (`S = max(0, S + 6*(d - 0.2))`, exact piecewise-constant equivalent of six 10-s steps) to preserve the `°C · (10-s sample)` units baked into the frozen tree splits.
   - Alarm persistence: `persist = 1` sample at 1-min resolution (one 1-min average already spans $3\times$ the 20-s `persist = 2` window at 10 s); `persist = 2` (2 min) is additionally reported as a sensitivity check.
   - Operating threshold: evaluated both (a) **completely frozen** at the synthetic operating points (`p >= 0.98`, alongside synthetic Threshold `2.7 °C` and CUSUM `kappa = 0.12 °C/min, h = 2.0 °C`), and (b) in the **matched-FAR comparison** by sweeping only the scalar probability threshold `p` over an extended grid (`0.005..0.999`) with zero tree retraining.

### 7.5 Evaluation Split and Metrics
- **Split:** Strictly chronological 50 % / 50 % split by whole valid local days (Feb–Dec 2020): the first half (`cal/val`) selects each detector's scalar operating threshold at each FA budget; the second half (`test`) is held out for primary matched-FAR scoring. Full 11-month Pareto curves (recall and lead time vs `FA_per_day`) are also reported to verify conclusions across all seasons (including spring wind events and summer monsoon clouds).
- **Primary metrics:** Median lead time before the $3.0\ ^\circ\text{C}$ crossing (`lead_median_min`) and false alarms per 12 valid daytime hours (`FA_per_day`) at matched validation false-alarm budgets `{0.05, 0.1, 0.2, 0.5, 1.0}` / day (primary budget `0.2 / day`, minimum validation recall $\ge 0.90$), reported **overall and split by cause** (`irradiance`, `non_irradiance`, `mixed`), with 95 % whole-day bootstrap confidence intervals (`n = 2000`) and paired `NASIM minus baseline` differences.
- **Secondary metrics & sensitivity:** Recall, precision, F1, median delay from onset, share of rise remaining, full Pareto lead-vs-FA frontiers per cause, and a `-1 min` pre-onset matching-window sensitivity (`[-60 s, peak + 2 min]` vs primary `[0, peak + 2 min]`, relevant for `dG/dt` triggering 1 minute before smoothed temperature onset).

### 7.6 Pre-Specified Reporting Commitment If `NASIM-GBT` Does Not Transfer
If frozen `NASIM-GBT` fails to transfer to Sandia PSEL 2020 — defined as (i) failing to qualify (`recall < 0.90`) at the primary `0.2 FA/day` budget (or other budgets), (ii) achieving equal or shorter median lead time than a zero-training baseline (`Threshold`, `CUSUM`, `Short-window slope`, or `dG/dt`) at matched false-alarm rate overall or on either cause, or (iii) suffering severe false-alarm inflation or missed spikes at its frozen synthetic threshold (`p >= 0.98`) — we will:
1. Report all failure metrics verbatim (exact recall, precision, `FA_per_day`, median lead/delay, 95 % day-bootstrap CIs, paired differences, and `"none qualifies"` entries) without retraining `NASIM-GBT` on Sandia, altering the spike definition, or dropping inconvenient months.
2. Quantify the domain shift feature by feature (comparing feature distributions between the synthetic 10-s Makkah training set and real 1-min Sandia data, plus the frozen vs actual thermal response) to explain *why* transfer succeeded or failed.
3. State explicitly in `docs/TRANSFER_SANDIA.md` and downstream thesis/paper text that synthetic-trained `NASIM-GBT` does not transfer zero-shot across site/module/sampling-rate domains, and that zero-training baselines (`Short-window slope`, `CUSUM`, `dG/dt`) or site-specific retraining are required.

---

## 8. Real-Data Training (Sandia) — Added 2026-12-01

**Date frozen:** `2026-12-01` (added on branch `nasim-real-train` from `transfer-sandia` commit `0cbd541`, **before training any model on Sandia data**)  
**Status:** Pre-registered *fair real-data training comparison*. Following the negative zero-shot transfer result in `docs/TRANSFER_SANDIA.md`, this study tests whether a learned ESP32-sized `NASIM-GBT` trained directly on real outdoor Sandia 2020 data beats a fairly tuned zero-training `CUSUM` baseline on unseen months from the same site.

### 8.1 Frozen Chronological Split and Exclusions
- **Exact same dataset, exclusions, and spike labels** as Section 7 (`analysis/sandia_ingest.py`, `analysis/sandia_spikes.py`): January 2020 excluded in full (`2020-01-01`–`2020-01-31`); daytime window `06:00:00`–`18:00:00` MST (`DAY_H = 12.0 h`); valid spikes $\ge 3.0\ ^\circ\text{C}$ within 10 min with onset $\cos\theta_z \ge 0.20$.
- **Same chronological 50 % / 50 % whole-day split already used in Section 7:**
  - **Training and tuning split (`val`):** `2020-02-01` through `2020-07-16` (`167` valid local days, `1,114` valid natural spikes: `294` `non_irradiance`, `677` `irradiance`, `143` `mixed`). All model fitting, internal cross-validation, and threshold/parameter tuning for **every** detector are restricted strictly to `val`.
  - **Held-out test split (`test`):** `2020-07-17` through `2020-12-31` (`168` valid local days, `591` valid natural spikes: `103` `non_irradiance`, `395` `irradiance`, `93` `mixed`). **`test` remains strictly untouched during Step 2 (training and tuning) and is evaluated ONCE in Step 3 using frozen Step 2 artifacts.**

### 8.2 Frozen Features and ESP32 Model Limits
- **Features (no new features):** The exact 10 causal 1-minute hybrid no-wind features defined in Section 7.4 and implemented in `analysis/sandia_transfer.py:build_features_1min`:
  `rise_2m`, `rise_5m`, `rise_10m`, `g_change_2m`, `g_range_10m`, `kc`, `cos_zenith`, `excess_per_g`, `cusum_d`, `cusum_S`.
  No new features, no wind inputs, and no refitting of the internal Faiman/capacitance constants inside `cusum_d`/`cusum_S` are permitted.
- **Model family and ESP32 size limits:** LightGBM binary classifier (`detect/gbt.py`) constrained to the exact ESP32 deployment budget in `config.py`:
  - `n_estimators = 50` (at most 50 trees)
  - `max_depth = 4`
  - `num_leaves = 15`
  - `learning_rate = 0.1`
  - `min_child_samples = 50`
  - Deterministic single-thread training (`deterministic = True`, `force_row_wise = True`, `n_jobs = 1`, `random_state = 0`).
- **Training sample targets (`val` only):** Exact `detect/gbt.py:sample_targets` convention at 1-min resolution: `y = 1` for the first `GBT_POS_WINDOW_MIN = 10` minutes of each valid spike on `val`; the remainder of each spike, invalid low-sun spikes, and minor rises (`2.0–3.0 °C`) are masked neutral (`use = False`); all other usable daytime samples are `y = 0`.
- **ESP32 export & parity check:** The trained model must export to C via `m2cgen` (`nasim_score_nowind` signature), fit within the ESP32 flash/RAM budget (measured via compiled object size and compile-only `arduino-cli` check without flashing), and achieve exact double-precision PC-vs-C parity (`0` alarm mismatches, `max |dp| < 1e-12`) on `test`.

### 8.3 Equal Tuning Budget on `val` Only
Every detector receives an equal, dense tuning effort strictly on `val` (`2020-02-01`–`2020-07-16`), with zero access to `test`:
1. **`NASIM-GBT` (leak-free 5-fold blocked chronological OOF CV inside `val`):**
   - Split the `167` days of `val` into 5 contiguous whole-day blocks (`33–34` days each; zero cross-day leakage). Each block's out-of-fold probabilities `p_oof` are predicted strictly by a 50-tree LightGBM trained on the other 4 blocks of `val`.
   - Sweep 4 bounded variants within the frozen ESP32 architecture: `weighting ∈ {"sqrt", "none"}` $\times$ `persist ∈ {1, 2}` (each evaluated across `106` scalar probability thresholds `0.01..0.99` step `0.01` plus `{0.992, 0.994, 0.995, 0.996, 0.997, 0.998, 0.999}` → `424` OOF operating points).
   - Select **one** `(weighting, persist)` configuration on `val` OOF by highest overall recall at the primary `0.2 FA/day` budget (ties → highest `non_irradiance` recall at `0.2 FA/day`, then longest median lead, then fewest `FA/day`).
   - Refit the single final 50-tree `NASIM-GBT` on all `167` `val` days with that frozen `(weighting, persist)` configuration; freeze its operating thresholds `p_thr(budget)` from the leak-free `val` OOF predictions (preventing in-sample threshold optimism).
2. **`CUSUM` (increment CUSUM, equal dense 2D grid on `val`):**
   - `20` drift rates `kappa_1m ∈ {0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18, 0.20, 0.22, 0.25, 0.28, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60} °C/min` $\times$ `23` thresholds `h ∈ {0.2, 0.3, 0.4, 0.5, 0.6, 0.75, 0.9, 1.0, 1.1, 1.25, 1.4, 1.5, 1.6, 1.75, 1.9, 2.0, 2.2, 2.4, 2.5, 2.75, 3.0, 3.25, 3.5} °C` = **`460` settings**.
3. **`Threshold` (`rise_10m`, dense 1D grid on `val`):** `1.00..4.50 °C` step `0.05 °C` (`71` settings) plus fixed `3.0 °C` reference.
4. **`Short-window slope` (`rise_2m`, dense 1D grid on `val`):** `0.20..2.50 °C` step `0.025 °C` (`93` settings).
5. **`Irradiance step (dG/dt)` (reference, dense 1D grid on `val`):** `25..600 W/m²` per 2 min step `25 W/m²` (`24` settings).

### 8.4 Primary Metric, Matched-FAR Selection, and Inference
- **Primary metric (frozen):** **Event-level recall at matched false alarms per 12 valid daytime hours (`FA_per_day`)**, reported **split by cause with `non_irradiance` (wind-lull) spikes FIRST**, followed by `irradiance`, `mixed`, and `all` spikes.
- **False-alarm budgets:** `{0.05, 0.1, 0.2, 0.5, 1.0}` FA/day on `val`, with **`0.2 FA/day`** as the primary decision budget and `0.5 FA/day` as the key high-recall operating budget.
- **Operating-point selection on `val`:**
  - *Primary (general-purpose operating point):* At each budget $b$, pick the setting with **highest overall `val` recall** among all settings satisfying `val FA_per_day <= b` (ties broken by highest `val non_irradiance` recall, then longest median lead time, then fewest `FA_per_day`). Score that single frozen setting **once** on `test` and report per-cause recall (`non_irradiance` first), `FA_per_day`, `F1`, and median lead time.
  - *Secondary (cause-targeted check):* Repeat budget selection maximizing `val recall_non_irradiance` (and separately `val recall_irradiance`) under `val FA_per_day <= b`, evaluated once on `test`.
  - *Accompanying curves:* Test-split Pareto frontiers (`recall` and `lead_median_min` vs `test FA_per_day`, split by cause with `non_irradiance` first) to verify whether any gap is driven by val-to-test FA-rate drift vs genuine ranking differences at identical test FA rates.
- **Uncertainty and paired comparison vs `CUSUM`:** 95 % whole-day percentile bootstrap confidence intervals (`n = 2000`, `seed = 0`) and **paired day-bootstrap differences `NASIM-GBT minus CUSUM`** on the exact same resampled `test` days for `recall_non_irradiance`, `recall_irradiance`, `recall_mixed`, `recall` (all), `FA_per_day`, `F1`, and `lead_median_min`.

### 8.5 Pre-Specified Reporting Commitment If Real-Trained `NASIM-GBT` Does Not Beat `CUSUM`
Real-trained `NASIM-GBT` is judged to **beat `CUSUM`** on the primary metric if and only if, on the held-out `test` split at the primary `0.2 FA/day` budget (and checked at `0.5 FA/day`), the paired 95 % day-bootstrap CI for `NASIM-GBT minus CUSUM` recall lies **strictly above 0** without materially inflating false alarms (paired $\Delta\text{FA/day}$ 95 % CI not strictly above 0), assessed **first on `non_irradiance` spikes** and secondarily on **all spikes**.

If real-trained `NASIM-GBT` **does not beat `CUSUM`** (loses, ties with 95 % CI crossing 0, gains recall only by exceeding `CUSUM`'s test false-alarm rate, or matches/loses on `non_irradiance` wind-lull spikes while only gaining on irradiance spikes or lead time):
1. Report every `test` metric, 95 % CI, paired `NASIM-GBT minus CUSUM` difference, and Pareto curve verbatim in `docs/REAL_TRAIN_SANDIA.md` without adding new features, relaxing ESP32 model-size limits, re-splitting dates, or retuning thresholds on `test`.
2. State explicitly whether real-data training closes the zero-shot gap relative to `docs/TRANSFER_SANDIA.md` while still failing to beat increment `CUSUM` — and if `CUSUM` matches or beats `NASIM-GBT` on `non_irradiance` or overall recall at matched FA/day, state clearly that the 2-parameter zero-training increment `CUSUM` is sufficient and preferable to a learned tree model on this dataset.

---

## 9. Alarm-Time Spike Cause Classification and Size/Duration Prediction (Sandia) — Added 2026-12-02

**Date frozen:** `2026-12-02` (added on branch `nasim-cause-size` from `nasim-real-train` commit `9a0ef17`, **before training any cause or size/duration model**)  
**Status:** Pre-registered downstream decision-support study on real Sandia PSEL 2020 data. Given that real-trained `NASIM-GBT` fires accurately at low false-alarm rates (`0.060 FA/day`, `91.7%` overall recall, `77.7%` wind-lull recall on `test`), this study tests whether tiny ESP32-compatible models evaluated **at alarm time** can tell a spray controller *(a) WHY* the spike is happening (irradiance vs wind-lull vs mixed) and *(b) HOW BIG* it will get (remaining °C to peak and minutes until peak).

### 9.1 Frozen Split, Alarm Stream, and Targets
- **Same dataset, exclusions, and chronological split** as Sections 7–8 (January 2020 excluded; daytime `06:00–18:00` MST; valid spikes $\ge 3.0\ ^\circ\text{C}$ within 10 min, $\cos\theta_z \ge 0.20$):
  - **Training and tuning split (`val`):** `2020-02-01` through `2020-07-16` (`167` valid local days, `1,114` valid spikes).
  - **Held-out test split (`test`):** `2020-07-17` through `2020-12-31` (`168` valid local days, `591` valid spikes). **Each frozen task (cause classifier in Step 2; size/duration regressors in Step 3) evaluates `test` ONCE using strictly `val`-frozen models, thresholds, and conformal intervals — zero feedback from `test` into training or tuning.**
- **Frozen alarm stream (`NASIM-GBT` at primary `0.20 FA/day` operating point from §8):**
  - On `val`, alarms are generated from the **leak-free 5-fold blocked whole-day OOF predictions** (`p_oof >= 0.81`, `persist = 2`, `silence = 10 min`, `weighting = none`) so alarm timing on `val` matches genuine out-of-sample timing on `test` with zero in-sample optimism.
  - On `test`, alarms are generated from the single frozen `val`-trained 50-tree `NASIM-GBT` (`p >= 0.81`, `persist = 2`, `silence = 10 min`).
  - **Unit of analysis (controller decision point):** The **first alarm** `t_alarm` matched to each detected valid spike (`start <= t_alarm <= end + 2 min`, matching `analysis/metrics.py:score`). Unmatched false alarms are excluded from supervised ground-truth metrics (no spike exists) and summarized separately as a controller-safety diagnostic.
- **Frozen targets (labelled strictly from the existing offline labeller `analysis/sandia_spikes.py:label_1min`):**
  1. **Cause (`cause`, 3 classes):** `non_irradiance` (wind-lull; $f_G \le 1/3$), `irradiance` ($f_G \ge 2/3$), `mixed` ($1/3 < f_G < 2/3$). **Wind is NEVER used as an input feature**; wind is used strictly for offline physical characterization of the `non_irradiance` class.
  2. **Remaining temperature rise to peak (`remaining_rise_C`, °C):** $\max(0,\; T_{\text{peak}} - T(t_{\text{alarm}}))$, where $T_{\text{peak}}$ is the 4-RTD mean temperature at the event's labelled peak `end`.
  3. **Minutes until peak (`time_to_peak_min`, min):** $\max(0,\; (t_{\text{peak}} - t_{\text{alarm}}) / 60)$.

### 9.2 Frozen ESP32-Computable Alarm-Time Features (NO Wind Input)
Only strictly causal quantities computable by the ESP32 logger at `t_alarm` from its **existing** 10-min `T` and `G` ring buffers, ambient temperature `Ta`, solar clock, and thermal `cusum_core` — **zero wind inputs, zero new sensors, zero extra ring-buffer RAM** (`18` features total):
- **Existing 10 `NASIM-GBT` no-wind features (`f[0..9]`):** `rise_2m`, `rise_5m`, `rise_10m`, `g_change_2m`, `g_range_10m`, `kc`, `cos_zenith`, `excess_per_g`, `cusum_d`, `cusum_S`.
- **8 alarm-time zero-wind features from the same 10-min rings (`f[10..17]`):**
  - `g_now` $= G[k]$ (`W/m²`, current POA level)
  - `dg_2m` $= G[k] - G[k - N_2]$ (`W/m²`, absolute 2-min POA change)
  - `dg_5m` $= G[k] - G[k - N_5]$ (`W/m²`, absolute 5-min POA change)
  - `dg_10m` $= G[k] - G[k - N_{10}]$ (`W/m²`, absolute 10-min POA change)
  - `g_rise_10m` $= G[k] - \min(G[k - N_{10}..k])$ (`W/m²`, recovery from deepest cloud trough in last 10 min)
  - `g_drop_10m` $= \max(G[k - N_{10}..k]) - G[k]$ (`W/m²`, drop from 10-min POA peak)
  - `t_excess` $= T[k] - T_a[k]$ (`°C`, current module temperature excess over ambient)
  - `accel_2m_5m` $= \text{rise\_2m} - 0.4 \cdot \text{rise\_5m}$ (`°C`, thermal rise acceleration vs 5-min average rate)

### 9.3 Frozen Models (Small ESP32-Sized GBTs) and Conformal 80% Intervals
All models are deterministic single-thread LightGBM (`deterministic = True`, `force_row_wise = True`, `n_jobs = 1`, `random_state = 0`), bounded tightly so all four models (`NASIM-GBT` + `Cause-GBT` + `Size-GBT` + `Time-GBT`) fit comfortably together in `firmware/logger` flash with `0 B` extra static RAM:
1. **Cause classifier (`Cause-GBT`):** 3-class LightGBM (`objective = "multiclass"`, `num_class = 3`, `max_depth = 3`, `num_leaves = 8`, `min_child_samples = 20`, `learning_rate = 0.1`). Bounded 5-fold blocked whole-day OOF sweep on `val` over `n_estimators ∈ {15, 25}` (`45` or `75` shallow depth-3 trees total) $\times$ `class_weight ∈ {"balanced", None}` (`4` variants); pick one by highest `val` OOF balanced accuracy, then refit once on all `val` alarm events.
2. **Size and Duration regressors (`Size-GBT`, `Time-GBT`):** Separate `LGBMRegressor` models (`max_depth = 3`, `num_leaves = 8`, `min_child_samples = 20`, `learning_rate = 0.1`), bounded 5-fold blocked whole-day OOF sweep on `val` over `n_estimators ∈ {15, 30}` $\times$ `objective ∈ {"regression_l1", "regression"}` (`4` variants per target); pick one per target by lowest `val` OOF MAE, clamp predictions at $\ge 0.0$, and refit once on all `val` alarm events.
3. **80% prediction intervals (ESP32-native split-conformal calibration):** Using leak-free `val` OOF signed residuals $r_i = y_i - \hat{y}_{\text{oof}}(x_i)$, freeze finite-sample corrected 10th and 90th residual quantiles $(q_{10}, q_{90})$ per predicted cause class (`non_irradiance`, `irradiance`, `mixed`, falling back to global `val` OOF quantiles if a class has $< 20$ `val` events). At inference, the 80% interval is $[\max(0, \hat{y} + q_{10}),\; \max(0, \hat{y} + q_{90})]$, costing only 6 floating-point constants per target on ESP32 and guaranteeing zero quantile crossing.

### 9.4 Frozen Baselines (Tuned on `val` Only)
1. **Cause baseline — `dG/dt` rule alone:** Two ordered thresholds $(\tau_{\text{lo}}, \tau_{\text{hi}})$ on `dg_2m` (`dg_2m <= tau_lo -> non_irradiance`, `dg_2m >= tau_hi -> irradiance`, else `mixed`), tuned on `val` via dense 2D grid (`tau_lo ∈ [-200..200]` step `10 W/m²`, `tau_hi ∈ [tau_lo..400]` step `10 W/m²`) to maximize `val` balanced accuracy. *(A diagnostic 2-threshold rule on 10-min `g_rise_10m` is also logged separately to distinguish 2-min `dG/dt` from 10-min POA memory.)*
2. **Size & Duration baselines:**
   - **`val` median:** Constant predictor equal to the `val` sample median for each target, paired with the `val` 10th–90th percentile 80% interval.
   - **Simple linear model on rise rate:** L1 linear regression ($\hat{y} = \max(0, a + b \cdot \text{rise\_2m})$) fitted on `val` (`rise_2m` = 2-min rise rate), paired with `val` OOF conformal 80% prediction intervals. *(OLS linear regression on `rise_2m` logged as sensitivity.)*

### 9.5 Primary Metrics and Uncertainty
Whole-day percentile bootstrap (`n = 2000`, `seed = 0`) over the `168` held-out `test` days gives 95% CIs and paired differences on the exact same resampled days:
- **Cause classification:** **Balanced accuracy** (macro recall across `{non_irradiance, irradiance, mixed}`, primary), paired `Cause-GBT minus dG/dt` balanced accuracy, full **3×3 confusion matrix**, per-class recall/precision/F1 (`non_irradiance` highlighted first), and binary `non_irradiance` vs `irradiance-involved` accuracy.
- **Size (`remaining_rise_C`, °C) & Duration (`time_to_peak_min`, min):** **MAE** (primary), paired `GBT minus val-median` and `GBT minus linear-rise-rate` MAE, **80% prediction interval empirical coverage** (target `80%`) and **median interval width**, all reported **overall and split by true cause** (`non_irradiance` first, then `irradiance`, `mixed`), plus secondary `RMSE` and Spearman $\rho$.
- **ESP32 combined fit & parity:** Export `Cause-GBT`, `Size-GBT`, and `Time-GBT` to C via `m2cgen`, compile ALL FOUR models (`NASIM-GBT` + `Cause` + `Size` + `Time`) together into `firmware/logger` for `esp32:esp32:esp32wrover` (compile-only, **no flashing**, `0` own warnings), and verify PC-vs-C double-precision parity (`max |diff| < 1e-12`, `0` cause flips on `test`) plus single-precision `float` parity.

### 9.6 Pre-Specified Reporting Commitment If Models Fail
- **Cause classifier succeeds** iff on `test`, paired 95% CI for `Cause-GBT minus dG/dt` balanced accuracy lies strictly $> 0$ AND balanced accuracy exceeds `0.60`.
- **Size or Duration regressor succeeds** iff on `test`, paired 95% CIs for MAE vs BOTH `val median` and `linear rise-rate` lie strictly $< 0$ AND overall 80% prediction interval coverage lies in `[0.70, 0.90]`.
- If any model fails (does not beat its baselines overall or on `non_irradiance` wind-lull spikes, miscalibrates its 80% intervals outside `[0.70, 0.90]`, or leaves error too wide for differentiated spray dosing):
  1. Report every `test` metric, confusion matrix, per-cause MAE, interval coverage/width, and paired CI verbatim in `docs/CAUSE_SIZE_SANDIA.md` without adding wind features, expanding ESP32 tree budgets, or retuning on `test`.
  2. State explicitly which downstream controller action is **NOT** supported by the alarm-time signal (for example, recommending fixed-duration spray rather than variable dosing if remaining rise or time-to-peak cannot reliably beat the median/linear baseline).

---

## 10. Secondary Analyses: Learning Curve and Alarm Timing (Sandia 2020)

**Date frozen:** `2026-12-02` (added on branch `nasim-v1-freeze` from `nasim-cause-size` commit `6b2547f`, **before running any learning-curve or timing script**)  
**Status — SECONDARY ANALYSIS DISCLOSURE:** The Sandia PSEL 2020 held-out test split (`2020-07-17` through `2020-12-31`, `168` days, `591` valid spikes) was **already evaluated** in Sections 7–9 ([TRANSFER_SANDIA.md](TRANSFER_SANDIA.md), [REAL_TRAIN_SANDIA.md](REAL_TRAIN_SANDIA.md), [CAUSE_SIZE_SANDIA.md](CAUSE_SIZE_SANDIA.md)). Accordingly, the learning-curve and alarm-timing analyses specified in this section are explicitly classified as **SECONDARY (post-hoc / exploratory) analyses** — NOT fresh blind confirmatory tests. Their purpose is to determine the sample-size deployment rule and quantify physical alarm timing before freezing `nasim-v1.0` for prospective evaluation in Makkah (§11).

### 10.1 Secondary Analysis A: Local-Data Learning Curve & Adaptation (`val` subsets → `test`)
- **Dataset and split:** Identical Sandia 2020 1-min dataset (`exclude_january = True`), `val` = `2020-02-01`–`2020-07-16` (`167` days), `test` = `2020-07-17`–`2020-12-31` (`168` days), same 10 strictly causal zero-wind features and same ESP32 model limits (`50` trees, `max_depth = 4`, `<= 15` leaves).
- **Experiment 1 — Cold-start local training (`N ∈ {7, 14, 30, 60, 167}` `val` days):**
  - **Chronological prefixes:** First `N` valid `val` days (`val_dates[:N]`), representing a fresh site starting on Feb 1 and waiting `N` days before deploying.
  - **5 random whole-day subsets per size (`N ∈ {7, 14, 30, 60}`):** Sample `N` distinct days without replacement from the `167` `val` days using fixed seeds `100..104` (sorted chronologically), averaging out seasonal start-date luck.
  - **Own-days-only tuning (strict zero leakage from other `val` days or `test`):**
    - **`NASIM-GBT`:** Inside the `N` days only, run 5-fold contiguous whole-day blocked OOF CV (`k = 5` folds) across the same 4 ESP32 variants (`weighting ∈ {sqrt, none}` × `persist ∈ {1, 2}`), sweep `p_thr` on `P_GRID_DENSE` targeting OOF `FA/day <= 0.20` (tie-breaking identically to §8.3; if no setting achieves `<= 0.20`, select lowest OOF `FA/day` then highest recall), then fit one final 50-tree `NASIM-GBT` on all `N` days. *(Conservative guard for tiny `N`: keep `min_child_samples = 50` whenever `n_pos >= 50`, falling back to `max(10, n_pos // 2)` only if a 7-day fold has `< 50` positive samples.)*
    - **`CUSUM`:** Sweep the exact same 460-point `(kappa, h)` grid (§8.3) strictly on those **exact same `N` days**, selecting the setting maximizing recall subject to `FA/day <= 0.20` on those `N` days (same fallback if none satisfies `<= 0.20`).
- **Experiment 2 — Pre-train Feb–Apr, fine-tune on `N` later days:**
  - **Pre-training pool:** `2020-02-01`–`2020-04-30` (`90` days, strict first part of `val`).
  - **Later adaptation pool:** `2020-05-01`–`2020-07-16` (`77` days, completely disjoint from Feb–Apr and `test`).
  - **Adaptation sizes:** `N ∈ {0 (Feb–Apr zero-shot), 7, 14, 30, 60, 77 (all May–Jul16)}` later days (chronological prefix starting May 1, plus `5` random whole-day subsets per `N ∈ {7, 14, 30, 60}` with fixed seeds `200..204`).
  - **Warm-start fine-tuning (exact 50-tree ESP32 budget preserved):** Pre-train a 35-tree depth-4 base `NASIM-GBT` on Feb–Apr (`weighting = none`, matching §8's winner; `N = 0` uses a 50-tree Feb–Apr model calibrated on Feb–Apr 5-fold OOF). For each `N >= 7` subset, continue boosting via LightGBM `init_model` adding `15` depth-4 trees on the `N` later days (`35 + 15 = 50` trees total), calibrating `(p_thr, persist)` strictly via 5-fold blocked OOF CV of the fine-tune step on those `N` later days targeting `<= 0.20 FA/day`. Also log a threshold-recalibration-only sensitivity (frozen 50-tree Feb–Apr model with `p_thr` recalibrated on the `N` later days) alongside `CUSUM` tuned on those same `N` later days.
- **Metrics reported on `test` vs training days `N`:**
  - Primary: **wind-lull (`non_irradiance`) recall**, **overall recall**, and **achieved `test` `FA/day`** at each subset's own-days-calibrated `0.20 FA/day` operating point.
  - Secondary diagnostic: recall at exact `test`-matched `0.20 FA/day` (oracle threshold on `test`) to separate underlying model discrimination from small-`N` threshold calibration variance.
  - **Conservative "beats CUSUM" rule (for the one-sentence answer and §11 Makkah retraining trigger):** Smallest `N` at which `NASIM-GBT` beats `CUSUM` on both wind-lull recall and overall recall while keeping achieved `test` `FA/day <= 0.20` (and `<= CUSUM` achieved `FA/day`), holding consistently for both the chronological prefix and the median of the 5 random subsets and remaining ahead at all larger `N`.

### 10.2 Secondary Analysis B: Alarm Timing on `test` at Frozen `0.20 FA/day` Operating Points
- **Detectors compared:** Frozen §8 `val`-selected `0.20 FA/day` operating points (`out/real_train_sandia/val_artifacts/frozen_val_selections.json`) evaluated on `test` (`591` valid spikes):
  - **`NASIM-GBT`:** `weighting = none`, `persist = 2`, `p_thr = 0.81` (`0.060 FA/day` on `test`).
  - **`CUSUM`:** `kappa = 0.22 °C`, `h = 1.50 °C` (`0.084 FA/day` on `test`).
- **Frozen timestamp definitions (1-minute Sandia `T_mod` = 4-RTD mean):**
  1. **`t_onset` (`start`):** Latest local temperature minimum in `[t_3C - 10 min, t_3C]` marking the start of the rising segment (`analysis/sandia_spikes.py:find_rises_1min`).
  2. **`t_3C` (`t_theta`):** First 1-minute sample where `T_mod(t) - T_mod(t_onset) >= 3.0 °C` within 10 min of `t_onset` (the exact 3 °C threshold crossing).
  3. **`t_alarm`:** First alarm timestamp issued by the detector within `[t_onset, t_peak + 2 min]` (`analysis/metrics.py:score`, 2-min post-peak grace window).
  4. **`t_peak` (`end`):** Peak timestamp of the spike — last sample not exceeded within the following `5 min` (`SPIKE_PEAK_HOLD_MIN = 5`).
- **Frozen timing & headroom metrics (reported as median and IQR `[Q25, Q75]` split by cause: `non_irradiance` first, then `irradiance`, `mixed`, `all`):**
  1. **`onset → alarm` (min):** `(t_alarm - t_onset)` in minutes (`>= 0`; smaller = faster response after onset).
  2. **`3 °C crossing → alarm` (min):** `(t_alarm - t_3C)` in minutes (**negative = early warning BEFORE 3 °C is reached**; positive = after 3 °C crossing; equals `-lead_time`).
  3. **`alarm → peak` (min):** `(t_peak - t_alarm)` in minutes (positive = remaining climb time before peak; negative down to `-2 min` = alarm fired in post-peak grace window).
  4. **`fraction of rise still to come at alarm`:** `0.0` if `t_alarm >= t_peak` (spike already peaked), else `clip((T_mod(t_peak) - T_mod(t_alarm)) / (T_mod(t_peak) - T_mod(t_onset)), 0, 1)`.
- **Reporting format:** Report BOTH (i) all spikes detected by each detector (with detection counts `n / N`) and (ii) the **paired mutually-detected subset** (`NASIM ∩ CUSUM`, with paired median difference and 95% whole-day bootstrap CI) so recall differences do not confound timing comparisons, plus the fraction of post-peak grace-window alarms (`t_alarm > t_peak`).

---

## 11. Prospective Makkah Field Evaluation (`nasim-v1.0` Freeze)

**Date frozen:** `2026-12-02` (frozen on branch `nasim-v1-freeze` and tagged as annotated git tag **`nasim-v1.0`**, **prior to ingesting any Makkah outdoor field deployment data**)  
**Status:** Prospective confirmatory pre-registration for our `100 W` monocrystalline c-Si rooftop stand in Makkah (`21.42° N`, `39.83° E`, `277 m`, `Asia/Riyadh` UTC+3). All model weights, C exports, operating points, and approximate conformal constants below are **bit-frozen at tag `nasim-v1.0`** before Makkah field data are evaluated.

### 11.1 Frozen `nasim-v1.0` Model Files and SHA-256 Checksums

All deployed artifacts are stored with LF line endings under `models/nasim_v1.0/` (manifest: `models/nasim_v1.0/SHA256SUMS.txt`). **`Time-GBT` is explicitly excluded** from `nasim-v1.0` (negative result in [CAUSE_SIZE_SANDIA.md](CAUSE_SIZE_SANDIA.md); the controller uses fixed short closed-loop spray pulses instead).

| Frozen file (`models/nasim_v1.0/`) | Bytes | Role in `nasim-v1.0` | SHA-256 |
|---|---:|---|---|
| `nasim_gbt_real_sandia.txt` | 88,380 | `NASIM-GBT` detector (50 depth-4 trees, zero wind) | `2d3e8a27b1904ff5697c0ee2c721cd197f4dffdf0acd551f648d51c7e23bea85` |
| `cause_gbt_sandia.txt` | 73,664 | `Cause-GBT` 3-class classifier (`25 × 3` depth-3 trees, zero wind) | `6a488e1934741f9b996bbcb1ed53f39f366b302d3232f36fe1ae8fe93566d8a3` |
| `size_gbt_sandia.txt` | 26,714 | `Size-GBT` remaining-rise regressor (`30` depth-3 L1 trees, zero wind) | `9374301a066b250506cff2d1ec416bc4d7feddb73ab7c2e1f61aa03194c6a779` |
| `frozen_val_selections.json` | 31,296 | Frozen Sandia `val` operating points (`NASIM`: `p >= 0.81, persist = 2`; `CUSUM`: `kappa = 0.22 °C, h = 1.50 °C`) | `58b8aa4d5b818055388d670c0715cbc11e07e60e31e75c4fc2d569f7bf65aaab` |
| `frozen_cause_val.json` | 3,987 | Frozen cause metadata & `g_rise_10m` (`30 / 270 W/m²`) / `dg_2m` (`10 / 50 W/m²`) rule thresholds | `ea519537e9f2deb7cf1ac9c7ee0870e2fe6c3250f20f1e3240e63a608d3bf540` |
| `frozen_reg_val.json` | 8,685 | Frozen `Size-GBT` baselines & approximate 80% split-conformal residual quantiles | `781161504ba0a09f907388ebb1effbda984ef8c6ac332988def32bf0f4b8ab1f` |
| `esp32/nasim_model_nowind.c` | 96,803 | Exported C (`m2cgen 0.10.0`) for `NASIM-GBT` (`38,137 B` Xtensa `.text`) | `853a1638b73c338234f40f1d9da181e66eafde3e1b11b1250cdf5ed5b8171064` |
| `esp32/nasim_cause_model.c` | 66,133 | Exported C for `Cause-GBT` (`25,807 B` Xtensa `.text`) | `cd0139cff3f42d74de3eb8a21cd1aa94782d7e6882343a5802f451ba6b979c06` |
| `esp32/nasim_size_model.c` | 25,379 | Exported C for `Size-GBT` (`10,663 B` Xtensa `.text`) | `3b3b9b83bb902ae8bc0166afec7d095fbe0f6af868b3609bb10f6ac32a7d0374` |
| `esp32/nasim_cause_size_conformal.h` | 692 | 6 approximate 80% PI constants for `Size-GBT` (no `Time-GBT`) | `f63ccc7bfae938426d1dfce7674f66d3d139db65e0dc8271a7f645eb6b7cb803` |
| `esp32/nasim_tuned.h` | 291 | Frozen detector threshold header (`p >= 0.81`, `persist = 2`) | `8b0c2dc0ef18b0501801d3d06e0bf409a61218595359cc9db41aba8c86e31d5f` |

### 11.2 10-Second to 1-Minute Causal Resampling Protocol (Makkah Logger CSV → 1-Min Pipeline)
To evaluate `nasim-v1.0` cleanly on our 10-second Makkah field logs (`firmware/logger` CSV v3, `DT_S = 10 s`) with zero look-ahead:
1. **Back-of-module temperature (`T_mod`):** At each 10-s row, apply the pre-deployment water-bath offset calibration to `T1..T5` (`DS18B20`), drop flagged sentinel/fault readings, and take the mean across valid sensors (require `>= 3` of `5` valid sensors per 10-s row).
2. **Causal 1-minute bin averaging:** Aggregate valid 10-s rows into non-overlapping 1-minute bins `(t - 60 s, t]` timestamped at the **right bin edge `t`** (`Asia/Riyadh` local time, exact minute boundary) so every 1-min value uses strictly past/present samples — exact zero look-ahead. Compute arithmetic means of `T_mod`, POA irradiance `G` (PYR20), ambient temperature `T_ambient` (BME280/BMP280), and (for offline characterization ONLY, **never as a model input**) wind speed.
3. **Bin-coverage, exclusion, and segmentation rules:**
   - Require `>= 4` valid 10-s samples out of `6` inside a 1-minute bin; otherwise mark the bin missing.
   - Exclude 1-minute bins overlapping active spray pulses plus post-spray cooling recovery windows, manual cleaning/maintenance windows, or PWM battery charge-limiting runs (`charge_limited == 1` per `config.CHARGE_LIMIT_V` / `CHARGE_LIMIT_ROWS`), matching `analysis/ingest.py`.
   - Restrict to daytime `06:00–18:00` local time (`Asia/Riyadh`). Any gap `> 60 s` between consecutive valid 1-min rows increments `segment`, resetting all 10-min ring buffers and CUSUM state identically to `analysis/sandia_transfer.py:build_features_1min`.
4. **Site solar geometry & spike labeller:** Use Makkah coordinates (`21.42° N`, `39.83° E`, `tz = +3.0 h`) and the physically measured stand tilt/azimuth (recorded before evaluation, nominal `20°` tilt / `180°` south) in `solar_angles_site` and `clear_sky_poa_site`. Apply the exact same frozen 1-min spike labeller (`>= 3.0 °C` within `10 min`, `5 min` peak hold, `cos(zenith) >= 0.20`, first-order lag cause fraction `f_G <= 1/3` wind-lull `non_irradiance`, `f_G >= 2/3` `irradiance`, else `mixed`; wind used strictly offline to verify that `non_irradiance` spikes coincide with wind lulls).

### 11.3 Evaluation Order: Zero-Shot First, Then Learning-Curve-Derived Local Retraining Rule
1. **Stage 1 — Zero-Shot Evaluation First (MANDATORY):**
   - Verify all SHA-256 checksums in §11.1 before scoring.
   - Run the frozen `nasim-v1.0` models (`NASIM-GBT` at `p >= 0.81, persist = 2`, `Cause-GBT`, `Size-GBT`, and frozen Sandia `CUSUM` at `kappa = 0.22 °C, h = 1.50 °C`) **completely unchanged** on all collected valid Makkah days first (no threshold or weight edits).
   - Report both (a) raw zero-shot performance at the frozen Sandia thresholds (achieved `FA/day` and per-cause recall) and (b) zero-shot discrimination at matched `0.20` and `0.50 FA/day` (to distinguish a simple threshold offset from true domain shift between the `325 W` Albuquerque HIT rack and the `100 W` Makkah mono c-Si stand).
2. **Stage 2 — Pre-Registered Local Retraining Rule (Derived From [LEARNING_CURVE_AND_TIMING.md](LEARNING_CURVE_AND_TIMING.md) §1):**
   All local adaptation/retraining uses **strict chronological day splits** (never evaluating on any day used for training or threshold calibration):
   - **After `14` valid Makkah days (threshold-recalibration check, if `>= 30` total days are available so days `15+` remain held out):** Keep the frozen 50-tree `nasim-v1.0` weights untouched and recalibrate only `(p_thr, persist)` on days `1..14` targeting `<= 0.20 FA/day` (motivated by §1.2 of the Sandia learning curve, where threshold recalibration alone beat `CUSUM` at `14` days without small-sample tree overfitting). Evaluate prospectively on days `15+`.
   - **After `30` valid Makkah days (PRIMARY local retraining trigger, once `>= 60` total days exist so days `31+` form a `>= 30`-day held-out test split):** Guided by §1.1 of the Sandia learning curve — where cold-start `NASIM-GBT` reliably crossed above `CUSUM` at **`N = 30` days** (`78.6%` vs `54.4%` median wind-lull recall at `0.089` vs `0.083 FA/day`) while `7–14` days were insufficient or unstable — retrain `NASIM-GBT` (50 depth-4 trees, 5-fold blocked OOF CV on days `1..30`), `Cause-GBT` (`25 × 3` depth-3 trees), and `Size-GBT` (`30` depth-3 L1 trees + Makkah split-conformal approximate 80% quantiles) strictly on days `1..30`, tuning `CUSUM`, `Threshold`, `Short-window slope`, `dG/dt`, and the `g_rise_10m` cause rule with the exact same tuning budget on days `1..30`. Evaluate **ONCE** on held-out days `31+`.
   - **After `60` valid Makkah days (full-saturation update, once `>= 90` total days exist so days `61+` form a `>= 30`-day held-out test split):** Guided by §1.1's `N = 60` saturation point (`81.6%` vs `51.5%` prefix wind-lull recall at tightly matched `0.077` vs `0.065 FA/day`), run one final retrain on days `1..60` (all baselines retuned equally on days `1..60`) and evaluate **ONCE** on held-out days `61+`.
   - *(Note: If 10-second native models are later explored in Makkah, they must be pre-registered as `nasim-v2` in a separate dated section and never conflated with this `nasim-v1.0` 1-minute evaluation.)*

### 11.4 Frozen Metrics by Cause and Reporting Commitments
Every Makkah stage (Stage 1 zero-shot and Stage 2 local-adapted/retrained) reports the **exact same metrics split by cause (`non_irradiance` wind-lull FIRST, then `irradiance`, `mixed`, `all`)** with 95% whole-day percentile bootstrap CIs (`n = 2000`, `seed = 0`):
1. **Detection:** Recall at matched `FA/day` (`0.20 FA/day` primary, `0.50 FA/day` secondary), achieved `FA/day`, `F1`, and paired `NASIM-GBT minus CUSUM` recall differences (95% CI).
2. **Alarm timing:** Median and IQR `[Q25, Q75]` of `onset → alarm`, `3 °C crossing → alarm`, `alarm → peak`, and `fraction of rise still to come at alarm`, both on all detected spikes and on the paired mutually-detected subset (`NASIM ∩ CUSUM`), plus post-peak alarm percentage.
3. **Downstream alarm-time models:** `Cause-GBT` balanced accuracy, 3×3 confusion matrix, binary wind-lull accuracy, and paired 95% day-bootstrap CIs vs both `dG/dt` (`dg_2m`) and the `10-min g_rise_10m` rule; `Size-GBT` MAE, paired ΔMAE vs `val` median and `Linear rise_2m (L1)`, and approximate 80% PI coverage & median width.
4. **Honest negative-result & safety commitment:** Report zero-shot transfer failures, false-alarm overshoots, or any case where `CUSUM` or `g_rise_10m` matches or beats `NASIM-GBT` / `Cause-GBT` verbatim without test peeking. Any Makkah-retrained model must pass full C export, PC-vs-C `double`/`float` parity (`0` alarm mismatches, `0` cause flips), and compile-only ESP32 verification (`0` own warnings, `<= 75%` app flash) before flashing hardware.

---

## 12. Secondary PC-Only Deep-Learning Benchmark (Sandia 2020)

**Date frozen:** `2026-12-02` (added on branch `dl-benchmark` from `nasim-v1-freeze` commit `5aad1dd` / tag `nasim-v1.0`, **before training any deep-learning model**)  
**Status — SECONDARY BENCHMARK & CONSERVATIVE COMPLETION NOTE:**
1. **Secondary analysis disclosure:** Because the Sandia PSEL 2020 test split (`2020-07-17`–`2020-12-31`, `168` days, `591` valid spikes) was already evaluated in Sections 7–10, this deep-learning comparison is explicitly classified as a **secondary benchmark** rather than a fresh blind confirmation.
2. **Scope (PC only, nothing goes into firmware):** No deep-learning model is exported to C or integrated into `firmware/logger`; `models/nasim_v1.0/` and all ESP32 sketches remain untouched.
3. **Conservative design choices (documented transparently):** Where the overnight task prompt was truncated after *"same primary metric (recall at matched FA/day, by cause, wind-lull first), same"*, we adopt the most conservative parallel to §8: **same zero-wind strictly causal inputs**, **same 5-fold blocked whole-day OOF tuning budget on `val`**, **same paired 95% whole-day bootstrap CIs (`n = 2000`, `seed = 0`)**, **same honest reporting rule if DL does not beat `NASIM-GBT`**, and **zero unpinned external DL dependency installs** (clean, deterministic NumPy/BLAS implementations with finite-difference gradient verification in `pytest` so the repo's Python `3.14.2` environment remains intact and reproducible).

### 12.1 Frozen Split and Strictly Causal Zero-Wind Inputs
- **Same dataset, exclusions, and chronological split:** `val` = `2020-02-01`–`2020-07-16` (`167` days, `1,114` valid spikes) for all training, early stopping, variant selection, and threshold calibration; `test` = `2020-07-17`–`2020-12-31` (`168` days, `591` valid spikes) evaluated **once** at frozen `val` models and thresholds.
- **Zero wind inputs (verified by unit test):** Wind is NEVER passed to any DL model.
- **Two causal input representations (both standardized strictly on training-fold statistics):**
  1. **Same 10 `NASIM` 1-min features (`f[0..9]`):** Isolates neural capacity vs 50-tree GBT on identical engineered features.
  2. **Raw causal 1-min sensor sequence (`5` channels, zero hand-crafted `CUSUM` or `kc`):** At each step $\tau \in [t - L + 1,\; t]$ within the same continuous `segment` (`L = 11` matched 10-min lookback primary; `L = 31` 30-min extended-context sensitivity):
     - `dT_win(tau)` $= T_{\text{mod}}(\tau) - T_{\text{mod}}(t - L + 1)$ (°C, window-relative temperature trajectory)
     - `T_excess(tau)` $= T_{\text{mod}}(\tau) - T_{\text{amb}}(\tau)$ (°C, excess above ambient)
     - `dT_1m(tau)` $= T_{\text{mod}}(\tau) - T_{\text{mod}}(\tau - 1)$ (°C/min, causal 1-min increment)
     - `G_poa(tau)` (W/m², POA irradiance)
     - `cos_zenith(tau)` (deterministic solar geometry)

### 12.2 Frozen PC-Only Deep-Learning Model Suite (Deterministic Seed `0`)
All models train on binary spike sample targets (`gbt.sample_targets`, identical to `NASIM-GBT`) via mini-batch AdamW (`lr = 2e-3`, `weight_decay = 1e-4`, cosine LR decay, `batch_size = 512`, `max_epochs = 25`, early stopping patience `5` on an inner chronological 20% validation slice of each training fold — zero leakage into held-out OOF fold or `test`):
1. **`MLP (10 NASIM features)`:** 3-hidden-layer MLP (`10 → 64 → 64 → 32 → 1`, ReLU, `~6.9k` params) on the exact 10 NASIM features.
2. **`1D-CNN (10-min raw window, L = 11)`:** 3-layer causal 1D ConvNet (`Conv1D 5→24→24→24`, kernel size `3`, ReLU, concatenated `[last-step, max-pool, mean-pool]` → `72 → 32 → 1`, `~6.3k` params).
3. **`GRU (10-min raw window, L = 11)`:** Single-layer Gated Recurrent Unit (`GRU 5→32` over 11 causal steps, concatenated `[h_last, max_pool(h)]` → `64 → 32 → 1`, `~5.9k` params).
4. **`Dilated 1D-CNN (30-min raw window, L = 31)` *(extended-context sensitivity)*:** 3-layer causal dilated 1D ConvNet (`dilations = 1, 2, 4`, kernel size `3`, channels `5→24→24→24`, `[last, max, mean]` → `72 → 32 → 1`, `~6.3k` params) testing whether 3× longer lookback beats 10-min `NASIM-GBT`.

### 12.3 Equal `val`-Only Tuning Budget, Metrics, and Honest Reporting Rule
- **Tuning (strictly on `val` OOF):** Same 5 contiguous whole-day `val` folds as §8; bounded sweep over `weighting ∈ {none, sqrt}` × `persist ∈ {1, 2}` × `P_GRID_DENSE` (`106` thresholds), picking one `(weighting, persist, p_thr)` per architecture by §8.3's rule at `<= 0.20 FA/day` (and freezing the `0.50 FA/day` threshold similarly). Final model is trained once on all `val` days for the median best epoch from the 5 OOF folds.
- **Primary metrics on `test` (`wind-lull non_irradiance` FIRST, then `irradiance`, `mixed`, `all`):**
  - Recall at the `val`-calibrated `0.20 FA/day` operating point (reporting achieved `test` `FA/day`) **and** recall at exact `test`-matched `0.20` and `0.50 FA/day` (so threshold calibration offset is separated from discrimination).
  - Paired differences **`DL minus NASIM-GBT`** and **`DL minus CUSUM`** with 95% whole-day percentile bootstrap CIs (`n = 2000`, `seed = 0`), plus alarm timing (`3 °C → alarm` median) and PC compute/size overhead (parameter count, float32 weights, training seconds, inference ms / 1,000 samples).
- **Reporting commitment:** Report every `test` metric and paired CI verbatim in `docs/DL_BENCHMARK_SANDIA.md`. If no DL model beats `NASIM-GBT` with paired 95% CI strictly $> 0$ on wind-lull recall at matched `0.20 FA/day`, state plainly that the 50-tree ESP32-sized `NASIM-GBT` matches or outperforms PC-only deep learning on this 1-min field PV task at a fraction of the size and compute cost.

---

## 14. Hybrid v2 (secondary, Sandia)

**Date frozen:** `2026-12-02` (added on branch `hybrid-v2` created from `origin/dl-benchmark` commit `78324e4`, **before running any v2 experiment**)  
**Status — SECONDARY RESEARCH ONLY (`nasim-v1.0` REMAINS FROZEN):**
1. **Secondary analysis disclosure:** Because the Sandia PSEL 2020 test split (`2020-07-17`–`2020-12-31`, `168` valid local days, `591` valid natural spikes: `103` `non_irradiance` wind-lull, `395` `irradiance`, `93` `mixed`) was already evaluated in §§7–12, every test-set metric, CI, and verdict below is explicitly classified as a **SECONDARY analysis (test reused)** — NOT a fresh blind confirmation.
2. **Scope boundary:** `main`, tag `nasim-v1.0`, `nasim-v1-freeze`, `bench-v1`, `models/nasim_v1.0/`, `firmware/`, and `export/c/generated/` remain strictly untouched. `NASIM-GBT v1.0` stays the frozen official model for prospective Makkah field evaluation (§11); this section specifies PC-only `v2` research experiments on Sandia 2020.

### 14.1 Frozen Dataset, Splits, Labels, and Tuning Protocol
- **Identical data, exclusions, labels, cause classes, and scoring code** as §§7–12 (`analysis/sandia_ingest.py`, `analysis/sandia_spikes.py`, `analysis/sandia_transfer.py`, `analysis/sandia_real_train.py`, `analysis/sandia_learning_curve.py`, `analysis/sandia_timing.py`, `analysis/sandia_dl_multiseed.py`): January 2020 excluded; daytime `06:00–18:00` MST (`DAY_H = 12.0 h`); valid spikes $\ge 3.0\ ^\circ\text{C}$ within `10 min`, `5 min` peak hold, onset $\cos\theta_z \ge 0.20$; causes `non_irradiance` ($f_G \le 1/3$, wind-lull, reported FIRST), `irradiance` ($f_G \ge 2/3$), `mixed` ($1/3 < f_G < 2/3$).
- **Model selection / tuning (`val` only):** `2020-02-01`–`2020-07-16` (`167` valid local days, `1,114` valid spikes: `294` `non_irradiance`, `677` `irradiance`, `143` `mixed`), using 5-fold contiguous whole-day blocked OOF CV (`weighting ∈ {none, sqrt}`, `persist ∈ {1, 2}`, `P_GRID_DENSE`, targeting `<= 0.20 FA/day` via §8.3's tie-breaking rule).
- **Held-out test evaluation (evaluated ONCE per final model, SECONDARY — test reused):** `2020-07-17`–`2020-12-31` (`168` days, `591` spikes, `103` `non_irradiance`).
- **Zero wind at inference (all detectors):** Wind speed is NEVER passed as a detector input feature at inference time (verified by unit tests). *(In Experiment B only, the Sandia `N`-day calibration fit uses `twin/fit.py:thermal_from_days` to identify the 3 physical constants `u0, u1, C` on those `N` calibration days; inference still uses a fixed constant wind speed with zero real-time wind input. Zero-wind 2-parameter `(u0, C)` calibration and fixed `v_const = 1.5 m/s` sensitivities are logged alongside.)*

### 14.2 Pre-Registered Experiments (A, B, C, D)

1. **Experiment A — Physics ablation of `NASIM-GBT`** (exact §8 `sandia_real_train` 50-tree ESP32 recipe: `max_depth = 4`, `num_leaves = 15`, `min_child_samples = 50`, 5-fold blocked whole-day OOF CV on `val`, `seed = 0`):
   - **(A1) Full 10 features:** `rise_2m, rise_5m, rise_10m, g_change_2m, g_range_10m, kc, cos_zenith, excess_per_g, cusum_d, cusum_S` (must reproduce frozen `NASIM-GBT v1.0`).
   - **(A2) Without online thermal-model residuals (`8` features):** drop `cusum_d` and `cusum_S`.
   - **(A3) Without physics residual or Faiman $1/U$ proxy (`7` features):** drop `cusum_d`, `cusum_S`, and `excess_per_g`.
   - *Small-data check:* Also evaluate A2 and A3 on the exact `N = 14` day cold-start protocol (`1` chronological prefix + `5` random whole-day subsets `COLD_SEEDS = 100..104`) to test Criterion 2 of the Decision Rule.
   - *Question:* How much does the physics part contribute?

2. **Experiment B — Locally re-calibrated physics (`N ∈ {7, 14, 30}` cold-start + `N = 167` full `val`):**
   - Fit the 3 physical thermal parameters — Faiman `u0`, `u1`, and lumped heat capacity `C` (`heat_capacity_j_per_k` at `area_m2 = config.AREA_M2 = 0.648 m²`) — strictly on the `N` local calibration days ONLY (`G >= 50 W/m²`), reusing `twin/fit.py:thermal_from_days(..., max_days=None)`.
   - Recompute the causal 1-min residual features (`cusum_d`, `cusum_S`) on both the `N` training days and `test` using those fitted `(u0, u1, C)` parameters with zero real-time wind at inference (primary: constant inference wind set to the calibration subset's own mean daylight wind `v_cal` so `U(v_cal)` matches the site's operating point without using test data or an inference anemometer; sensitivities logged for fixed `v_const = 1.5 m/s` and anemometer-free 2-parameter `(u0, C)` calibration).
   - Retrain `NASIM-GBT` (50 depth-4 trees, 5-fold blocked OOF CV inside those `N` days only) on the exact same `N` days (`N ∈ {7, 14, 30}` chronological prefixes `val_dates[:N]` AND the exact same 5 random whole-day subsets `COLD_SEEDS = 100..104` from `analysis/sandia_learning_curve.py`, plus full `val` `N = 167` for head-to-head evaluation against `NASIM-GBT v1.0`). Compare directly against the existing cold-start `NASIM-GBT` (frozen Makkah physics) and `CUSUM` learning-curve results (`docs/LEARNING_CURVE_AND_TIMING.md`).
   - *Question:* Does calibrating 3 physical parameters reduce the `~30`-day cold-start requirement?

3. **Experiment C — Physics-informed GRU (`6` channels, `L = 11`):**
   - Exact existing 10-min raw `CausalGRUNet` (`hidden_dim = 32`, `head_dim = 32`, `[h_last, max_pool]`, AdamW `lr = 2e-3`, `wd = 1e-4`, cosine decay, `batch_size = 512`, `max_epochs = 25`, inner 20% chronological early-stopping `patience = 5`, 5-fold blocked whole-day OOF CV on `val`) with `in_ch = 6`: the 5 existing causal zero-wind raw channels (`dT_win, T_excess, dT_1m, G_poa, cos_zenith`) **plus 1 extra channel = per-minute thermal-model residual sequence `cusum_d(t-10..t)`** (from the frozen Makkah online thermal model, identical to `build_features_1min`, `0.0` at segment step `0`, zero look-ahead, zero wind).
   - Run **5 independent seeds (`0, 1, 2, 3, 4`)** on full `val` (`167` days).
   - **Small-data runs (`N = 14` and `N = 30` days):** Evaluate on the exact `sandia_learning_curve.py` cold-start subsets (`1` chronological prefix with 5 seeds `0–4` + `5` random whole-day subsets `COLD_SEEDS = 100..104` with `seed = 0`, matching `sandia_learning_curve.py`'s subset protocol). Also run the baseline 5-channel raw `GRU` on the same `N = 14` and `N = 30` subsets so the small-data effect of adding `cusum_d` and the Decision Rule's `N = 14` check are cleanly isolated.

4. **Experiment D — Stacking (`10` `NASIM-GBT` features + OOF `GRU` score → `50`-tree `GBT`):**
   - For each of **5 seeds (`0, 1, 2, 3, 4`)** of the 10-min raw 5-channel `GRU`:
     - Generate strictly out-of-fold 5-fold blocked whole-day probabilities `p_oof_gru` on `val` (using that seed's `val`-selected GRU weighting) and final `val`-trained probabilities `p_test_gru` on `test`.
     - Append `gru_score` as the 11th feature to the 10 `NASIM-GBT` features (`X11_val = [X10_val, p_oof_gru]`, `X11_test = [X10_test, p_test_gru]`).
     - Train and calibrate a 50-tree ESP32-sized meta-`GBT` (`max_depth = 4`, `num_leaves = 15`, `min_child_samples = 50`) using 5-fold blocked whole-day OOF CV on `val` (`weighting ∈ {none, sqrt}`, `persist ∈ {1, 2}`, `P_GRID_DENSE`), then fit one final 50-tree meta-`GBT` on all `val` days and evaluate once on `test`. *(Standard 1-level OOF stacking on `val`; zero `test` leakage.)*
   - **Small-data check (`N = 14` days):** Repeat the exact same stacking pipeline on the `N = 14` day cold-start subsets (prefix with 5 seeds `0–4` + 5 random subsets `100..104` with `seed = 0`, reusing the `N = 14` raw GRU OOF/test scores) to evaluate Criterion 2 of the Decision Rule.

### 14.3 Frozen Metrics (Reported for Every Model)
Evaluated on `test` (`Jul 17 – Dec 31`, `168` days, `591` valid spikes, `103` wind-lull) using the exact existing metrics and timing code (`sandia_transfer.Scorer1Min`, `sandia_transfer.fast_bootstrap_difference`, `sandia_dl_multiseed.multiseed_bootstrap_difference`, `sandia_timing.extract_spike_timing_table`):
1. **Wind-lull (`non_irradiance`) recall** and **overall recall** at `<= 0.20 FA/day` — reported under **BOTH** the strict `val`-calibrated threshold AND the exact `test`-matched `<= 0.20 FA/day` operating point.
2. **Achieved `test` `FA/day`** under both operating modes.
3. **Alarm-to-peak median minutes (`alarm_to_peak_min`)** — median (and IQR) across detected spikes (reported both overall and for wind-lull spikes; 5-seed mean for multi-seed models).
4. **Fraction of rise still to come (`frac_rise_remaining`)** — median (and IQR) across detected spikes (reported both overall and for wind-lull spikes; 5-seed mean for multi-seed models).
5. **Paired whole-day bootstrap 95% CI vs `NASIM-GBT v1.0`** (`n = 2000`, `seed = 0`) for wind-lull recall, overall recall, and `FA/day` — reporting **two-stage day+seed 95% CI** (plus whole-day 95% CI) wherever 5 seeds apply.
6. **On-device cost estimate (explicitly labelled `[ESTIMATE]`):** parameter count, estimated flash footprint (KiB), approximate operations per inference (MACs/FLOPs or tree comparisons + transcendentals), and **ESP32-feasible (`Yes`/`No` `[ESTIMATE]`)** judged conservatively against `firmware/logger`'s measured headroom (`733 KiB` free flash, `284 KiB` free SRAM, 240 MHz Xtensa LX6 single-precision FPU at 10–60 s sampling cadence: require estimated flash `<= 256 KiB`, scratch RAM `<= 32 KiB`, inference latency `<= 50 ms`, and zero wind input at inference).

### 14.4 Frozen Decision Rule (Pre-Registered Prior to Running)
A `v2` candidate is promoted as a **positive `v2` candidate** if and only if ALL THREE conditions hold simultaneously:
1. **Strictly beats `NASIM-GBT v1.0` on wind-lull recall at matched `<= 0.20 FA/day`:** paired 95% CI for `candidate minus NASIM-GBT v1.0` wind-lull recall lies **strictly `> 0`** (using the conservative two-stage day+seed 95% CI where 5 seeds apply) at exact `test`-matched `<= 0.20 FA/day`, AND also at `val`-calibrated `<= 0.20 FA/day` while maintaining achieved `test FA/day <= 0.20`.
2. **Not worse than `NASIM-GBT v1.0` at `N = 14` days (cold-start):** on the exact `N = 14` day cold-start subsets (`1` chronological prefix + `5` random subsets `100..104`), keeps achieved `test FA/day <= 0.20` (both prefix and 5-random median) AND does not fall more than `2.0 pp` (`~2 / 103` spikes) below cold-start `NASIM-GBT` wind-lull recall on either `val`-calibrated `0.20 FA/day` (prefix & random median) or exact `test`-matched `<= 0.20 FA/day` (prefix & random median).
3. **ESP32-feasible `[ESTIMATE]` = `Yes`** under §14.3 item 6.

**Otherwise, the candidate MUST be reported as a negative result** in `docs/HYBRID_V2_SANDIA.md`, and `NASIM-GBT v1.0` remains the frozen official model without modifying thresholds, splits, or criteria.

**Numbering erratum (2026-12-06, merge of `hybrid-v2` into `main`):** the Hybrid v2 section above was frozen on branch `hybrid-v2` as §13 (with 13.1–13.4) and the Jeddah section below was frozen on branch `jeddah-transfer` as §13. Both were written independently. On merge, Hybrid v2 is renumbered §14 (14.1–14.4); its text is otherwise unchanged. Sections stay in order of freezing date (§12 and §14 on 2026-12-02, §13 on 2026-12-03); the Jeddah section keeps its number because its reports cite it.

## 13. Western Region (Jeddah) cross-site test — Added 2026-12-03

**Date frozen:** `2026-12-03` (added on branch `jeddah-transfer` from `origin/nasim-v1-freeze` commit `5aad1dd`, tag `nasim-v1.0`, **before opening `JeddahPV.xlsx`, loading any label or computing any metric**). Only the archive listing, `README.txt` and the authors' R script (column handling, time zone) were read before this commit.
**Numbering note (2026-12-03, after the primary result, instruction of the project lead):** this section was committed as §12 (commit `1ad64df`) and is renumbered to §13 because branch `dl-benchmark` carries a different §12 (the Sandia deep-learning benchmark). Only the section numbers changed; no design choice, split, metric or hypothesis was edited. The parts marked "pending" below were run later the same day, labelled "run after the primary result", and are reported in `docs/JEDDAH_TRANSFER_REPORT.md`; the text below is left as it was frozen.

**Status of this pass (instruction of the project lead, 2026-12-03):** only row B on the Jeddah TEST year, its learning curve (full retrain), CUSUM tuned on Jeddah VAL and the GRU on Jeddah are run now. Everything that needs the Sandia file stays in the design below, unchanged, and is marked **pending — Sandia file missing**: rows A and C, the cell "row B (Jeddah) → Sandia TEST", the 14-day threshold recalibration of the row A model, H2 and H3. The pending parts will be run later with the design below as it stands; nothing seen in this pass may change them.
*Factual note:* the lead reported `data/external/sandia/tmod_sample_data.nc` as not available (failed download in the checkout `C:\Users\asems\pv-project`). A file of that name (`10,627,681` bytes, the size recorded in `docs/TRANSFER_SANDIA.md`) is present in the checkout where this branch was built. It was hashed, not opened, and is not used in this pass.

### 13.0 Data
- **Jeddah:** `data/external/jeddah_kau/JeddahPV.zip` (SHA-256 `4b9d704e096ea41a46b08c403d52200ac89029008564913d24495a588a318257`), Alghamdi, Blunden, Alam, Bahaj & James, *Energies* 2025, 18(11), 2733; dataset DOI `10.5258/SOTON/D3503`; CC-BY 4.0. Sheets `met_villa1_5min` and `met_villa2_5min` of `JeddahPV.xlsx` (row 1 = names, row 2 = units, `n/a` = missing). Columns used: ambient temperature [°C], `Digital 2` [m/s] (**ASSUMED** to be wind speed), irradiance [W/m²], module temperature [°C]; 5-min rows; 2022-06-03 to 2024-06-03. Whether a 5-min value is an average or an instantaneous sample is not known.
- **Sandia:** `data/external/sandia/tmod_sample_data.nc` through the existing `analysis/sandia_ingest.py`. **pending — Sandia file missing.**
- Raw data stay under `data/external/` (already in `.gitignore`) and are never committed.
- **Site geometry [ASSUMPTION]:** the paper could not be read by machine in this session (publisher and repository pages returned HTTP 403), so the fallback is used: Jeddah `21.5° N, 39.2° E`, sea level, local time `UTC+3` (the authors' script parses the timestamps as `Asia/Riyadh`). Tilt and azimuth of the irradiance sensor are unknown; `tilt = 20°`, `azimuth = 180°` are assumed for the clear-sky index only. If the paper states other values, they are recorded in the report and nothing is re-run in this pass.

### 13.1 Common 5-min pipeline
- **Sandia (pending):** mean-resample 1-min to 5-min, right-labelled bins `(t − 5 min, t]`, a bin is valid only if ≥ 4 of its 5 minutes exist. Labels are recomputed on the 5-min series with the rule of §13.2 (no 1-min label is reused).
- **Jeddah timestamps:** taken as local time `UTC+3`. Check: on each day with a daytime irradiance maximum ≥ 600 W/m², the time of the maximum minus pvlib solar noon; the median over days must lie within ±30 min. If not, this is reported as a failed check and the analysis still runs as specified.
- **Wind check:** Pearson correlation between `Digital 2` and the 10-min change of `(Tm − Ta)` on rows with `G > 600 W/m²`. If it is not negative, the wind assumption is reported as unconfirmed. Wind is never an input of NASIM-GBT, CUSUM or the labels.
- **Cleaning (rows dropped, counts reported per rule):** `G < 0`; `Tm` outside `−10..90 °C`; `Ta` outside `0..55 °C`; flat-lined `Tm` = a run of identical values spanning ≥ 60 min (≥ 13 consecutive 5-min rows) inside the daytime window. **One addition to the prompt's list, fixed here:** `G > 2000 W/m²` is also dropped (same limit as §4 and §7.2; the dataset authors' script notes outliers in the villa 1 irradiance).
- **Quantisation:** the share of whole-degree `Tm` values is reported per villa. Labels are not smoothed.
- **Daytime window and segments:** `06:00:00 ≤ local time < 18:00:00` (`DAY_H = 12 h`, as §7.2). A usable row has finite `Tm`, `Ta`, `G`. A new segment starts at every local day and after every gap > 5 min; all detector state resets at a segment start. Observation time = usable rows × 5 min; `FA/day` = false alarms per 12 usable daytime hours.

### 13.2 Spike label (both sites, 5-min)
- **Crossing sample:** `t` with `Tm(t) − Tm(t − 10 min) ≥ 3.0 °C`, both rows in the same segment and exactly 10 min apart.
- **Event:** crossing samples whose spacing is ≤ 20 min are chained into one event. **Onset** `t_on` = first crossing sample of the chain. **Peak** `t_pk` = first maximum of `Tm` in `[t_on, t_on + 30 min]` (same segment).
- **Sun filter:** the event is valid if `cos(zenith)(t_on) ≥ 0.20`. Events with a lower sun are kept as **neutral** (as §1 and §7: an alarm inside them is neither a detection nor a false alarm). There is no "minor rise" class here: an alarm on a rise below 3.0 °C is a false alarm.
- **Rise start** `t_s` = latest minimum of `Tm` among the rows in `[t_on − 10 min, t_on − 5 min]`. `size = Tm(t_pk) − Tm(t_s)`, `duration = t_pk − t_s`.
- **Cause (definitions of `analysis/sandia_spikes.py` / `sandia_cause_size.py`, 5-min):** `f_G = (ΔG / U_eff)·(1 − exp(−duration/τ)) / size` with the frozen `U_eff = 35 W m⁻² K⁻¹`, `τ = 6.3 min`; `f_G ≤ 1/3` → `non_irradiance` (**wind-lull class**), `f_G ≥ 2/3` → `irradiance`, else `mixed`. `ΔG = mean G[t_s..t_pk] − min G[t_s − 10 min..t_s]`. **Adapted parameters (5-min grid):** the 1-min code searches the pre-rise irradiance minimum up to 1 min after the rise start; one sample is now 5 min, so that look-ahead sample is dropped. The 5-min peak-hold is replaced by the 30-min peak window above. The cause-limit sensitivity table `config.CAUSE_SENSITIVITY` is reported.

### 13.3 Splits (chronological, whole local days, no shuffling)
- Jeddah villa 1: TRAIN `2022-06-03..2023-02-28`, VAL `2023-03-01..2023-05-31`, TEST `2023-06-01..2024-06-03` (locked, evaluated once).
- Jeddah villa 2: TEST only, same TEST dates (second roof, never used for fitting or tuning).
- Sandia: the existing train / val / test date splits, at 5-min. **pending — Sandia file missing.**
- TEST metrics are also reported for the Oct–Feb subset of the Jeddah TEST year (`2023-10-01..2024-02-29`).

### 13.4 Models
- **NASIM-GBT:** the 10 v1.0 features, recomputed at 5 min, zero wind: `rise_2m, rise_5m, rise_10m, g_change_2m, g_range_10m, kc, cos_zenith, excess_per_g, cusum_d, cusum_S`. **Adaptations, fixed here:** a window shorter than one sample becomes one sample, so `rise_2m = rise_5m = Tm[k] − Tm[k−1]` (two identical columns, kept so the layout matches v1.0) and `g_change_2m` is the 1-sample relative change; `rise_10m` uses 2 samples; `g_range_10m` uses the 3 samples of the last 10 min; warm-up = 2 earlier samples in the segment. `cusum_d` / `cusum_S`: `sim.thermal.step(dt = 300 s)`, baseline `a_res = 1 − exp(−300/1800)`, `S = max(0, S + 30·(d − 0.2))`. **Faiman fit on the training data of the training site only:** `U = median of G/(Tm − Ta)` over TRAIN rows with `G ≥ 400`, 10-min `G` range ≤ 40 W/m² and `Tm − Ta > 2 °C`; the model runs with `u0 = U`, `u1 = 0` (no wind input); heat capacity and area stay at the frozen `config.py` values.
  Model limits as v1.0 (50 trees, `max_depth 4`, `num_leaves 15`, `learning_rate 0.1`, `min_child_samples 50`, deterministic, `random_state 0`), `weighting = none` (the v1.0 choice), `persist = 1` (one 5-min sample already exceeds the 2-min persistence of v1.0), silence 10 min = 2 samples. Training target: `y = 1` on the rows with `t_s < t ≤ t_s + 10 min` of a valid event; the rest of the event window and all neutral events are masked; every other usable row is `y = 0`. Small-sample guard of §10.1: `min_child_samples = 50` if there are ≥ 50 positive rows, else `max(10, n_pos // 2)`; a training set with < 10 positive rows is reported as "not trainable".
- **CUSUM (reference rule):** 5-min increment CUSUM `S = max(0, S + (Tm[k] − Tm[k−1]) − κ)`, alarm at `S ≥ h`, reset, silence 2 samples, warm-up 2 increments. Grid = §8.3 with the drift in the same physical unit: `κ = 5 × {0.02 … 0.60} °C/min` per 5-min sample (20 values) × the 23 `h` values (460 settings). Tuned on the validation split of the site it is evaluated on (Jeddah: villa 1 VAL; villa 2 uses the villa 1 setting).
- **Threshold rule:** `Tm` rise ≥ 3 °C in 10 min (equals the label; context only).
- **GRU (secondary, PC only):** raw windows of 6 samples (30 min) of `Tm, Ta, G, wind`, each channel standardised with TRAIN mean and standard deviation; `analysis/dl_models.py:CausalGRUNet` from branch `dl-benchmark`, unchanged (`hidden 32`, head 32, ≈ 5.7 k parameters); same training target as NASIM-GBT; AdamW `lr 2e-3`, `weight_decay 1e-4`, batch 512, ≤ 25 epochs, early stopping (patience 5) on the last 20 % of TRAIN days, fitted on the first 80 %; seeds `0, 1, 2`. A window with a missing value gives no score.

### 13.5 Design matrix (rows = training data, columns = test set)
| Train ↓ / Test → | Jeddah TEST (villa 1 + villa 2) | Sandia TEST |
|---|---|---|
| A. Sandia only (zero-shot to Jeddah) | report — **pending — Sandia file missing** | report — **pending — Sandia file missing** |
| B. Jeddah TRAIN only | **PRIMARY — run in this pass** | report — **pending — Sandia file missing** |
| C. Sandia + Jeddah TRAIN | report — **pending — Sandia file missing** | optional — **pending — Sandia file missing** |

**Learning curve on Jeddah:** threshold recalibration of the row A model on 14 days — **pending — Sandia file missing**. Full retrain on `30, 60, 90` days and all of TRAIN; by the instruction of 2026-12-03 a full retrain on `14` days is added in this pass. For each size, 5 random whole-day subsets of the villa 1 TRAIN days (`numpy.random.default_rng(seed).choice`, without replacement, seeds `100..104`), each with its own Faiman fit, its alarm threshold chosen on the full villa 1 VAL split, and scored on the same Jeddah TEST. CUSUM (tuned on VAL) and the GRU (all of TRAIN) do not depend on the size and are drawn as reference levels.

### 13.6 Operating point and metrics
- **Alarm threshold:** chosen on the VALIDATION split of the training site to give ≤ 0.20 false alarms/day. Rule (as §8.4, primary selector), applied to NASIM-GBT (`P_GRID_DENSE`), CUSUM (460 settings) and each GRU seed: among the settings with `VAL FA/day ≤ 0.20`, the highest VAL recall on all events; ties → highest VAL wind-lull recall → fewest VAL `FA/day` → the stricter setting. If no setting meets 0.20, the one with the lowest VAL `FA/day` is taken and this is reported. For row A on Jeddah (pending) the threshold comes from Sandia validation only; a Jeddah-VAL-calibrated version is reported in addition, clearly labelled.
- **Matching:** the first alarm with `t_s < t_alarm ≤ max(t_pk, last crossing sample) + 5 min` detects the event (one 5-min sample of grace replaces the 2-min grace of `analysis/metrics.py`); later alarms inside the same window are ignored; an alarm inside a neutral event is ignored; every other alarm is a false alarm.
- **Metrics:** event recall (all, wind-lull, by cause), false alarms/day, precision, F1, median alarm-to-peak lead time `t_pk − t_alarm` (positive = before the peak), fraction of detecting alarms after the peak.
- **Uncertainty:** day-block bootstrap, 2,000 resamples of the TEST calendar days (`seed 0`), 95 % percentile CI; paired `NASIM-GBT − CUSUM` on the same resampled days. For "villa 1 + villa 2" the two roofs of one calendar day stay together in a block.

### 13.7 Hypotheses (decided now)
- **H1 (primary):** row B NASIM beats CUSUM on Jeddah TEST wind-lull recall at ≤ 0.20 FA/day; pass only if the paired 95 % CI of the difference is > 0. If it fails, report the failure plainly. *Fixed reading:* "Jeddah TEST" = villa 1 + villa 2 pooled (the primary cell of §13.5), both detectors at their VAL-chosen ≤ 0.20 FA/day operating points; villa 1, villa 2 and the Oct–Feb subset are reported next to it, with the achieved TEST `FA/day` and its paired difference.
- **H2:** row A on Jeddah TEST (zero-shot) — descriptive, no pass/fail. **pending — Sandia file missing.**
- **H3:** row B on Sandia TEST (Saudi model in the USA) — descriptive. **pending — Sandia file missing.**
- **H4:** GRU vs NASIM-GBT on Jeddah TEST — descriptive, secondary (mean and range over the 3 seeds; paired CI for seed 0).
- No test-set result may change any choice above. The Jeddah TEST is evaluated once, at the end: the fit step (`analysis/jeddah_transfer.py fit`) reads only rows up to `2023-05-31` of villa 1 and freezes every model, setting and threshold to disk; the test step loads those files, scores TEST once and writes a marker file, and refuses to run again without an explicit override.
