# NASIM — current status (read this first)

**Updated:** 2026-11-21, by the Workshop chat, after adding the bucket-test build.
**Source of truth:** `PROJECT_STATE.md` §0 in the claude.ai project "Grad Project" (MAIN chat).
This file is a short copy of it for everyone who works in the repo. **It overrides older text
in this repository** (including the repo's `PROJECT_STATE.md`, which is an old copy).
Whoever finishes a task updates this file before ending it.

## 1. Three actors, one repo (rules)

| Actor | Does | Sees |
|---|---|---|
| MAIN chat | questions, explanations, **decisions** | the claude.ai project, not the repo |
| Workshop chat | hands-on work on Asim's laptop (BAT): git, KiCad, files | the project files and the laptop |
| Claude Code cloud sessions | code tasks | **the repo only** (this file, `CLAUDE.md`) |

1. **One writer per branch at a time.** While the Workshop works on a branch, Claude Code does
   not touch it, and the reverse.
2. Every Claude Code prompt names its branch and starts with `git fetch` and a check of what
   already exists.
3. This file carries the current state into the repo; update it at the end of every task.
4. Every finished task ends with a "For MAIN" summary that Asim pastes into MAIN.

## 2. Decisions in force

- **Research focus:** spike detection on the ESP32 + **cooling flow-rate control** (pump PWM duty
  and spray duration against net energy). Tests: bucket test at 30/50/70/100 % duty; flow
  steps on the module; the duty with the largest net gain (`firmware/BRINGUP.md` §13).
  `[PENDING — supervisor]` confirm this paper focus.
- **PV load = fixed ≈ 3 Ω resistor:** 2 × 1.5 Ω 100 W aluminium-housed in series on an aluminium
  plate, in shade, ≥ 1.5 m from the module and the BME280, downwind. Module → MC4 → fuse →
  INA226 (PaHub port 0) → resistor. No GPIO, no firmware (`BRINGUP.md` §12).
  **Cancelled:** PWM measurement load, MPPT/PWM charge controller, battery as the load, lamps,
  LAMP_RELAY, third INA226. The 9 Ah AGM battery is only for the bucket test / logger backup.
- **γ = literature value + sensitivity:** central −0.40 %/°C (assumed), range −0.30 to
  −0.50 %/°C (`docs/paper/02` §9; `config.GAMMA_LIT`, `GAMMA_LIT_RANGE`). The supervisor
  **declined** the I-V tracer loan: no measured γ. The power cost of a spike is γ·ΔT_cell,
  never read from logged power (the resistor is on the MPP only near ≈ 950 W/m², simulation).
  *Note for MAIN:* PROJECT_STATE §0.3 writes the literature range as ≈ −0.35 to −0.45; the repo
  uses the 0.30–0.45 source range widened to −0.50 for the sensitivity. Pick one.
- **Rig:** BANINUAN 100 W (listing: Vmp 18 V, Imp 5.55 A, Voc 21.5 V, Isc 5.88 A), stand fixed
  at ≈ 20° facing south. Front-surface spray, 12 V R385-type pump, YF-S401 flow sensor, RO water.
  **Site not chosen** (sun all day, water, socket, ideally Wi-Fi); nothing is ordered until it is.
- **Logger board:** perfboard first (logging by end of November); custom PCB optional in December
  (KiCad rev 0.2 placed, not routed). 12 V 5 A adapter; fuses 4 A / 2 A / 1 A slow; 1N5822;
  P6KE18CA; pump MOSFET AO3400A with 10 kΩ gate pull-down; RS485 auto-direction module.

## 3. Pins (ESP32-WROVER, Freenove) — `firmware/PINMAP.md`, `pv_config.h`

| GPIO | Use | Notes |
|---|---|---|
| 21 / 22 | I2C SDA / SCL | 0x57 EEPROM, 0x68 DS3231, 0x70 PaHub, 0x76 BME280; INA226 0x41 per PaHub port (0 panel, 1 pump) |
| 4 | 1-Wire, DS18B20 ×7 (T1..T7) | 4.7 kΩ pull-up; columns by ROM (`T_ROM`, not filled in yet) |
| 18 / 19 / 23 / 13 | SD SCK / MISO / MOSI / CS | |
| 25 / 26 | RS485 TX / RX (PYR20 Modbus) | |
| 34 | PYR20 0–2 V analog | |
| 35 | YF-S401 flow pulses (PCNT) | 10k/20k divider; `HAS_FLOW 0` |
| 32 | pump PWM (LEDC ch 2, 20 kHz) | `ENABLE_PUMP 0` |
| 27 | marker button | Stage 2: external watchdog DONE |
| 33 | reserved: Stage 2 roller-blind motor PWM | held LOW at boot |
| 14 | reserved: Stage 2 SK6812 LED via 74AHCT125 | held LOW at boot |
| 39 | Stage 2 float switch (polled) | |

Avoid 0, 2, 5, 12, 15, 6–11, 16–17.

## 4. Firmware state (branch `integration`)

- Base: `logger-robustness` (bounded reads, retry at the next row, per-sensor fail counters,
  DS18B20 by ROM, CSV v2, 30 s loop watchdog, LittleFS ring when the card fails, `ROMS`).
- Added from `claude/vigilant-ride`: pump soft start + over-current / dry-run / sensor-loss trips
  (`pv_pump*`), flow sensor (`pv_flow*`), ingest de-duplication.
- Removed: the PWM load code (`pv_load*`, `tests/load_bench`, every `HAS_LOAD` path).
- Switches: `ENABLE_PUMP 0`, `HAS_FLOW 0`, `HAS_ANEMOMETER 0`. Builds: `logger` (as flashed),
  `logger_pump` (pump + flow on), `logger_bucket` (`-DBUCKET_TEST=1`: pump + flow on,
  `PUMP_D_MIN` 0.15, `PUMP_I_DRY_A` 0.05 A, every other protection unchanged; bench only).
- Bucket test procedure: `firmware/BRINGUP.md` §14 (30/50/70/100 % × 2 min, weighed; lowest
  duty; pump_I from `/PP*.csv`; pulses per litre). Its results set `PUMP_D_MIN`,
  `PUMP_I_DRY_A` and `FLOW_PULSES_PER_L` in the normal build.
- **Nothing has run on the board.** All pump thresholds are `[ASSUMPTION]` (see §6).
- Bench procedure for the robustness test: `docs/paper/13-logger-robustness.md` §9
  (`ROMS` → paste `T_ROM` → reflash → the steps). There is no `BENCH_LOGGER.md` on this branch.
- Checks at the end of step 6: see the last section.

## 5. Branch plan (decision 2026-11-21, MAIN with Asim)

| Branch | State | Plan |
|---|---|---|
| `main` | 51d18aa, untouched | receives LR after its bench test, then `integration` after its own tests |
| `logger-robustness` (LR) | f0f0982, checked out for the bench | bench test on the board → merge into main |
| `integration` | LR + VR's pump/flow/ingest/docs + change of direction + housekeeping + charming-davinci | **all new work starts here**; not merged into main |
| `claude/vigilant-ride` (VR) | source of the ports | keep until everything useful is ported (VR's NVS `TROM` map and `WDT TEST` were not ported) |
| `phase-b-prep` | older pump/flow firmware | firmware not merged; its analysis files may be picked for the flow-rate tests |
| `weather-reference` | Open-Meteo reference, off | merge after the site is chosen |
| `twin-showcase` | demo | optional |
| `bench-bringup` | T_ROM of 18 Nov | delete after the ROMS output is compared with it |
| `claude/charming-davinci` | merged into `integration` | — |
| to delete on GitHub | logger-robustness-followup, claude/kind-faraday, claude/magical-davinci, claude/two-branch-load-shopping-list, paper-package, scada-prep, twin-sim, claude/vibrant-bardeen | not deleted yet |

## 6. Open items

**Measure (placeholders in the code or the PCB):**
- ESP32 header-row spacing (`claude/pcb/pcb.py` ROW_SPACING = 25.4 mm placeholder)
- M5 Grove I2C idle voltage (level shifter or not)
- Pump (bucket test, BRINGUP §14): current at each duty with water and while drawing air,
  lowest starting duty → replaces `PUMP_D_MIN` 0.50 and `PUMP_I_DRY_A` 0.20 A; checks
  `PUMP_I_TRIP_A` 1.5 A. Still assumed after it: `PUMP_PRIME_MS` 10 s, `PUMP_DRY_MS` 3 s,
  `PUMP_RAMP_MS` 1 s, blocked-outlet current.
- YF-S401 output type (BRINGUP §11 table) and `FLOW_PULSES_PER_L` (0 = raw pulses only; BRINGUP §14)
- `T_ROM` rows (ROMS on the bench); `LOOP_WDT_MS` 30 s against the slowest real pass; LittleFS
  ring capacity (≈ 11 h `[EST]`)
- Resistor plate temperature and the derating curve of the resistors bought

**Decisions / actions:**
- Supervisor: confirm the paper focus (detection + flow-rate control)
- Asim: confirm the Victron controller and H4 lamps were not ordered; tell the team load = fixed resistor
- Choose the site; then buy Stage 1 parts locally
- `paper/main.tex`: 6 places still describe the PWM load / measured γ (marked `\todo`); rewrite
  after MAIN agrees the text
- γ literature range wording: §0.3 vs `docs/paper/02` §9 (see §2)

## 7. Last task (2026-11-21, Workshop): `integration` set-up

Commits: step 1 robustness gap (build_all warning filter) · step 2 pump, flow, ingest
de-duplication, fixed-resistor docs · step 3 change of direction · step 4 `.gitattributes`,
`.gitignore`, RTC drift log · step 5 merge charming-davinci · step 6 this file.
Checked after step 6: ESP32 builds 10/10 OK (logger 540 394 B flash = 41 %, 35 544 B RAM = 10 %;
logger_pump 554 965 B / 35 776 B); PC tests 505 passed, 1 skipped. Built and tested on Linux
(arduino-cli 1.6.0, esp32 core 3.3.8; Python 3.12 with requirements-lock.txt).

## 8. Last task (2026-11-21, Workshop): bucket-test build

`BUCKET_TEST` flag in `pv_config.h` and build `logger_bucket` (pump + flow on, `PUMP_D_MIN`
0.15, `PUMP_I_DRY_A` 0.05 A; other protections unchanged; banner line at boot); normal build
unchanged (pump and flow off, 0.50 / 0.20 A), pinned by a PC test. Procedure: BRINGUP §14.
Also fixed on the laptop: an interrupted branch switch had left old files on disk; restored
to `integration` (the old copies are in `git stash`, nothing unique in them).
