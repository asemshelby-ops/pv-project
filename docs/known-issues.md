# Known issues

Open problems only; remove an item when it is fixed and name the commit.
Sources: docs/STATUS.md §6, handover/06-neon-fixes.md.

## Tests
- On the Windows laptop two tests fail when Node Playwright is installed, unless `PYTHONUTF8=1` is set:
  `test_scada_together.py` and `test_scada_rooftop3d.py` read the browser check's UTF-8 output as cp1252. Without
  Playwright the page test is skipped and the other leaves out its browser part (found 2026-12-27).

## Hardware / firmware (STATUS §6)
- Values still assumed until the bucket test: PUMP_D_MIN 0.50, PUMP_I_DRY_A 0.20 A
  (the dry-current threshold is above the twin pump's ≈ 0.17 A at 30 %, a simulation value).
- Night energy risk: the always-on lamp can drain the 9 Ah battery, which also feeds the logger. Until the supervisor
  decides: lamp off in the evening, on in the morning (BRINGUP §15).
- Laptop on USB while the 5 V converter feeds the board: not checked whether our board may have both. Until the check in
  BRINGUP, "Before logging", is done: never both; read the card instead.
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
- Marker, probe, washout, and scheduler placeholders (`firmware-free-upgrades` Parts 4–7, `pv_config.h`):
  `MARKER_DEBOUNCE_MS = 40`, `MARKER_MIN_PRESS_MS = 50`, `MARKER_WINDOW_MS = 2000`, `MARKER_LONG_MS = 2000`;
  `PROBE_CHECK_S = 600`, `PROBE_FAULT_MIN = 30`, `PROBE_DEV_MAX_C = 3.0 C`, `PROBE_MEDIAN_MOVE_C = 0.0625 C`
  (tune after first logging week); `WASHOUT_U_EFF = 38.68 W/(m2 K)`, `WASHOUT_DT_C = 1.0 C`,
  `WASHOUT_MIN_LOCKOUT_MIN = 5`, `WASHOUT_MAX_LOCKOUT_MIN = 30` (fit after first logging week; `ENABLE_WASHOUT = 0`);
  `SCHED_GRACE_S = 60`, `SCHED_MAX_BLOCK_MIN = 15` (`ENABLE_BLOCKS = 0`, awaits supervisor approval).
- Wi-Fi / OTA / Telegram placeholders (`firmware-free-upgrades` Part 8, `pv_config.h`, `HAS_WIFI = 0`):
  `WIFI_CONNECT_TIMEOUT_MS = 10000`, `WIFI_RETRY_BACKOFF_MS = 30000`, `WIFI_HTTP_TIMEOUT_MS = 5000`,
  `WIFI_SUNSET_UTC_MIN = 900` (15:00 UTC = 18:00 Makkah), `WIFI_OTA_CONFIRM_MS = 60000` — all `[ASSUMPTION]`.
  `pv_wifi.cpp` uses `WiFiClientSecure::setInsecure()` (`[ASSUMPTION]`) to avoid breaking on CA rotation;
  pin Telegram's root CA before long-term public deployment. OTA now requires a non-empty
  `PV_OTA_PASSWORD` in `pv_secrets.h` (empty password disables OTA at boot) and overrides
  `extern "C" verifyRollbackLater()` so `pvWifiConfirmOtaIfReady()` runs after 60 s, **not yet
  verified on hardware** — run the BRINGUP §17 OTA rollback test (flash a deliberately crashing
  build over OTA and confirm automatic rollback) before field use. Note also that `logger_wifi`
  needs `PartitionScheme=min_spiffs` (128 KB LittleFS vs 1.5 MB on `default`, reducing SD-outage
  flash ring capacity while Wi-Fi is enabled) and draws extra current from the 9 Ah AGM battery.

## Campaign 1 dry run (2026-12-20, handover/13; SYNTHETIC days, nothing outdoors yet)
- Bad back-sheet probes (decided 2026-12-21, `config.MIN_GOOD_PROBES = 3`): the OFFLINE
  detectors use the mean of the good probes while >= 3 of T1..T5 are good, else stop; rows are
  marked `probe_degraded` and counted in the daily report. Still open:
  - PC vs board parity: closed 2026-12-22 (handover/14) — the board uses the same rule
    (`probe_detector_inputs`, `MIN_GOOD_PROBES` in pv_config.h); not yet run on the board.
  - The probe cross-check's own median (`pv_probe_logic.c` panel_median) still counts an 85 /
    -127 reading as a valid value; with two sentinels at once it can flag the good probes.
  - When a probe drops out, the mean steps by that probe's offset from the others (up to
    ~0.2 degC with the dry run's offsets [ASSUMPTION]; real offsets after the water bath).
    Small next to the 2.5-3 degC spike size, but it can feed a rise feature at that row.
- The spike labeller (analysis/events.py) merges a rise right after a cloud with a following
  wind-lull rise into one event labelled irradiance (seen with a lull 1.5 h after a cloud at
  noon in the dry run). Check on the first real days.
- SCADA and analysis differ on a row with one damaged cell or date: SCADA drops it (counted
  in bad_lines), analysis keeps it with the cell empty. Expect a few rows' difference.
- NO_DATA in `--folder` mode on a card copy that no longer grows fires 60 s after the last
  poll; it is correct for a live card, noise for an old copy.
- Serial live ingest (`--serial`) is tested only with recorded lines, never with the board on
  the PC's USB port.
- The detector values in the dry-run files are a stand-in, not NASIM.

## Logger in the field (audit 2026-12-21, `docs/LOGGER_FIELD_AUDIT.md`)
Found by reading the code and by PC simulation; H2 firmware fixes (a)–(d) done on `h2-rtc-clock` (`fd817aa`, `1e358f1`, `8db4920`, `06eff3e`),
H3, M2, M3, M7, M8, M9, L2, L8, L9 and L14 on `logger-field-faults`; nothing run on the board yet.
- H1 no low-battery behaviour: the FAT card is written until the supply collapses.
- H2 RTC (hardware items only — firmware fixes (a)–(d) done on `h2-rtc-clock`, `handover/16-h2-rtc-clock.md`): check fresh LIR2032 cell and DS3231 temperature grade on the bench; optional NTP sync when `HAS_WIFI 1`.
- A very quick press of the marker button can be missed, or 3 presses can come out as 2, while the internal flash
  erases a block: the interrupt waits then, typically 45 ms, at most 400 ms. Only while the card is away, in the hour
  after it is back, or at an hourly save. So: one press of about half a second, at least 3 s apart. To be tried on the
  bench (BRINGUP §9).
- A line can be on the card twice when two things fail together: the internal flash refuses writes, and the board
  restarts or the card says "failed" for a line that it stored. The programs on the PC count it once.
- A damaged file on the card (its lines then go to `/NAME_2.csv`, event `file_bad`) was tried on a PC only.
- The SD library of the ESP32 core 3.3.8 reports a single block that the card refused as written. `pv_sdcard.cpp` works
  round it (it reads every block back); a sketch that uses `SD` without that driver still has the fault. Look again when
  the core is updated.
- A refused write or erase of the internal flash can make LittleFS stop the board: one restart, about 10 s, no stored row
  lost. If that happens again and again soon after the start, the flash is formatted and then left alone
  (`docs/paper/13-logger-robustness.md` §5). Seen on a PC with made-up faults only.
- Rows that waited in an internal flash that had to be formatted are gone. The event `ring_formatted` says so, but not
  how many. And if card **and** internal flash refuse everything and the board restarts in that time, the number of rows
  lost until then is lost too.
- A finished buffer file that the internal flash can never delete is copied to the card again after every restart. The
  programs on the PC count its rows once.
- H4 a failure in the field is silent (no LED; Telegram only for pump and tank).
- A chip that holds the I2C bus for good (M4) needs its supply switched off and on; no firmware can free it.
- M1, M5, M6, L1, L3, L4, L6, L7 and L10–L13: see the report.
- Pump, all with `ENABLE_PUMP 1` (default 0). A stop survives every reset since `pump-trip-latch` (checked with the
  real logger program on a PC, `tests/test_logger_on_pc.py`; not run on a board). What is left:
  - A crash or watchdog reset may leave the pump on until `setup()`, after a hang of up to 30 s (read in the ESP-IDF
    source, not measured). Bench check 3 in BRINGUP §11, before the first day with a pump outdoors.
  - Any power cut during a spray stops AUTO until a person types `PUMP RESET`. That is on purpose; it costs the
    alarms until then.
  - `CTRL OFF` typed while the flash takes no writes is lost at the next reset; the board says so when it is typed.
  - `PUMP <percent>` in `CTRL MANUAL` has no time limit: it runs until `PUMP OFF`, a trip or a reset.
  - Firmware older than this record ignores it: after going back to such a build the old behaviour is back.

## Bad back sensors (2026-12-22, SYNTHETIC days with the board's own C code)
- The logger marks healthy back sensors as stuck on still nights. Cause: `PROBE_MEDIAN_MOVE_C` 0.0625 degC in
  `pv_config.h` is one step of the sensor. On 360 days it marked one on 182 (on 14 with the sun up, and then the
  board's detectors run on 3-4 sensors). With 0.25 degC: 15 (0 with the sun up), and a sensor that is really stuck is
  still marked after 34 min (median; longest 84 instead of 65 min). Compare with the first logging week, then change it.
- The reference labels (`analysis/pipeline.py`) use the board's rule row by row, not the whole-day rule of the reports.
  A bad sensor still gives false spikes there until the logger marks it: 64 real spikes became 63 to 400, by kind of
  fault. Decide before Campaign 1 is labelled (Asim).

## Analysis code (handover/06, "Before H4")
- LOW-1 mid-segment NaN in b.windows is not asserted.
- LOW-2 --unlock-test can overwrite its record, and a git failure lets it go ahead (fails open).
- LOW-3.1 when every trial is over the FA budget, the highest recall wins (ambiguous rule).
- LOW-3.2 `underpowered` counts rule spikes even with --labels.
- LOW-3.4 matched recall prints 0.0 % instead of "—" when the cap can't be reached.
- LOW-5 test gaps: TEST-corruption invariance, --labels end to end.
