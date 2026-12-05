# NASIM on the UQU roof in Makkah: digital-twin estimate [SIM]

Branch `twin-makkah` (from `nasim-v1-freeze`), 2026-12-02. **Every number in this file is
SIMULATION [SIM]**: the digital twin (`twin/`) with Makkah climate inputs, the frozen NASIM C
detector (`export/c/generated/nasim_model_nowind.c`, unchanged) and the firmware's controller
and pump-protection C code. **The pump and spray values are the twin's [LIT-PLACEHOLDER]
values until the bucket test** (`firmware/BRINGUP.md` §14); the pump energy and therefore the
net energy can change sign once they are measured (`docs/twin/ranking.md`).

Run: `.venv\Scripts\python -m control.makkah` (3 x 16 days, about 2 min) → table below,
`out/control/makkah/<month>/` (logger files + `ctrl_events.csv`) and the figure.
Tests: `tests/test_twin_makkah.py`.

## For my supervisor (plain language)

1. We ran our control system in a computer model of the panel with Makkah weather for December,
   March and July (16 simulated days each). Nothing here is measured.
2. In the model the detector caught every wind-calm heat spike we put in (26/26) and 46 of 48
   shade-cloth tests, with no false alarms.
3. A one-minute spray cooled the panel by about 4 °C (December) to 7 °C (July) compared with no
   spray, and gave back more energy than the pump used, but only about 0.07–0.17 Wh per spray.
4. Makkah has few calm, sunny hours (about 108 a year, none in July), so the yearly gain in the
   model is about 12 Wh, roughly what the 100 W panel makes in 7 minutes at full sun.
5. The pump figures are guesses until the bucket test; detection is the result worth testing on
   the roof, not energy saving.

## How the simulation made weather and spikes before this branch (step 1)

1. `data/synth.py` (detector training data): Ineichen clear-sky POA × daily haze × random clouds,
   a sinusoidal ambient (24–28 °C mean), wind = 2 m/s ± diurnal + OU noise, and 2–4 injected
   wind lulls a day; labels come from the noise-free steady-state effect (spike ≥ 3 °C).
2. `control/sim.py` (the control loop) does **not** use synth's weather: its own `_weather` makes
   clear-sky POA, ambient 27 + 7·sin, wind 2 m/s + OU, and per day 6 lulls (2 → 0.8 m/s, 20 min)
   plus 1 shade-cloth test (G × 0.8 for 20 min; the spike is when it comes off).
3. The plant is the twin's lumped Faiman model with spray, evaporation and pump curve; the tank
   water is fixed at 30 °C, RH at 20 %.
4. Each 10 s row goes to the frozen NASIM C detector; alarms go to the firmware controller, which
   gives each event a randomized arm (0/30/50/70/100 % duty, blocks of 5) with a 15-min lockout.
5. Injected faults (pump over-current, low battery, a reboot) test the controller's safety paths.

The Makkah mode therefore changes **`control/sim.py`** (the run asked for). `data/synth.py` is
untouched, so the detector's training data and `tests/test_synth.py` are unchanged.

## What the Makkah mode changes (`Scenario(makkah=True, start=...)`, default OFF)

Inputs (PVGIS v5.3, 21.3316 N 39.9498 E, 2005–2023, panel 35° south; `config.MAKKAH_*`).
Mappings and why each is the conservative choice:

| Item | Generic | Makkah mode | Assumption |
|---|---|---|---|
| Ambient | 27 + 7·sin(π(h−8)/14) | same shape, shifted so its 11–15 h mean = the month's table value | shape and amplitude kept |
| Wind | 2.0 m/s + OU | the month's 10-m midday mean + OU, used **as the module's wind** | no height correction: same scale as the 1.5 m/s rule; higher wind = cooler module = smaller spray gain |
| Lulls per day | 6 | Poisson, mean = spike-prone hours ÷ days in month × 1 (one 20-min lull per calm hour) | not 3 per hour: fewer spikes |
| Lull depth | to 0.8 m/s | to **1.5 m/s** | the shallowest lull that still counts as spike-prone: smallest spikes |
| Lull start | 07:30–16:00 | only where clear-sky G_poa ≥ 700 W/m² | same rule as the table |
| Tank water | 30 °C | the month's midday air mean | a shaded tank does not stay below the midday air for long; less cooling |
| Start date | 2026-12-01 | Dec 2026-12-01, Mar 2027-03-01, Jul 2027-07-01 | sun position and day-of-year follow the month |

Unchanged on purpose: the arms and the randomization seed, 1 shade-cloth test per day, the
injected faults (event 14 over-current, day 5 low battery, event 24 reboot — Jul and Mar have
fewer than 24 events, so no reboot there), RH 20 %, our rig's tilt 20° (PVGIS used 35°).
Generic mode is byte-identical: the 16-day output hash (rows + events + truth) is `417fabe4…`
before and after the change, and `tests/test_twin_makkah.py` pins one generic day.

## Results [SIM]

Detection: an injected spike counts as detected when a NASIM alarm starts within 30 min after it
(lull start, or the cloth coming off) [ASSUMPTION]. An alarm that matches no spike and is not
within 16 min after one of our own sprays is a false alarm; the re-heat alarms after our own
spray are listed separately (the 15-min lockout blanks them). Cooling and energy:
`control/analyze.per_event` on sprayed, usable events (every origin: lulls, cloth tests); drop =
mean T in the 2 min after the 60 s spray vs the 3 min before, minus the mean drop of the arm-0
events; gain = |γ| × 100 W × G/1000 × cooling over 15 min.

| [SIM] | Dec | Mar | Jul |
|---|---|---|---|
| injected spikes/day: wind lulls | 1.25 | 0.38 | 0.00 |
| injected spikes/day: shade-cloth tests | 1.00 | 1.00 | 1.00 |
| detected: wind lulls | 20/20 | 6/6 | 0/0 |
| detected: shade-cloth tests | 15/16 | 16/16 | 15/16 |
| false alarms/day | 0.00 | 0.00 | 0.00 |
| false-alarm events/day (started the controller) | 0.00 | 0.00 | 0.00 |
| re-heat alarms/day after own spray (blanked by the lockout) | 1.19 | 1.00 | 0.69 |
| events started / sprayed and usable | 30 / 24 | 21 / 17 | 15 / 12 |
| arm-0 events (the counterfactual) | 6 | 4 | 3 |
| tank water, °C (= midday air) | 28.0 | 31.6 | 38.7 |
| temperature drop per sprayed event vs arm 0, °C | 4.00 | 5.09 | 6.64 |
| gain per sprayed event, Wh (γ −0.40 %/°C) | 0.143 | 0.200 | 0.237 |
| pump energy per sprayed event, Wh **[LIT-PLACEHOLDER pump]** | 0.071 | 0.071 | 0.071 |
| **net energy per sprayed event, Wh (γ −0.40)** | **0.072** | **0.129** | **0.167** |
| net, Wh, γ −0.30 / −0.50 | 0.035 / 0.108 | 0.076 / 0.181 | 0.107 / 0.226 |
| **Year, weighted by spike-prone hours** | | | |
| wind-lull spikes / detected | 108 / 108 | | |
| false alarms / false-alarm sprays | 0 / 0 | | |
| pump energy, Wh **[LIT-PLACEHOLDER]** | 7.7 | | |
| **net energy, Wh (γ −0.40; −0.30 … −0.50)** | **11.7 (6.7 … 16.7)** | | |

Yearly extrapolation [ASSUMPTION]: each calendar month gets spike-prone hours × 1 lull, its
recall and per-event energy from the simulated month with the nearest midday air temperature
(Jan, Feb, Dec → Dec; Mar, Apr, Nov → Mar; May–Oct → Jul), and its false alarms from that
month's rate × days. July has no lulls, so its natural recall is the pooled one (26/26). In
operation every detected spike is sprayed (no arm 0). Shade-cloth tests are not in the year:
they are an experiment, not weather.

![[SIM] Makkah months: spike-prone hours (yearly weights), temperature drop per arm, net energy per sprayed event with the gamma range](twin_makkah/fig1_makkah_months.png)

## Limitations

- **Pump and spray are placeholders** (twin `[LIT-PLACEHOLDER]`; the pump curve below 50 % duty
  is extended linearly, `control/sim.py`). The twin ranking shows the pump's electrical power and
  evaporation set the sign of the net energy; ×3 pump power (a typical spray pump) would turn
  these small positive values negative. Nothing here supports "the system saves energy".
- **Evaporation uses McAdams' coefficient** (an upper bound) and RH 20 % all year; Makkah's winter
  air is likely more humid, so the December cooling is probably overstated.
- **The detector sees the spikes the twin makes**: lulls are clean 20-min ramps in a model whose
  thermal physics is the one NASIM was trained on (synthetic). 100 % recall and zero false alarms
  are a ceiling, not a forecast; real Sandia data gave lower numbers
  (`docs/REAL_TRAIN_SANDIA.md`). An unrelated alarm within 16 min after our own spray would be
  counted as re-heat, not as a false alarm.
- **Climate mapping**: monthly means only (no day-to-day weather, dust or clouds); PVGIS 10-m wind
  used as the module's wind; one lull per spike-prone hour is a guess (a calm hour could hold
  none or several onsets); PVGIS tables were computed at 35° tilt, the rig is at 20°; the
  spike-prone hours are read as a mean per month of one year.
- **Small samples**: 12–24 sprayed events and 3–6 arm-0 events per month, one weather seed; the
  per-arm curves in the figure are noisy (Mar 70 % > 100 %). The faults injected by the scenario
  stay in (intention to treat).
- **γ is a literature value** (−0.40 %/°C, range −0.30 … −0.50), not measured on our module.
