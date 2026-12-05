Read docs/STATUS.md first; it overrides older text in this repo.

# PV Thermal-Spike Cooling Control — Project Context

Graduation project, Mechatronics, Umm Al-Qura University (Makkah).
Title (sent by the supervisor, 2026-09-30):
  AI-Driven Smart Cooling for PV Panels Based on Real-Time Thermal Spike and
  Sudden Degradation Detection
Team: 5 — 3 Mechatronics (Asim, lead) + 2 Mechanical. Most of the software work falls
on Asim; keep tasks for teammates small, dated and with one defined output.
Supervisor: د. عبدالإله الحمياني. Lab access and purchase review: د. عبدالمجيد.

Last synced: 2026-11-10; edited in the repo 2026-11-21 (pump; load = fixed resistor; gamma) — sync the Project copy.
Full status, reasons and sources: ./PROJECT_STATE.md

## CURRENT PHASE — 2026-11-10 (overrides anything below that conflicts)
> **OUTDATED: resistor mode dropped 2026-11-22 (MAIN).** Daily mode (PWM charge controller + 12 V 9 Ah AGM battery + 12 V lamp, `LOAD C`) is the ONLY mode, spray days included; the fixed ≈ 3 Ω resistor mode (`LOAD R`, `BRINGUP` §12) is dropped and power gain is γ-based everywhere. See `docs/STATUS.md` §2 and §12.

- Priority: one published research paper, narrow and simple: characterize thermal
  spikes on our module in Makkah's hot-dry climate (frequency, size, cause, power
  cost via gamma) and detect them in real time on the ESP32 (NASIM vs threshold vs
  CUSUM), PLUS flow-rate control: pump PWM duty and burst duration vs net energy
  (cooling gain minus pump energy). Plan: (1) bucket test, flow and pump power at
  30/50/70/100 % duty; (2) flow steps on the module, temperature drop vs duty;
  (3) the duty with the highest net gain (firmware/BRINGUP.md section 13). Expansion (diagnose-before-spray, reference panel,
  SCADA) only after the paper.
- Cooling and the pump are NOT deferred (supervisor, 2026-11-14, reported by Asim
  2026-11-21): cooling is allowed in the paper. The second INA226 stays on the pump.
  ENABLE_PUMP stays 0 in the firmware only until the pump is bought and the bucket test
  has replaced the assumed protection thresholds. Still deferred: anemometer
  (HAS_ANEMOMETER 0, wind = NaN).
- LOAD (2026-11-21 late, supervisor; replaces the "fixed resistor only" note of the same day):
  DAILY = PWM charge controller + 12 V 9 Ah AGM battery + 12 V lamp (always on, >= 1.5 m
  from the module); the battery feeds the logger (5 V buck) and later the pump. Wiring order
  battery -> module -> lamp; panel INA226 on the module's + wire between module and
  controller; battery fuse next to the battery; module minus NOT tied to battery minus
  (firmware/BRINGUP.md section 15). SPRAY-TEST DAYS ONLY (pending his OK): the module's MC4
  moves to the fixed ~3 ohm resistor (two 1.5 ohm 100 W in series on an aluminium plate,
  shade, >= 1.5 m, downwind; BRINGUP section 12). The logger is told with LOAD C / LOAD R
  (kept in NVS) and writes load_mode = controller / resistor on every row; bat_V (CSV v3)
  is the battery voltage from the pump/battery INA226 (PaHub port 1); the analysis flags
  charge_limited rows (battery full: the controller cuts the module's current and the
  module heats). Logged power is NOT P_mp with either load and gives no gamma.
  Still cancelled: the PWM measurement load (code removed), LAMP_RELAY, a third INA226.
  GPIO33 and 14 are reserved for Stage 2 (held LOW at boot). Spray: a capped hose with
  drilled holes along the module's top edge (misting-nozzle kit rejected).
- GAMMA (2026-11-21): literature value for mono c-Si with a stated range (0.30-0.45 %/degC
  abs., Kaldellis et al. 2014, abstract level; central -0.40 assumed) and a sensitivity
  analysis over -0.30..-0.50 %/degC in the paper (config.GAMMA_LIT, GAMMA_LIT_RANGE; the
  pipeline gives every power cost at the central value and both bounds). The supervisor
  declined the I-V tracer loan (2026-11-21), so there is no measured gamma. Method C is a
  note only (docs/paper/02 section 9).
- Text below that still mentions the PWM load, sweeps or option C is history only.
- Spike definition (supervisor): the rise when the sun returns after a cloud COUNTS.
  Do not require stable irradiance; label the cause (irradiance step vs. other).
- PWM (pump only): 20 kHz, 11 bit (20 kHz x 2^11 = 40.96 MHz <= 80 MHz APB).
- Timestamps: RTC and logs in UTC; NASIM adds +3 h internally. Run set_rtc.py first.
- Logger robustness + CSV v2 (2026-11-21, branch logger-robustness, NOT run on the board):
  a failed read empties only its own fields, is retried at the next row, counted per
  sensor and reported once (/events.csv). T1..T7 are read by ROM from T_ROM (7 rows, to
  fill in logger.ino) and never by bus-scan order. 20 columns appended after status (T6,
  T7, pyr_mV, sens_fail, f_* counters, ring_rows, ring_dropped, cycle_ms); every block of
  rows starts with "# nasim-logger-csv v2". Row logic: PvDaq/src/pv_log_logic.c, tested on
  the PC with fake drivers. Card missing or failing: rows, events and markers wait in a
  LittleFS ring on the ESP32's flash (4096 lines, oldest given up and counted when full)
  and reach the card later in order, each once (pv_store_logic.c); the card is never
  formatted. Task watchdog on the loop task in every build (30 s);
  every boot logs its reset reason as a "boot" event. Audit, on-board test (section 9),
  "Needs board" (section 10): docs/paper/13.
- The supervisor lends a commercial data logger: reference for validating the ESP32
  DAQ (temps, V, I, PYR20 analog); align with /markers.csv button presses.
- Stand: workshop-built mild-steel stand (drawings PS-01..03), tilt 20 deg, facing
  true south; PYR20 on a bracket coplanar with the module.
(copy of the claude.ai Project file; if they differ, the Project copy wins). The Excel
BOM is authoritative for part numbers, quantities and prices. Team explainer page
(Arabic, interactive, includes a 3D simulation of the rig):
https://claude.ai/artifact/H2WhpioJVv6wuYGeHgnJP6

## Supervisor direction
> **OUTDATED: resistor mode dropped 2026-11-22 (MAIN).** The 2026-11-03 fixed ≈ 3 Ω resistor note below is superseded by daily mode ONLY (PWM charge controller + 12 V 9 Ah AGM battery + lamp; `docs/STATUS.md` §2 & §12).

2026-09-30 (voice note):
- The goal is CONTROL: "can we control using AI" — based on temperature degradation.
- One panel is enough: temperature, power and irradiance data -> estimate the
  degradation -> control.
- Control idea: when panel temperature jumps about 3-4 degC within a short period
  instead of rising gradually, pump based on that jump, "optimization-like".
- The model runs ON the ESP32 (TinyML); collect data first.
2026-10-11 (meeting): buy a module; cooling is PHYSICAL, water on the front surface.
2026-11-03 (voice notes):
- No battery and no MPPT/charge controller: connect the module to a DC load matched to
  its power, cheap, and it must not heat or cool the module. = the fixed ~3 ohm
  resistor (decision 2026-11-21, above).
- Check how the ESP32 talks to the INA226 units over I2C ("an I2C converter is needed").
- Pump: the fixed-speed misting pump shown to him is rejected; he wants variable speed
  from a cheap pump via an easy method (= PWM on a brushed DC pump, see Cooling).
- Three current tasks: (1) build the models — train now on synthetic data, retrain on
  real data later; (2) deploy them on the controller; (3) water delivery and flow
  variation at the lowest cost.

## Working interpretation — PENDING the supervisor's confirmation

Treat this as the team's interpretation, never as the supervisor's words.
- Degradation = reversible, temperature-induced power loss (gone when the module cools).
- Thermal spike = a rise of about 3-4 degC within minutes; threshold and window are
  tuned from our own data (Phase 1).
- AI role = detect the spike in real time on the ESP32; the net-power rule decides
  whether and how long to pump; benchmarked against simple rules.
- Success = detection quality vs the baselines (precision/recall, detection delay,
  false alarms per day), temperature response after a trigger, and net energy.
Net power P_net = P_PV - P_pump is NOT the research question; it is the controller's
decision rule and a key metric.

## Key physics [EST] (illustrative gamma ~ -0.4 %/degC, NOT this module's value)

- A 3-4 degC spike costs only ~1.2-1.6 % of power (~1.3 W on the 100 W module at ~90 W),
  about the size of irradiance-driven swings. The temperature-induced loss CANNOT be
  read from raw power; compute it from irradiance-normalized, MPP-true power.
- Recovered power ~0.36 W per degC of cooling actually achieved (90 W, -0.4 %/degC).
- Thermal time constant ~6.3 +/- 1 min for fixed-mount PV (Herteleer et al., Solar
  Energy 2023) -> 5-10 min detection window, >= 30 samples per event at 10 s.
  Normal heating ~0.1 degC/min (Moharram et al. 2013).
- Faiman model, pvlib defaults u0 = 25, u1 = 6.84 W/(m2 K): T = Ta + G / (u0 + u1*v).
  Wind 2 -> 1 m/s at 900 W/m2: ~5 degC steady rise (~3 degC in 6 min, ~4 in 10 min).
- Heat capacity ~ tau*U*A ~ 8.7 kJ/K (A ~ 0.65 m2). Spray at 2 L/min with the water
  warming 5 degC (no evaporation) removes ~0.70 kW: ~2 L/min cools 10 degC in ~2 min.
- Pump break-even [EST, 2026-11-03]: energy recovered per second of pumping
  ~ k*q/(A*U) ~ 10 J at 2 m/s wind and ~12 J at 1 m/s (k = 0.36 W/degC, q = 0.70 kW),
  independent of heat capacity and burst length. Under the no-evaporation assumption a
  pump drawing more than ~10 W cannot pay back; spray pumps are typically ~17-33 W
  electrical at 2 L/min and 2 bar. The energy case therefore rests on measured spray
  cooling WITH evaporation and on running the pump at the lowest useful PWM duty.
- In the team simulation the 45/35 degC fixed threshold with a small pump nets far more
  energy than spike-triggered control (it cools most of the time). Frame the thesis as
  real-time detection + event-triggered control + operating envelope, not "saves more
  energy than a fixed threshold".
- After each burst the module re-heats by about the amount cooled: the detector must not
  count its own re-heating as a spike (subtract the controller's own cooling effect with
  the thermal model, or blank the detector after bursts).

## Hardware
> **OUTDATED: resistor mode dropped 2026-11-22 (MAIN).** References below to wiring the panel INA226 to a fixed resistor and buying two 1.5 Ω 100 W load resistors are obsolete; wire the panel INA226 between module + and the PWM charge controller PV + terminal (`docs/STATUS.md` §2, `firmware/BRINGUP.md` §15).

PV module (BOUGHT, 2026-11): BANINUAN 100 W monocrystalline, 12 V class. Seller listing
(not a full datasheet): Pmax 100 W, Vmp 18 V, Imp 5.55 A, Voc 21.5 V, Isc 5.88 A,
1200 x 540 x 30 mm, 4 kg, max series fuse 10 A. Read the module label to confirm.
NO 30 W module exists (correction 2026-11-04; older notes saying one was bought were
wrong). Tilt ~21 deg (near Makkah latitude), facing the sun.
CRITICAL: temperature coefficients, NOCT and cell count are UNKNOWN. gamma comes from the
literature with a range (2026-11-21; the I-V tracer loan was declined). Never
invent datasheet values or present a literature gamma as ours; if a calculation needs them, say so.

Bought or ordered (orders 18-20 Oct, ~643 SAR):
- M5Stack Unit INA226-10A x2 (panel + pump channels): 5 mOhm shunt, +/-10 A, bus
  0-30 V, isolated, 5 V on the HY2.0-4P port, FIXED I2C address 0x41 -> both units go
  through the M5Stack PaHub V2.1 (PCA9548AP, 6 channels, default address 0x70), one unit
  per channel. Measure the idle SDA/SCL voltage before wiring to the ESP32; add a
  3.3 V <-> 5 V level shifter if it is near 5 V (likely the supervisor's "I2C
  converter"). Panel unit in series between the fuse and the fixed resistor: current
  <= Isc ~5.9 A, inside its +/-10 A.
- DS18B20 waterproof x10 (likely clones): read each ROM (authentic pattern
  28-xx-xx-xx-xx-00-00-xx) and cross-calibrate all in one water bath before mounting.
  Five on the back sheet behind cell centres (thermal paste, aluminium tape, insulating
  cover); spares for water/tank/heatsink. The pull-up ordered was 4.7 OHM by mistake —
  buy 4.7 kOhm locally.
- DS3231 + AT24C32 RTC (this board charges its cell -> use an LIR2032); sync to NTP.
- PYR20 pyranometer, dual output (RS485 Modbus RTU + 0-2 V), mounted IN THE PLANE of the
  panel, out of the spray. 400-1100 nm silicon sensor, accuracy 5 %, resolution
  1 W/m2. Modbus defaults per datasheet: address 1, 9600 8N1, register 0x0000 =
  irradiance (UINT16); verify the scaling on a clear day. Use changes within a window.
- MAX3485 RS485 module; 5 V 3 A buck; shielded 3-core and silicone cable; blade fuses.
- Listed as bought but not seen in the order screenshots — confirm: BME280, microSD
  module, terminal blocks.
Still missing: 12 V mains adapter (size it for pump + electronics, ~5 A [EST]), ESP32
(if none), load: two 1.5 ohm 100 W aluminium-housed resistors + aluminium plate, MC4 cable,
enclosure, radiation shield for the BME280, 4.7 kOhm pull-up, pump MOSFET driver,
nozzles, pump (+ one spare), tubing, gutter, tank, inline filter.
Anemometer: pending supervisor approval, priority raised (wind lulls = likely spike
driver). Starting threshold well below 1 m/s, 0.1 m/s resolution, beside the module at
module height.
Controller: ESP32 (Arduino framework). Raspberry Pi: optional (logging/dashboard).

## Cooling — front-surface SPRAY (Decision 2026-11-04, Asim)

- Spray adopted over the water film. Nozzles on a pipe along the top edge, a gutter at
  the bottom edge back to a small tank (closed loop), distilled or RO water.
- Selection order: nozzles first (flow, pressure, coverage of 1200 x 540 mm glass; first
  estimate 0.7-2 L/min total), then the smallest pump that delivers that flow at that
  pressure.
- Pump [REC]: 12 V DC brushed diaphragm pump, self-priming, NO internal pressure switch
  (or bypassed), not brushless with an integrated driver. Typical source: electric
  knapsack-sprayer pumps. Buy two (one spare).
- Speed control [REC]: ESP32 PWM -> logic-level N-MOSFET (fully on at 3.3 V gate), ~100 ohm
  gate resistor, ~10 kOhm pull-down, flyback diode across the pump, fuse on the pump
  line, PWM above audible range. Not a potentiometer "motor speed controller" module.
- First tests: pump curve in a bucket (flow by volume/time, current, pressure with the
  real nozzles at 30-100 % duty, minimum running duty); then cooling per second of
  spraying on the 100 W module.
- Conditions: clean the module every morning and log it (washing raises power — separate
  washing from cooling); PYR20 out of the spray; spray in SHORT BURSTS; the controller
  decides when and how long.
- Closed loop, water temperature (2026-11-06): the cooling power depends on T_module - T_water, not T_module - Ta. Put a spare DS18B20 in the tank (T_water column). The decision rule must use measured T_water (dTw = min(5, T_module - T_water)), so it refuses to pump when the water is too warm. [EST] one burst for a 3 degC spike removes ~26 kJ; a 20 L tank needs ~84 kJ per degC, so ~0.3 degC per burst - the bigger risk is sun on the tank, gutter and pipes: tank in the shade under the module, white or insulated, covered; 20-30 L. Log the water level or weigh the tank daily (evaporation + drift loss = water-efficiency metric).
- The supervisor will buy a data logger: a reference instrument, not a replacement for
  the ESP32 DAQ.

## PV load — fixed resistor (2026-11-21; replaces option C of 2026-10-01)
> **OUTDATED: resistor mode dropped 2026-11-22 (MAIN).** Daily mode (PWM charge controller + 12 V 9 Ah AGM battery + 12 V lamp, `LOAD C`, `firmware/BRINGUP.md` §15) is the ONLY mode; nothing in this section is to be built.

Module -> MC4 cable -> 10 A fuse -> INA226 (PaHub port 0) -> two 1.5 ohm 100 W resistors in
series (~3.0 ohm) on an aluminium plate, in shade, >= 1.5 m from the module and the BME280,
downwind. No GPIO, no firmware. R_mp ~ 18 V / 5.55 A ~ 3.2 ohm [listing]; the resistor is on
the MPP only near ~950 W/m2 (twin simulation), so logged power is not P_mp. Install check:
firmware/BRINGUP.md section 12.

## Detection signal

1. gamma: literature range + sensitivity (2026-11-21; config.GAMMA_LIT, GAMMA_LIT_RANGE).
2. P_25 = P_mp,meas / [1 + gamma * (T_cell - 25)];  dP_T = P_25 - P_mp,meas.
3. A spike = a rapid rise of T_cell and dP_T while irradiance-normalized P_25 stays
   steady. A power drop or temperature rise NOT explained by a wind lull (irradiance
   step, shading, soiling, fault, own cooling) must NOT trigger the pump.
Clear-sky index: divide in-plane irradiance by clear-sky irradiance TRANSPOSED to the
panel's tilt and azimuth, never by horizontal GHI.

## TinyML on the ESP32

- Role: real-time spike detection on each 10 s sample; the net-power rule sits on top.
- Baselines the AI must beat: (a) temperature-rise threshold rule with a 3-sample median
  filter and an irradiance gate (|dG/G| < 5 % over the window); (b) CUSUM on the
  residual between measured module temperature and a weather-driven thermal model
  (Faiman + first-order lag).
- Model: XGBoost / LightGBM; no DL/LSTM. Export to C with m2cgen (pin versions; set
  base_score explicitly in XGBoost) or emlearn. Run the held-out set through Python and
  the ESP32 and compare outputs.
- Event metrics: precision, recall/F1, detection delay, false alarms per day; class
  imbalance; chronological split by whole days, never random samples.
- Features, all computable on the ESP32: temperature rise over several windows, dG/dt,
  clear-sky index, dP_T, wind (if approved), solar geometry. Feature parity is mandatory.
- Size budget: limit n_estimators x max_depth; measure on the board.

Simulation parameters used on the team page (illustrative; keep synthetic data
consistent with them): A = 0.648 m2, C = 8.7 kJ/K, Faiman u0 = 25, u1 = 6.84; detector:
rise >= 2.5 degC within 10 min, irradiance gate 5 %, 10-min silence after an alarm;
decision: expected gain = 0.004 * 100 W * (G/1000) * rise * 378 s vs pump energy over the
burst (burst length = C * rise / q); fixed strategy on at 45, off at 35 degC; spike
scenario = wind -1 m/s for 20 min; ambient = water = 30 degC (labelled assumption).

## Sensor buses
> **OUTDATED: resistor mode dropped 2026-11-22 (MAIN).** The load is the daily PWM charge controller + battery + lamp (`LOAD C`), not a fixed resistor (still no ESP32 PWM on the load).

I2C (via PaHub) - INA226 x2 (0x41 each, separate channels), BME280, RTC
1-Wire          - DS18B20 T1..T5 on the back sheet (+ water/tank)
RS485           - PYR20, Modbus RTU (study frames, function codes and CRC before coding)
SPI             - SD card
PWM             - pump only (the load is a fixed resistor, no PWM)

## Data format

One CSV row every 10 s. Base schema:
date, time, T1, T2, T3, T4, T5, T_ambient, humidity, irradiance, voltage, current, power
Proposed additions (confirm before coding): pressure, wind, test_marker
(a button marking controlled spike tests), pump_V, pump_I, pump_P, pump_duty, flow,
T_water. Log raw values. (D, load_mode, sweep_id stay in the row as NaN, none, 0.)
Synthetic data must use the same schema so the same code retrains on real data.

## Phases — do not skip ahead
> **OUTDATED: resistor mode dropped 2026-11-22 (MAIN).** Gate A and Phase 0 references to `load = fixed resistor` / `BRINGUP 12` are superseded by daily charge-controller mode (`firmware/BRINGUP.md` §15; `docs/STATUS.md` §2 & §12).

Gate A (NOW): module bought (done); supervisor confirms the interpretation (and whether
  rises after returning irradiance count as spikes); load = fixed resistor; anemometer
  approval; reference instrument.
Phase 0 (next): DAQ build and validation + fixed resistor load install (BRINGUP 12) +
  uncertainty budget + cleaning protocol + timestamp check.
Phase 1: bare-panel baseline + spike characterization; controlled spike tests from the
  first week (~20 % shade mesh over module AND PYR20 for ~20 min; windbreak ~20 min;
  negative controls; never an opaque cover). Target >= 50 labelled events for training
  and >= 20 held out; irradiance-driven rises are a separate class.
Phase 2: AI spike detector — baselines -> gradient-boosted trees; deployed and validated
  on the ESP32. (Supervisor tasks 1-2 start NOW on synthetic data.)
Gate B: RESOLVED — physical; spray adopted 2026-11-04.
Phase 3P: build the spray loop, measure the pump curve and cooling per burst, run the
  control strategies on the real panel.
Phase 4: evaluation and thesis.
Strategies compared: no control / temperature-rise rule / AI with the net-power rule /
fixed threshold 45-35 degC (Moharram et al. 2013; also report the best setpoint).

## Digital twin — on main since 2026-11-14, built on the retired branch twin-sim (post-paper work, SIMULATION only)

What exists (2026-11-13/14): `twin/` = single-diode model of our module (De Soto, fitted to
the seller listing) + lumped Faiman thermal model with spray, evaporation, pump and tank;
120 copies form a simulated rooftop (6 strings x 20, a spray zone and valve per string,
shared pump and tank); five controllers (none, continuous, fixed 45/35, NASIM spike-
triggered, predictive); fit + validation hooks for real logger files; the SCADA rooftop
page as a SIMULATION source. All 34 physical parameters are [LIT-PLACEHOLDER] in ONE file,
`twin/params.py`; measured values enter via `twin/params_measured.json` (written by
`twin.fit --real`, tag [MEASURED]) and `twin/data/pump_curve_R385_measured.csv` — no code
edits. Docs: docs/twin/README.md (run commands), simulation-results.md, ranking.md,
refs.md (references checked 2026-11-14), WHAT-DECIDES-AR.md (team note).
Run: `python -m twin.validate --demo`; `python -m twin.compare` (needs the NASIM model
from `python -m analysis.demo_synth`); `python -m twin.rank` (one-at-a-time ranking).
What it revealed (inside the model, placeholders; docs/twin/ranking.md): the SIGN of the
net-energy result is set mainly by two quantities nobody has measured — evaporation (up to 9.2
points of net energy; fixed 45/35 goes +0.81 % -> -8.37 % without it) and the pump's
electrical power (x3 = a typical spray pump: fixed 45/35 -> -4.4 %, predictive -> 0).
Next, ~2 points each: water flow / glass coverage of our nozzles, Faiman u0/u1, gamma.
Wind ~0.9 points on energy, but it is the likely spike driver and, without an
anemometer, the twin's temperature error stays 1.2-2.5 degC. Heat capacity and tank loss
hardly matter (< 0.05). Measuring order: (1) pump curve with the real nozzles — power AND
flow vs duty, minimum duty (bucket test, no module needed); (2) cooling per second of
spraying and evaporation on the module in sun (post-burst decay + tank weight loss; the
placeholder uses McAdams' coefficient, which includes radiation and free convection -> an
upper bound; Watmuff's form alone costs 1.4 points); (3) wind at the module (anemometer).
u0 comes from the logged days; gamma is the literature range (no sweeps). Never quote a twin
number without "simulation"; never write "the system saves x %".

## Working rules

- Graduation project defended orally. Explain what you write; small reviewed steps.
- Do not fabricate sensor specs, datasheet values, standard contents, research results
  or measurement results. Mark estimates [EST]. Flag what needs experimental checks.
- Describe the project by the title and research question, not "net-energy
  optimization"; use "degradation" only in the working-interpretation sense.
- Novelty only "to the authors' knowledge", citing the closest works (PROJECT_STATE.md
  section 1.6).
- Scope test for new ideas: same research question? same measurement system? no
  reopening of Phase 0? fits the time? sharpens the contribution?
- Pin library versions; keep code reproducible (fixed random seeds, requirements file).

## Step workflow and handover docs

> Claude Code only. Intentionally NOT in the claude.ai Project copy: do not sync it
> there, and the "Project copy wins" rule does not remove this section.

- Work in steps. At the end of every step, write a handover doc in /handover named
  with the step number and topic (for example 03-motor-sizing.md). It must include:
  what was done, decisions made and why, files changed, open questions, and the
  exact next step.
- Then start the next step in a new session that reads the latest handover doc first.
- Before starting each step, stop and ask me for direction.
- Every task starts with a goal and a "Done when:" check that can be run (a command,
  test or script, with its expected result). Run the check before saying done and
  report its output.
- Stop after 3 failed fixes on the same problem; report what was tried and ask.
- Never edit the check to make it pass.
- At session end, update docs/progress.md and write the handover doc
  (docs/decisions.md and docs/known-issues.md when they changed).
