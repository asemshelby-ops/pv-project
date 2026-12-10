# Known issues

Open problems only; remove an item when it is fixed and name the commit.
Sources: docs/STATUS.md §6, handover/06-neon-fixes.md.

## Hardware / firmware (STATUS §6)
- Values still assumed until the bucket test: PUMP_D_MIN 0.50, PUMP_I_DRY_A 0.20 A
  (the dry-current threshold is above the twin pump's ≈ 0.17 A at 30 %, a simulation value).
- Night energy risk: the always-on lamp can drain the 9 Ah battery, which also feeds the logger.
- charge_limited: a full battery cuts the module current and heats the module on spray days.
- Not measured yet: M5 Grove I2C idle voltage (level shifter or not), CHARGE_LIMIT_V,
  YF-S401 output type, T_ROM rows, ESP32 header spacing.
- paper/main.tex: 6 places still describe the PWM load / measured γ (\todo).
- The robust logger (CSV v2) has not been run on the board yet — **to confirm** whether
  that is still true.
- Water guard placeholders (`firmware-free-upgrades` Part 1, `pv_config.h`): `CTRL_MAX_L_DAY = 4.0 L`
  `[ASSUMPTION]` (for a 5 L tank; set from tank volume and first spray week; inactive until
  `FLOW_PULSES_PER_L` is measured in the bucket test); `FLOAT_DEBOUNCE_MS = 2000 ms` and
  `FLOAT_LOW_LEVEL = 1` `[ASSUMPTION]` (verify switch polarity, external ~10 kΩ pull-up on GPIO 39,
  and slosh debounce on the bench before setting `HAS_FLOAT = 1`).
- Daily pump self-test placeholders (`firmware-free-upgrades` Part 2, `pv_config.h`): `SELFTEST_UTC_MIN = 360`
  (06:00 UTC = 09:00 Makkah), `SELFTEST_WINDOW_MIN = 30`, `SELFTEST_RUN_MS = 2000`, `SELFTEST_SETTLE_MS = 1000`,
  `SELFTEST_I_LOW_A = 0.20 A`, `SELFTEST_I_HIGH_A = 1.20 A`, `SELFTEST_FLOW_MIN_LMIN = 0.30 L/min`,
  `SELFTEST_MIN_PULSES = 5` — all `[ASSUMPTION]` until the bucket test measures 100 % wet, dry, and
  blocked-outlet currents and flow.

## Analysis code (handover/06, "Before H4")
- LOW-1 mid-segment NaN in b.windows is not asserted.
- LOW-2 --unlock-test can overwrite its record, and a git failure lets it go ahead (fails open).
- LOW-3.1 when every trial is over the FA budget, the highest recall wins (ambiguous rule).
- LOW-3.2 `underpowered` counts rule spikes even with --labels.
- LOW-3.4 matched recall prints 0.0 % instead of "—" when the cap can't be reached.
- LOW-5 test gaps: TEST-corruption invariance, --labels end to end.
