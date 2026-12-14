# pvlib baseline (2026-12-14)

> MODEL BASELINE. Seller-listing values and literature coefficients, not measurements of
> our module. Logged power is the charge controller's operating point, not P_mp.

`twin/pvlib_baseline.py` gives, for every logged row, the module temperature and the maximum
power that pvlib 0.16.1 expects from the measured in-plane irradiance, ambient temperature
and wind. It calls only pvlib functions, so it is a second opinion that shares no code with
`twin/electrical.py` and `twin/thermal.py`.

```
python -m twin.pvlib_baseline --models                 pvlib against the twin, no data needed
python -m twin.pvlib_baseline --demo                   SYNTHETIC rig files (hook test)
python -m twin.pvlib_baseline --data <SD copy> --real  Campaign 1 files
python -m pytest tests/test_twin_pvlib_baseline.py
```

Output (`out/twin/pvlib_baseline/`): `report.md`, `per_day.csv`, `rows.csv` (one row per
logger row: `t_meas`, `t_pvlib`, `t_sapm_steady`, `t_twin`, `p_meas`, `p_pvlib`,
`p_pvwatts`, `p_twin`, `p_ratio`), `example_day.png`.

## What is in it

| Part | pvlib function | Values | Tag |
|---|---|---|---|
| Module I-V | `ivtools.sdm.fit_desoto`, `calcparams_desoto`, `max_power_point` | Vmp 18 V, Imp 5.55 A, Voc 21.5 V, Isc 5.88 A | seller listing |
| | | 36 cells; alpha_sc +0.05 %/degC | [ASSUMPTION] |
| | | gamma -0.40 %/degC (`config.GAMMA_LIT`); beta_voc -0.332 %/degC is CHOSEN to give it | [ASSUMPTION] |
| Simple power | `pvsystem.pvwatts_dc` | 99.9 W, same gamma | listing + [ASSUMPTION] |
| Temperature, steady | `temperature.faiman` | u0 25, u1 6.84 | [LIT] pvlib default |
| Second opinion | `temperature.sapm_module` | open rack, glass/polymer | [LIT] King 2004 |
| Thermal lag | `temperature.prilliman` | unit mass 4 kg / 0.648 m2 = 6.2 kg/m2 | listing |
| Cell from back sheet | `temperature.sapm_cell_from_module` | +3 degC at 1000 W/m2 | [LIT] |
| Wind when not logged | | 1.5 m/s (`config.CUSUM_WIND_CONST`) | [ASSUMPTION] |

Not modelled: spectrum and angle of incidence (the PYR20 is a silicon sensor in the module
plane), soiling, wiring loss, the charge controller.

## pvlib against the twin and the MATLAB model (no data; all three are models)

![power](figures/pvlib_baseline_power.png)
![temperature](figures/pvlib_baseline_temperature.png)

| Question | pvlib | Twin | MATLAB model | Why they differ |
|---|---|---|---|---|
| P_mp at 1000 W/m2, 25 degC | 99.9 W | 99.9 W | 99.9 W | all fitted to the listing |
| gamma of the model | -0.400 %/degC | **-0.462 %/degC** | -0.401 %/degC | the twin's placeholders (r_sh 500 ohm, silicon band gap) were never calibrated to `GAMMA_LIT`; `twin.fit.calibrate_gamma` exists for that |
| P_mp at 1000 W/m2, 65 degC | 83.9 W | 81.5 W | 83.9 W | the gamma above: 2.5 W (3 %) |
| P_mp at 200 W/m2, 45 degC, against pvlib | 0 | -2.8 % | **-8.1 %** | MATLAB fit holds n = 1.3 and lands on R_s 0.006 ohm with an empirical V_oc(G) rule; PVWatts (no low-light loss) is +4.7 % |
| Steady temperature, 900 W/m2, 30 degC, 1.5 m/s | 55.5 degC | 55.5 degC | 55.5 degC | same Faiman coefficients |
| Same, Sandia SAPM open rack | 52.9 degC | | | a different published model: -2.6 degC here, -7.0 degC at 0.5 m/s |
| Rise 5 min into a lull 2 -> 0.5 m/s (steady rise 8.4 degC) | 5.4 degC | 3.9 degC | 4.6 degC | lag model: Prilliman moving average (mass 6.2 kg/m2), twin C = 8.7 kJ/K, MATLAB tau = 6.3 min |

Reading:
1. The three power models agree within 0.1 W at STC and within about 3 % in strong sun. The
   one systematic gap is the twin's gamma. Decision for MAIN: calibrate the twin to
   `GAMMA_LIT` (one call) or state its -0.46 %/degC in every twin result.
2. Forcing gamma = -0.40 %/degC on the listing gives a diode ideality factor of 0.93 (below
   1, not physical for a real cell). With ideality 1.0 the same listing gives about
   -0.46 %/degC. This does not prove our module's gamma; it says that -0.40 is at the mild
   end for this listing and that the upper sensitivity bound (-0.50) matters.
3. Temperature is the weak part of every model here: two published models differ by up to
   7 degC in calm air, which is the spike condition. u0/u1 must be fitted to Campaign 1 data
   before any model is used as the "uncooled module" for spray gain.
4. Below about 400 W/m2 the MATLAB model reads low; do not use it for morning/evening energy
   until it is refitted.

## How to use it on Campaign 1 data

- Temperature: `t_meas - t_pvlib` per day. A steady bias of a few degC is expected (default
  coefficients, no anemometer). A bias that CHANGES from day to day, or one probe far from
  the other four, is a rig question.
- Power: `p_ratio` = logged power / P_mp expected at the measured temperature. Below 1 by
  design; a step change means soiling, a full battery (`charge_limited`), shading or wiring.
- Spray: cooling of a burst = baseline temperature (fitted on unsprayed days) minus measured.
