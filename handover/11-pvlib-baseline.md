# Handover 11 - pvlib baseline (2026-12-14)

Branch `pvlib-baseline` (from `main` 91cab2f). Cloud session; NOT pushed when written.

## What was done
- `twin/pvlib_baseline.py`: expected module temperature and P_mp per logger row, pvlib
  functions only (De Soto fit of the seller listing, PVWatts, Faiman, SAPM, Prilliman lag).
  CLI: `--models`, `--demo`, `--data <folder> --real`.
- `tests/test_twin_pvlib_baseline.py` (8 tests), `docs/twin/pvlib-baseline.md` + 2 figures,
  two rows in `docs/twin/README.md`. No firmware, paper or analysis file touched.

## Decisions and why
- beta_voc is chosen so that the model's gamma equals `config.GAMMA_LIT`: the listing has no
  temperature coefficient and pvlib's fit needs one. Tagged [ASSUMPTION] everywhere.
- pvlib's `fit_desoto` solver fails from its default starting point on this listing, so the
  fit walks beta_voc in small steps from -0.38 %/degC, each fit started from the last.
- Wind fallback 1.5 m/s (same as the detectors), given to Faiman and SAPM alike.

## Findings (models only, no data)
- Twin placeholder gamma is -0.462 %/degC, not -0.40: 2.5 W lower than pvlib at 65 degC.
- gamma -0.40 on this listing needs ideality 0.93; ideality 1.0 gives about -0.46.
- Faiman and SAPM differ by up to 7 degC in calm air.
- The MATLAB model (project files, not in the repo) reads 8 % low at 200 W/m2.

## Done when (run 2026-12-14)
`python -m pytest tests/test_twin_pvlib_baseline.py tests/test_twin_electrical.py
tests/test_twin_validate.py tests/test_twin_fit.py -q` -> 44 passed. Full suite not re-run
(only new files plus two README rows).

## Open questions
- MAIN: calibrate the twin to GAMMA_LIT (`twin.fit.calibrate_gamma`) or keep -0.46 and say so?
- Stand tilt: `config.TILT_DEG` is 20, the PVGIS note of 2 Dec says 35. Not needed by the
  baseline (irradiance is measured in plane), needed by anything using clear-sky.

## Exact next step
After the first logged days: `python -m twin.pvlib_baseline --data <SD copy> --real`, read
`report.md`, then fit u0/u1 (`python -m twin.fit`) on unsprayed days.
