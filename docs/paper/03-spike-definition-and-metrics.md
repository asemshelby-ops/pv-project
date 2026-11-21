# Thermal spike: definition, cause labels and detection metrics

Status: definition for the paper, 2026-11-11. It replaces the labelling used by the
synthetic pipeline until now (labels taken from the simulator's hidden wind; irradiance
rises scored as false alarms). Basis: supervisor, 2026-11-10 — a temperature rise after
the sun returns **is** a spike; the cause is recorded as a separate field.

Numbers marked `[ASSUMPTION]` are fixed here before any real data is seen. They are
re-examined once, on the first two weeks of data, and then frozen for the paper. A
sensitivity table shows how the results move when each one changes.

## 1. Two roles that must stay separate

| | Reference labelling (the "truth") | Detectors (what is evaluated) |
|---|---|---|
| When | offline, after the day ends | online, on the ESP32, sample by sample |
| Sees | the whole day, past and future | only the current and earlier samples |
| Smoothing | centred (uses future samples) | causal (3-sample median of past samples) |
| Output | events: onset, peak, size, cause | alarm times |

This answers the obvious objection: "if a spike is defined as a 3 °C rise, a 3 °C
threshold detects it perfectly". The reference knows the event only in hindsight. A
causal threshold rule fires at the moment the rise **reaches** 3 °C, never earlier. The
research question is therefore about **how early and how reliably** a detector fires
while the rise is still developing, and how many false alarms that costs.

## 2. Reference definition of a spike

Signal: `T_module(t)` = mean of the calibrated back-sheet sensors (at least 4 of 5 valid),
on the 10 s grid, in local time (Asia/Riyadh).

1. Smooth offline: centred 3-sample median, then centred 7-sample (1 min) mean → `T_s`.
2. Rise over a trailing window: `R(t) = T_s(t) − min T_s(u)` for `u` in `[t − W, t]`,
   with **W = 10 min**.
3. A spike exists when `R(t) ≥ θ`, with **θ = 3.0 °C**.
   - `t_θ`: first time `R ≥ θ` ("threshold-crossing time").
   - `t_on` (onset): the latest time in `[t_θ − W, t_θ]` at which `T_s` is at its minimum.
   - `t_pk` (peak): the first local maximum of `T_s` after `t_θ` that is not exceeded
     during the following 5 min `[ASSUMPTION]`.
   - Size `A = T_s(t_pk) − T_s(t_on)`; duration `t_pk − t_on`; maximum rate = largest
     2-min slope inside the event, in °C/min.
4. The search for the next event starts at `t_pk`.
5. A **minor rise** is the same construction with `2.0 °C ≤ max R < 3.0 °C`
   `[ASSUMPTION]`. It is counted and reported, and it is neutral in detector scoring.

Why these values:
- θ = 3 °C: the supervisor's "about 3–4 °C" `[SUPERVISOR]`, lower end.
- W = 10 min: about 1.6 thermal time constants (τ ≈ 6.3 min, Herteleer et al. 2023, as
  recorded in CLAUDE.md); a step change shows ≈ 80 % of its final effect within W.
- 3 °C in 10 min is three times the normal heating rate of ≈ 0.1 °C/min (Moharram et al.
  2013, as recorded in CLAUDE.md).

Check on real data before freezing θ `[REC]`: on clear periods with no event and no
intervention, the 99.9th percentile of `R(t)` must be below θ. If the morning warm-up
alone reaches θ, the paper says so and restricts the analysis window instead of quietly
raising θ.

**Valid periods.** An event is kept when all of these hold: onset inside the logged day
window (06:00–18:00 local); sun elevation above ≈ 11.5° (`cos(zenith) ≥ 0.2`)
`[ASSUMPTION]`; no data gap longer than 30 s between `t_on − W` and `t_pk`; not inside an
excluded window (§4).

## 3. Cause label

Without an anemometer, wind cannot be observed. The honest label set is therefore
**irradiance-driven or not**, plus what the log sheet tells us.

For each event:
- `G_pre` = lowest 1-min mean of G in `[t_on − 10 min, t_on + 1 min]`.
- `G_ev` = mean G over `[t_on, t_pk]`; `ΔG = G_ev − G_pre`.
- Rise that this irradiance step explains, first-order thermal model:
  `ΔT_G = (ΔG / U_eff) · (1 − exp(−(t_pk − t_on) / τ))`.
  `U_eff` and `τ` are fitted once on this campaign's event-free clear-sky data (constant
  U, because wind is not measured). Starting values until then: `U_eff = 35 W/(m²·K)`
  `[EST]` (Faiman pvlib defaults at 1.5 m/s) and `τ = 6.3 min` `[LIT]`.
- Explained fraction `f_G = ΔT_G / A`.

| `cause` | Rule | Meaning |
|---|---|---|
| `irradiance` | `f_G ≥ 2/3` | sun returning after cloud, haze or dust; shade removed |
| `non_irradiance` | `f_G ≤ 1/3` | wind lull, warm-air step or anything else not seen by the pyranometer |
| `mixed` | between | both contribute |

The thresholds 1/3 and 2/3 are `[ASSUMPTION]`. Also stored per event, as numbers and not
as labels: `ΔG`, `f_G`, and the change of air temperature over the event `ΔT_air`.

Second field, `origin`, from the day's log sheet and `/markers.csv`:

| `origin` | Source | Use |
|---|---|---|
| `natural` | no log-sheet entry within the event | frequency statistics and detection |
| `ctl_mesh` | rise after the shade mesh is removed | detection; known irradiance cause |
| `ctl_windbreak` | rise while the windbreak is up | detection; known non-irradiance cause |
| `negative_control` | shade < 1 min, hand wave | must produce no event and no alarm |

**Check of the rule itself.** Controlled events have a known cause. The automatic `cause`
rule is run on them blind, and the paper reports the agreement (a 2 × 3 table). This is
the only validation of the cause labels that is possible without an anemometer.

## 4. Excluded windows

Alarms and rises inside these windows are ignored (neutral), and the windows are removed
from the observation time used for rates:
- 30 min after a logged cleaning `[ASSUMPTION]` (water cools the glass; the re-heating is
  not a spike of interest);
- γ runs (`02-gamma-from-iv.md`): from the shading until 30 min after uncovering;
- logged maintenance, and any period with a missing sensor.

Implemented 2026-11-12 (`analysis/metrics.py`, `observation_hours`): the valid
observation time of a day is the number of rows the detector received that lie outside
every excluded window, times 10 s. A row the detector skipped (missing input, missing
time, or absent from the file) is not counted. Low-sun periods stay in: an alarm there
that matches nothing is a false alarm.

## 5. Spike statistics reported (characterisation)

All for `natural` events, split by `cause`; controlled events in a separate table.
- Observation time: valid daytime hours and number of days.
- Events per day and per 100 valid daytime hours, with a 95 % interval (Poisson, or
  bootstrap by day).
- Distributions of size A, duration, maximum rate, time of day.
- Power cost per event: `γ · ΔT_cell` (uncertainty budget §7) and the summed cost per day.
- Minor rises: the same counts, to show what the 3 °C threshold leaves out.

Wording rule: these numbers describe **this module, this site, these dates**. They are
not "the frequency in Makkah's climate"; the paper says which months were covered.

## 6. Detection metrics

A detector produces alarm times. After an alarm it is silent for 10 min (unchanged).

**Matching.** An alarm is matched to a spike when it falls in `[t_on, t_pk + 2 min]`
`[ASSUMPTION: grace of 2 min]`.
- First matched alarm of a spike → **TP**. Further alarms in the same spike are ignored.
- Spike with no matched alarm → **FN**.
- Alarm outside every spike, minor rise and excluded window → **FP**.
- Alarm inside a minor rise → neutral, counted separately ("alarms on minor rises").

**Metrics.**

| Metric | Definition |
|---|---|
| Recall | `TP / (TP + FN)`; overall and per cause |
| Precision | `TP / (TP + FP)` |
| F1 | harmonic mean of the two |
| F1 per cause c | recall from the spikes of cause c; precision `TP_c / (TP_c + FP)` with **all** false alarms, because a false alarm has no cause. Stated in the table caption |
| False alarms per day | `FP / (valid hours / 12)`: per 12 valid daytime hours, the length of the day window, so a day that lost 40 min to cleaning counts as 0.94 day. Also per 100 valid daytime hours (`FA_per_100h`) |
| Detection delay | `t_alarm − t_on`: median, interquartile range, 90th percentile |
| Lead over hindsight threshold | `t_θ − t_alarm`: positive = the alarm came before the rise reached 3 °C |
| Rise remaining at the alarm | `(T_s(t_pk) − T_s(t_alarm)) / A`: the share of the spike still to come |
| Chance recall | recall of alarms placed at random at the detector's own alarm rate; shows the result is above chance |

**Uncertainty of the metrics.** Bootstrap over whole days (2000 resamples), 95 %
percentile intervals. Differences between detectors (F1, median delay) are computed on
the same resampled days (paired) and reported with their intervals. A difference whose
interval contains zero is reported as "no detectable difference".

**Comparison at equal false-alarm budgets** (added 2026-11-12, reviewer point R2). A
detector set to alarm readily is early by construction, so the delay at the F1-tuned
settings is not enough. For each budget in `config.MATCH_FA_PER_DAY` (0.05, 0.1, 0.2,
0.5 per day `[ASSUMPTION]`) each detector gets the setting with the shortest median delay
on the validation days among those with validation false alarms ≤ budget and validation
recall ≥ 0.9 (`MATCH_MIN_RECALL` `[ASSUMPTION]`: without a floor, a detector could look
fast by finding only the easy spikes). That setting is scored on the test days; the
realised test rate is reported next to the budget, since it need not equal it. Output:
`table8_matched_false_alarms`, and `fig6_delay_vs_false_alarms` for every setting.

**Data split.** Chronological, by whole local days: 60 % train, 20 % validation, 20 %
test. Controlled-test days are spread over the three parts by the test schedule. Every
tunable value is chosen on validation days only; the test days are scored once.

**Minimum data** (PROJECT_STATE §3): ≥ 50 spikes for training and ≥ 20 held out. With
fewer, the threshold and CUSUM results are the primary result and NASIM is exploratory.

## 7. Detectors under this definition `[REC]` — implemented in the analysis stage

| | Old | New |
|---|---|---|
| (a) Threshold | rise ≥ 2.5 °C in 10 min **and** irradiance steady within 5 % | rise ≥ θ_a in 10 min; **no irradiance gate**; θ_a tuned on validation |
| (b) CUSUM | on the residual of a thermal model driven by G and T_air | on the temperature increment: `S = max(0, S + (T_k − T_{k−1}) − κ)`, alarm at `S ≥ h`. The residual version explains irradiance rises away by design, so it would miss half of the new definition. It stays as a NASIM feature |
| (c) NASIM-GBT | irradiance rises = hard negatives | positives = first 10 min of every spike, any cause; `mixed` events are scored, not excluded |
| (d) Irradiance step | — | added 2026-11-12 (reviewer point R3): alarm when irradiance has risen by a fraction ≥ x within 2 min (`g_change_2m`, the same quantity NASIM gets as a feature); x tuned on validation. It never sees temperature. Purpose: if this one-line rule is as early as NASIM on irradiance-driven spikes, NASIM is justified only by the other spikes |

## 8. On-device agreement (ESP32 parity)

The logger writes `p` and `alarm` for every row; `alarm` carries one bit per on-board
detector (1 NASIM-GBT, 2 threshold rule, 4 CUSUM; `07` §7). The same rows are replayed
offline through the Python detectors. Reported, per detector: number of rows compared, alarm mismatches, largest
`|Δp|`, and the number and total length of detector blackouts (rows where the logger gave
no `p` during the day window).

## 9. Fields of the event table (`events.csv`)

`event_id, date_local, t_on, t_theta, t_pk, size_C, duration_s, max_rate_C_per_min,
G_pre, G_ev, dG, f_G, dT_air, cause, origin, marker_ids, valid, note` — times in UTC,
ISO 8601; `date_local` is the Asia/Riyadh date used for the day split.

## 10. Pre-registered acceptance criteria for the detector claim

Written 2026-11-12, **before any field data exists**, and after the synthetic checks of
`11` §3a–§3c (so the synthetic results were known; the field results were not). The same
text is in the paper's Evaluation section. The numbers below are `[ASSUMPTION]`s proposed
on that date. **Approved provisionally by Asim on 2026-11-12** (budget 0.2 per day,
recall ≥ 0.90, ≥ 50 % of the rise remaining); the supervisor confirms or changes them
**before the first field day**. In the code they are the `PREREG_*` constants of
`config.py`. From the first field day on they are frozen: any change is listed in the paper as
a deviation, with its reason.

**Place of this claim in the paper.** The primary contribution is the field
characterisation of spikes (§5). The detector result is secondary and is reported
whichever way it comes out.

**The claim (decided by Asim, 2026-11-12).** NASIM-GBT is the main detector. The claim is
that *one* detector combines an early alarm, high recall and almost no false alarms. It
is **not** claimed to be the earliest detector, and **no lead over CUSUM is claimed**.

**How it is tested.** On the test days only, at the **primary budget of 0.2 false alarms
per day**, every detector at the setting chosen on the validation days by the
matched-budget procedure of §6. The budgets 0.05, 0.1 and 0.5 are reported as secondary
and do not change the verdict.

**Precondition.** At least 20 valid spikes on the test days, of which at least 8 are not
irradiance-driven (`non_irradiance` or `mixed`), and the ≥ 50 training spikes of §6. If
not met, the claim is not tested.

| | Condition on the test days | Why this value |
|---|---|---|
| C1 false alarms | NASIM's false alarms ≤ 0.2 per day (per 12 valid hours) | the budget itself: about one false alarm a week |
| C2 recall | NASIM's recall ≥ 0.90 | the same floor the setting had to meet on the validation days |
| C3 early alarm | (a) median lead over the 3 °C crossing > 0; (b) median share of the rise remaining at the alarm ≥ 50 %; (c) NASIM minus threshold rule, paired difference in median delay: 95 % interval entirely below 0 | (a), (b): "early" means before the hindsight definition is met and with most of the rise still ahead; (c): earlier than the rule that defines the spike |

- **The claim holds** if C1, C2 and C3 are all met.
- **It is distinctive** if, in addition, no baseline (threshold, CUSUM, irradiance step)
  at its own setting for the same budget *matches* it. A baseline matches when it meets
  C1 and C2 and its median delay is not detectably longer than NASIM's (paired 95 %
  interval of NASIM minus baseline includes zero or lies above it). With few events the
  intervals are wide, so a baseline matches easily: the test is deliberately hard on
  NASIM.

**Wording, fixed now.** The paper uses exactly one of these, and no stronger sentence:

| Outcome | Sentence |
|---|---|
| holds and distinctive | "At 0.2 false alarms per day the tree model was the only one of the four detectors that met all three conditions set in advance." |
| holds, not distinctive | "The tree model met the three conditions set in advance, and so did [baseline]; for this module the simpler detector is sufficient." |
| does not hold | "The tree model did not meet the conditions set in advance ([which]); [the baseline that met most of them] is the better choice here." |
| precondition not met | "The number of spikes was too small to test the claim." The threshold and CUSUM results are then the detection result and NASIM is exploratory (§6). |

**Always reported, whatever the outcome:** for each baseline, NASIM minus baseline in
median delay and in recall with 95 % intervals; the realised test false-alarm rate next
to the budget; the per-cause table. For CUSUM the delay difference is reported as a
number with its interval and is never described as a lead.

**Not allowed:** choosing the budget, the recall floor or the 50 % after seeing field
results; replacing the test days; dropping a baseline; reporting only the budget at which
NASIM looks best.

**Check that the criteria can be met and can be failed (synthetic, `11` §3a).** At the
primary budget NASIM (p ≥ 0.95): 0.07 false alarms per day, recall 1.00, lead +3.8 min,
92 % of the rise remaining, delay difference to the threshold rule −4.1 min (−5.2 to
−2.9) → holds. Baselines: the threshold rule meets C1 and C2 but is detectably later
(the interval above) → no match. CUSUM is as early as NASIM (difference −0.1 min, −1.0
to +0.8) but its recall is 0.87, below C2 → no match, **by a margin of three spikes in
85**. The irradiance step has no qualifying setting. Synthetic outcome: "holds and
distinctive", narrowly. That narrowness is the reason no claim is made over CUSUM, and
the synthetic set must not be used to adjust these numbers.

**The pipeline prints the verdict** (done 2026-11-12, `analysis/verdict.py`): in
`summary.md`, section "Verdict on the detector claim", and in `verdict.json` — the
precondition, PASS or FAIL for C1, C2, C3a, C3b and C3c with the number behind each,
for every baseline whether it matches (with NASIM minus baseline in delay and in recall,
both with 95 % intervals), the outcome, and the one sentence the paper may use. The code
reads the matched-budget table and the limits in `config.py`; it has no setting of its
own.

**Planning the campaign length** (`analysis/campaign_days.py`). The precondition counts
only test days, a fifth of the campaign. The script takes the spike rate of the pilot
days (a pipeline result folder, or typed counts) and prints the campaign length at which
the three counts (≥ 20 test spikes, ≥ 8 of them not irradiance-driven, ≥ 50 training
spikes) are reached: as expected values, with 80 % chance, and with the lower 95 % ends
of the pilot rates. It assumes a constant Poisson rate `[ASSUMPTION]`; weather runs and
the season make the real scatter larger. Controlled-test spikes are left out of the rate:
they can be scheduled to fill a shortfall but are reported separately. Run it after the
first pilot week and again as days accumulate:

```bash
.venv/Scripts/python -m analysis.campaign_days --results <pilot result folder>
.venv/Scripts/python -m analysis.campaign_days --days 7 --spikes 12 --non-irradiance 4
```

## 11. `[PROPOSAL]` Controlled non-irradiance spikes with the load (for the supervisor)

Status: a proposal written 2026-11-12, **not decided and not implemented**. It was written for
the PWM measurement load, which was dropped on 2026-11-21 (fixed ≈ 3 Ω resistor, no GPIO).
With the fixed resistor the same open-circuit rise can only be made by pulling the fuse by
hand (`firmware/BRINGUP.md` §12, step 6), with a marker press. It changes nothing in §10.

**Why.** The precondition of §10 needs at least 8 test spikes that are not
irradiance-driven. If natural ones are rare (`analysis/campaign_days.py` on the pilot
days will say), the only controlled source so far is the windbreak (§3), which is manual
and depends on there being wind to block.

**Idea.** While the load holds the module at its maximum-power point, part of the
absorbed sunlight leaves as electrical power. Switch the load off (open circuit) and that
power stays in the module as heat. Irradiance does not change, so the rise that follows
has no irradiance step: by the rule of §3 it is labelled `non_irradiance`.

**Expected rise `[EST]`.** Heat balance per unit area, steady state:
`ΔT_ss = (P_el / A) / h`, and after t minutes `ΔT(t) = ΔT_ss · (1 − e^(−t/τ))`.

| Quantity | Value | Basis |
|---|---|---|
| Module area A | 0.648 m² | listing: 1200 × 540 mm |
| Electrical power removed, P_el | 80 W, range 70–90 W | `[EST]` 100 W module at ≈ 900 W/m² and hot; **not measured**, γ of this module is unknown. P_el / A ≈ 123 W/m² |
| Time constant τ | 6.3 min | `[LIT]` Herteleer et al. 2023, fixed-mount systems; not this module |
| Heat-loss coefficient, lower estimate h₁ | 25 + 6.84·v W/(m² K) | `[ASSUMPTION]` Faiman coefficients with pvlib defaults, used directly |
| Heat-loss coefficient, corrected h₂ | (τα − η) · (25 + 6.84·v) | `[ASSUMPTION]` Faiman's coefficients are fitted to *incident* irradiance for a module at its operating point, so the loss per watt of heat is smaller by (τα − η); τα = 0.9 `[ASSUMPTION]`, η = P_el / (G·A) ≈ 0.14 |
| Wind v | 1–3 m/s | `[ASSUMPTION]`; not measured (no anemometer) |
| Open-circuit time | 10 min | `[PROPOSAL]`: the window of the spike definition (§2) |

Rise after 10 min at open circuit (79.6 % of the steady-state rise), for P_el = 80 W:

| Wind, m/s | with h₁ | with h₂ |
|---|---|---|
| 1.0 | 3.1 °C | 4.0 °C |
| 1.5 | 2.8 °C | 3.7 °C |
| 2.0 | 2.5 °C | 3.3 °C |
| 3.0 | 2.2 °C | 2.8 °C |

Over the whole range of the assumptions (P_el 70–90 W, wind 1–3 m/s, both h): **about
1.9 to 4.7 °C in 10 min**. Steady state would be 2.4 to 5.9 °C, but a rise that takes
longer than 10 min does not meet the definition.

**What this means.** The expected rise sits **around the 3 °C threshold, not clearly above
it**. In light wind and strong sun it should give a spike; in a breeze it gives a minor
rise (2–3 °C), which is neutral in the scoring and does not count towards the
precondition. So this method cannot be relied on to deliver the 8 events; it has to be
tried first. The estimate also ignores that at open circuit the cell-to-back-sheet
temperature difference changes slightly, and that heating by a stronger sun at the same
moment would add to it.

**Proposed procedure, if the supervisor agrees.**
1. One trial first, on a clear day near solar noon, G ≥ 850 W/m² and steady (so that the
   irradiance step is near zero): hold at the MPP for ≥ 30 min, open circuit for 10 min,
   back to hold. Measure the rise. If it is below 3 °C in light wind, drop the method.
2. If it works: at most a few trials per day, ≥ 30 min apart, on days spread over the
   training, validation and test parts, with untouched periods in between as negative
   controls.
3. Each trial is logged: a marker press and a log-sheet line (`load off` / `load on`),
   and `load_mode` in the CSV shows `off`. The rise gets `origin = ctl_load`.

**What it costs.** No maximum-power data and no I-V sweeps during the 10 min and until
the module has cooled again (≈ 20–30 min `[EST]`); those periods must be kept out of the
energy totals and away from γ runs. The fall after reconnecting is a controlled cooling
step, not a spike.

**Limits to state in the paper.** A load-off rise is not a natural event: it is reported
with the controlled events, separately from natural spikes, like the mesh and windbreak
tests. It tests the detectors on a rise with no irradiance step and no change in air
temperature; a wind lull looks similar in the back-sheet signal but is not the same
physical cause.

**Open questions for the supervisor (none of them changes §10).**
- Whether to run this at all, given the marginal expected size.
- §10 counts "valid spikes" on the test days and does not say whether controlled ones
  count towards the 20 and the 8. That must be settled before the first field day, with
  the other §10 numbers, and written there; this section does not settle it.
- Needs before a trial: the load and its firmware (`07`), a `load off` / `load on` event
  pair and the `ctl_load` origin in `analysis/ingest.py` and `analysis/events.py` (a
  small change, not made), and γ from the first sweeps to replace the assumed P_el.
