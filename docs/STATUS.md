# NASIM — current status: decisions in force and open items

**Updated:** 2026-12-21, by Claude Code (cloud session): §15, logger field audit (report only,
no code changed). Before (2026-12-06, Workshop laptop), on `main`: the branches of §13 are
merged into local `main` (not pushed). Before (2026-12-05): §13 lists
the work done on branches since 22 Nov (then none merged to `main`; no new MAIN decision found in the
repo). Before: MAIN decisions of 22 Nov (§12), control-loop PROPOSAL (§11), γ range decided.
**Source of truth:** `PROJECT_STATE.md` §0 in the claude.ai project "Grad Project" (MAIN chat).
This file is a short copy of it for everyone who works in the repo. **It overrides older text
in this repository** (including the repo's `PROJECT_STATE.md`, which is an old copy).
Update it when a decision or an open item changes.

## 1. Who works here (rules)

| Who | Does | Sees |
|---|---|---|
| Project chat and its threads (Claude) | questions, decisions, cloud work | the project's files and memory, and this repo |
| Claude Code on the laptop | code, builds, bench help | this repo and the laptop |
| Neon (Antigravity) on the laptop | code tasks and audits | this repo (`AGENTS.md`) |

1. **One writer per branch at a time.** Every job names its branch and starts with `git fetch` and a
   look at what already exists.
2. How a job runs, how much to test and what to report: `CLAUDE.md`.
3. This file carries the current state. Update §2 or §6 when a decision or an open item changes.

Changed 2026-12-22: jobs no longer end with a "For MAIN" text to paste into another chat, and are no
longer split into one session per step. The "For MAIN" blocks below are history.

## 2. Decisions in force

- **Research focus:** spike detection on the ESP32 + **cooling flow-rate control** (pump PWM duty
  and spray duration). **Main outcome = the temperature drop; the power gain is γ-based
  everywhere** (decision MAIN, 2026-11-22), net energy = γ-based gain − measured pump energy. Tests: bucket test at 30/50/70/100 % duty; flow
  steps on the module; the duty with the largest net gain (`firmware/BRINGUP.md` §13).
  `[PENDING — supervisor]` confirm this paper focus.
- **PV load — daily mode, the ONLY mode (supervisor 2026-11-21; MAIN 2026-11-22):** PWM charge controller + 12 V 9 Ah AGM battery +
  12 V lamp, the lamp always on and ≥ 1.5 m from the module. The battery feeds the logger
  (5 V buck) and later the pump. Wiring order battery → module → lamp; panel INA226 on the
  module's + wire between module and controller; battery fuse next to the battery; module
  minus NOT tied to battery minus (`BRINGUP.md` §15). Rows: `load_mode = controller`. Spray
  days too.
- **Resistor test mode DROPPED (MAIN, 2026-11-22):** at 3 Ω below ≈ 950 W/m² the module sits on
  the flat-current part of its I-V curve, so measured power hides the cooling gain anyway
  (control-loop simulation, synthetic). The `LOAD C | LOAD R` command stays; R is unused
  (`BRINGUP.md` §12 kept for the record only).
  **Still cancelled:** the PWM measurement load, LAMP_RELAY, a third INA226.
- **Control loop ("decide" step) — branch `control-loop` only, NOT merged; the experiment is
  `[PENDING — supervisor]`:** NASIM alarm → randomized spray arm (block randomization), with
  lockout, gates and daily caps; OFF by default. Details §11–12 and `firmware/BRINGUP.md` §16.
  MAIN 2026-11-22: **arms 0/30/50/70/100 % kept for now; after the bucket test, drop every arm
  below the measured `PUMP_D_MIN`** (`ARMS` command). **Limits stay `[ASSUMPTION]` until the
  first real week:** spray 60 s, lockout 15 min, G ≥ 400 W/m², bat_V ≥ 12.2 V, 12 events and
  900 s spray per day.
- **γ = literature value + sensitivity** (decision MAIN, 2026-11-21): central −0.40 %/°C
  (assumed, never "measured"), sensitivity range −0.30 to −0.50 %/°C (`docs/paper/02` §9;
  `config.GAMMA_LIT`, `GAMMA_LIT_RANGE`). The supervisor
  **declined** the I-V tracer loan: no measured γ. The power cost of a spike is γ·ΔT_cell,
  never read from logged power (the charge controller does not hold the MPP).
  `[OPEN]` read at least two primary γ sources in full before the paper is written (§6).
- **Rig:** BANINUAN 100 W (listing: Vmp 18 V, Imp 5.55 A, Voc 21.5 V, Isc 5.88 A), stand fixed
  at ≈ 20° facing south. Front-surface spray from **a hose capped at its end, fixed along the
  module's top edge, with drilled holes** (supervisor, 2026-11-21; the misting-nozzle kit is
  rejected), 12 V R385-type pump, YF-S401 flow sensor, RO water.
  **Site not chosen** (sun all day, water, socket, ideally Wi-Fi); nothing is ordered until it is.
- **Logger board:** perfboard first (logging by end of November); custom PCB optional in December
  (KiCad rev 0.2 placed, not routed). 12 V 5 A adapter; fuses 4 A / 2 A / 1 A slow; 1N5822;
  P6KE18CA; pump MOSFET AO3400A with 10 kΩ gate pull-down; RS485 auto-direction module.

## 3. Pins (ESP32-WROVER, Freenove) — `firmware/PINMAP.md`, `pv_config.h`

| GPIO | Use | Notes |
|---|---|---|
| 21 / 22 | I2C SDA / SCL | 0x57 EEPROM, 0x68 DS3231, 0x70 PaHub, 0x76 BME280; INA226 0x41 per PaHub port (0 panel, 1 pump/battery → `bat_V`) |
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
- **CSV v3** (2026-11-21): `bat_V` appended (battery V from the pump/battery INA226, every row).
  Analysis: `charge_limited` = 1 where `bat_V` ≥ `config.CHARGE_LIMIT_V` (13.7 V
  `[ASSUMPTION]`) for more than 2 rows in a row.
- **`LOAD C` | `LOAD R`** serial command: what the module feeds, kept in NVS across reboots,
  an event per change and per boot, written in `load_mode` on every row (default controller).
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
| `control-loop` | `integration` + the control-loop PROPOSAL (7 commits, §11) | merge into `integration` only after the supervisor's OK |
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

**Daily mode (BRINGUP §15):**
- **Night energy risk:** a lamp that is always on can flatten the 9 Ah battery overnight, and
  the logger runs from the same battery. Decide lamp power and whether it may follow the
  controller's low-voltage cut-off or a timer at night (supervisor).
- `CHARGE_LIMIT_V` from the controller manual (absorption/float voltage); battery fuse rating;
  whether the controller is common-positive or common-negative; the `bat_V` reference point.
- Spray hose: hole diameter, spacing, position (bucket test §14 checks the coverage).

**Decisions / actions:**
- Supervisor: confirm the paper focus (detection + flow-rate control) and the event-triggered
  randomized spray experiment (branch `control-loop`)
- After the bucket test: set `PUMP_D_MIN` and `PUMP_I_DRY_A` (AUTO is refused while an arm is
  below `PUMP_D_MIN`; the assumed 0.20 A dry current is above the twin pump's ≈ 0.17 A at 30 %,
  simulation), then `ARMS` without every arm below the measured `PUMP_D_MIN` (MAIN 2026-11-22)
- After the first real week: revisit the control-loop limits (spray 60 s, lockout 15 min,
  G_MIN, BAT_MIN, caps) — all `[ASSUMPTION]` until then
- Spray days run on the charge controller: a full battery cuts the module current and heats the
  module (`charge_limited`); keep the battery below full on spray days `[OPEN]` (lamp power)
- Asim: tell the team the load plan (daily controller + battery + lamp, every day; the resistor
  mode is dropped)
- Choose the site; then buy Stage 1 parts locally
- `paper/main.tex`: 6 places still describe the PWM load / measured γ (marked `\todo`); rewrite
  after MAIN agrees the text
- γ `[OPEN]`: read at least two primary γ sources in full (Kaldellis et al. 2014 + one
  independent outdoor study; datasheets of comparable 36-cell mono modules only as "typical
  values") before the paper is written; the decided range stays unless they contradict it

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

## 9. Last task (2026-11-21 late, Workshop): daily load, bat_V, LOAD C/R

Three commits on `integration`: (1) `bat_V` every row, CSV v3, `charge_limited` in the analysis;
(2) `LOAD C` | `LOAD R` (NVS, events, `load_mode` column); (3) docs — BRINGUP §12 recast as
spray-test days only, new §15 daily mode, perforated-hose spray in §13/§14, this file,
CLAUDE.md, PINMAP. Checked: ESP32 builds 11/11 OK (logger 549 278 B flash = 41 %, 35 600 B RAM
= 10 %); PC tests 511 passed, 1 skipped. Nothing run on a board.

## 10. Last task (2026-11-22, Workshop): γ range decided

MAIN decision (2026-11-21): γ central −0.40 %/°C, sensitivity −0.30 to −0.50 %/°C (the repo's
values; no code change). §2 and §6 of this file and `docs/paper/02` §9 updated; the mismatch
note is closed; new open item: read two primary γ sources in full before the paper.

## 11. Last task (2026-11-22, Claude Code cloud session): control loop — PROPOSAL

**Branch `control-loop`** (from `origin/integration`; `integration` untouched; not merged).
Everything is OFF by default and nothing here is a decision until the supervisor agrees.
One commit per step:

1. **Modes** `CTRL OFF` (default) | `MANUAL` (typed PUMP commands only; the bucket test now
   types `CTRL MANUAL` first, BRINGUP §14) | `AUTO`. NVS key `ctrl_mode`, an event per change
   and per boot, `ctrl_mode` column (**CSV v4**). AUTO only with `ENABLE_PUMP 1`, never in the
   bucket build; the normal `logger` build is unchanged in behaviour (no pump).
2. **Randomized arms** `ARMS` (default 0/30/50/70/100 %): block randomization, block order =
   f(seed, block), seed/block/position in NVS (`ctrl_state`); arm used up before the pump runs;
   AUTO refused while an arm is below `PUMP_D_MIN`. Spray `CTRL_SPRAY_S` 60 s `[ASSUMPTION]`.
3. **Gates and safety**: lockout 15 min, G ≥ 400 W/m², bat_V ≥ 12.2 V, pump not tripped, flow
   sensor answering, daily caps 12 events / 900 s (all `[ASSUMPTION]`, `pv_config.h`); gates
   checked before the arm is drawn and blind to it; pump trip or no flow ends an event;
   marker in AUTO tags the next alarm `controlled`.
4. **Logging**: `event_id`, `arm` on every row (**CSV v5**); `/ctrl_events.csv` (one line per
   event, per skipped alarm with its reason, per event cut by a reboot) through the same
   card/LittleFS store as the rows.
5. **Simulation** (`control/sim.py`, SYNTHETIC): twin plant + the firmware's own C code
   (NASIM, pump protection, controller). Shown: arms balanced after 50 events, arm 0 never
   pumps, lockout catches NASIM's re-heat alarm ≈ 10 min after each spray, caps and gates stop
   spraying, a pump fault ends the event, a reboot mid-event keeps the balance.
6. **Analysis** (`control/analyze.py`): per event temperature drop (main outcome) and its
   difference from arm 0, net energy (γ in `LOAD C`, measured power in `LOAD R`), litres; per-arm
   table and figure, labelled SYNTHETIC (`docs/control/per-arm-synthetic.md`).
7. **Docs**: `firmware/BRINGUP.md` §16 (AUTO in the field), this file.

Checked after step 6 (docs only in step 7): ESP32 builds 11/11 OK, no own warnings (logger
557 478 B flash = 42 %, 36 024 B RAM = 10 %; logger_pump 572 817 B / 36 224 B; logger_bucket
572 997 B); PC tests 587 passed. Built and tested on Linux (arduino-cli 1.6.0, esp32 core
3.3.8; Python 3.13 with requirements-lock.txt). **Nothing run on a board.**

**For MAIN** (paste):
- Control-loop proposal on branch `control-loop`, off by default, pending the supervisor.
- AUTO cannot run until the bucket test sets `PUMP_D_MIN` and `PUMP_I_DRY_A` (the 30 % arm).
- Simulation (synthetic): the lockout is needed — NASIM alarms again on the module's re-heat
  ≈ 10 min after each spray; without it the re-heat would start new events.
- Simulation (synthetic): at the fixed 3 Ω resistor the measured power barely responds to
  cooling; on spray days the energy result must come from γ (literature range).
- CSV is now v5 on that branch (`ctrl_mode`, `event_id`, `arm`) + `/ctrl_events.csv`.

## 12. Last task (2026-11-22, Claude Code cloud session): MAIN decisions of 22 Nov, branch `control-loop`

1. **Resistor test mode dropped; daily mode only.** Firmware: `LOAD C | LOAD R` kept, R marked
   unused (comments, Serial text, `pv_config.h`); BRINGUP §12 marked DROPPED, §2/§10/§13/§15/§16
   updated; SCADA tag text; `config.py` note.
2. **Main outcome = temperature drop; power gain γ-based everywhere.** `control/analyze.py`: the
   measured-power method and the fitted irradiance exponent removed; the gain is
   |γ| · 100 W · G/1000 · cooling, central −0.40 %/°C with the −0.30…−0.50 range. The
   simulation now runs in daily mode (`load_mode = controller`). Synthetic per-arm result
   regenerated (`docs/control/`).
3. **Control loop:** arms 0/30/50/70/100 % kept; drop arms below the measured `PUMP_D_MIN`
   after the bucket test; limits stay `[ASSUMPTION]` until the first real week (§2, §6,
   BRINGUP §16). No code change needed for this (the `ARMS` command does it).
4. `PROJECT_STATE.md` (repo copy) gained a §0 with these decisions. The master §0 is in the
   claude.ai project: **update it there by hand** (text in the For MAIN below).

Nothing merged. Checked: see the commit message (builds and PC tests). Nothing run on a board.

**For MAIN** (paste into PROJECT_STATE §0):
- Load: daily mode (charge controller + battery + lamp) is the only mode, spray days included;
  resistor test mode dropped; `LOAD C|R` kept in firmware, R unused.
- Outcome: main outcome = temperature drop; power gain γ-based everywhere (literature γ −0.40,
  range −0.30…−0.50 %/°C); net energy = γ-based gain − measured pump energy.
- Branch `control-loop` (not merged; experiment pending the supervisor): CTRL OFF/MANUAL/AUTO,
  randomized arms 0/30/50/70/100 % (drop arms below measured `PUMP_D_MIN` after the bucket
  test), lockout 15 min, G ≥ 400 W/m², bat_V ≥ 12.2 V, caps 12 events / 900 s per day, spray
  60 s — all `[ASSUMPTION]` until the first real week. CSV v5 (`ctrl_mode`, `event_id`, `arm`)
  + `/ctrl_events.csv`.
- New open point: on spray days a full battery makes the controller cut the module current
  (false heating, `charge_limited`); decide how to keep the battery below full (lamp power).

## 13. Work since 22 Nov (2026-11-28 → 2026-12-05, Claude Code) — merged into local `main` 2026-12-06

No MAIN decision in this period is recorded in the repo; §2 is unchanged. `main` is still at
2026-11-15. **Merged 2026-12-06 into local `main` (NOT pushed):** fast-forward to `dl-readiness`, then
`neon-audit-dl`, `twin-makkah`, `bench-v1`, `hybrid-v2` (`dl-benchmark` inside it); every other
branch of the table was already inside these. Backup tag `backup/main-pre-merge-2026-12-06`.
One conflict, `docs/PREREGISTRATION.md`: Hybrid v2 renumbered §13 → §14 (text unchanged,
numbering erratum in the file). Tests after the last merge: 726 passed, 1 skipped.
Branch `control-loop` (§2) is not in this local repo and is not touched. Push: **to confirm (MAIN)**.

| Branch | Date | What | Report |
|---|---|---|---|
| `neon-audit` | 11-28/29 | Engineering audit: firmware pump-safety hardening, NVS AUTO recovery, T_encl logged (CSV v6), ingest masks DS18B20 sentinels / bad PYR20, pre-registration protocol, new baselines (dG/dt, short slope), resistor-mode docs marked outdated, bench checklist | `docs/NEON_AUDIT.md`, `docs/BENCH_CHECKLIST.md` |
| `transfer-sandia` | 12-01 | Sandia PSEL 2020 real data ingested; zero-retraining 1-min benchmark; natural spike rates by month/cause | `docs/TRANSFER_SANDIA.md` |
| `nasim-real-train` | 12-01 | NASIM-GBT trained on real Sandia data (val-tuned, test scored once); C export, ESP32 footprint, PC-vs-C parity checked | `docs/REAL_TRAIN_SANDIA.md` |
| `nasim-cause-size`, `nasim-v1-freeze` | 12-02 | Cause/size models (Time-GBT excluded from firmware: negative result); nasim-v1.0 frozen with SHA-256; Makkah evaluation pre-registered; learning curve and alarm timing | `docs/CAUSE_SIZE_SANDIA.md` (both); `docs/LEARNING_CURVE_AND_TIMING.md` (`nasim-v1-freeze` only) |
| `dl-benchmark`, `hybrid-v2` | 12-02 | DL (GRU, 1D-CNN) on Sandia, PC only; hybrid experiments A–D — all verdicts negative | `docs/DL_BENCHMARK_SANDIA.md`; `docs/HYBRID_V2_SANDIA.md` (`hybrid-v2` only) |
| `twin-makkah` | 12-02 | Makkah climate mode in `control/sim.py`, monthly metrics [SIM] | `docs/TWIN_MAKKAH.md` |
| `bench-v1` | 12-02 | PYR20 RS485 diagnostic sketch | `docs/PYR20_DIAG.md` |
| `jeddah-transfer` | 12-03/04 | Jeddah cross-site test (pre-registered, TEST year scored once) | `docs/JEDDAH_TRANSFER_REPORT.md` |
| `dl-readiness` | 12-05 | Fair DL vs NASIM test: DL does not beat NASIM on either site; the gap is mainly the amount of data; Neon audit wording fixes; 705 passed / 1 skipped | `docs/DL_READINESS_REPORT.md`, `handover/06-neon-fixes.md` |

Still open: §6 unchanged (no bench test, site not chosen). "Before H4" items:
`docs/known-issues.md`. Running log: `docs/progress.md`.

## 14. Last task (2026-12-20, Claude Code cloud session): Campaign 1 readiness dry run

SYNTHETIC days written by the firmware's own C logger code went through SCADA (serial + folder),
alarms, the pvlib baseline and the daily report. Six SCADA-side bugs fixed (85 °C / -127 °C stored
as temperatures, probe_flag ignored, torn line kept, replay crash on damaged bytes, NUL-padded row
lost, battery/box/probe columns missing from the historian); firmware untouched. Details:
`handover/13-campaign1-dryrun.md`; open risks: `docs/known-issues.md`.

**For MAIN** (paste): Campaign 1 dry run done on synthetic data: the chain logger file → SCADA →
alarms → daily report holds on a good day, a missing hour, a probe stuck at 85 °C, a damaged card and
a midnight rollover with the card out. Six SCADA bugs fixed, two new alarms (TEMP_SENTINEL,
PROBE_FAULT). Decided by Asim 2026-12-21: offline detectors use the mean of the good probes when at
least 3 of T1..T5 are good, else stop; such rows are marked degraded and counted in the daily report.
2026-12-22 (handover/14): the ESP32's detectors follow the same rule (stacked PR on PR #6); SCADA
tile on the good probes; T6/T7 masked. Not flashed: bench check BRINGUP §17 row 5b.

## 15. Last task (2026-12-21, Claude Code cloud session): logger field audit — report only

Branch `claude/fervent-bell-op5q3g` (from `main` d3b2085). **No code changed.**
`docs/LOGGER_FIELD_AUDIT.md`: every way the logger can lose data, freeze or write wrong values
in a multi-week outdoor campaign, ranked, with file, line and a suggested fix (4 High,
6 Medium, 13 Low). Found by reading the code and the pinned libraries and by PC simulation
(`[SIM]`); nothing run on the board. Handover: `handover/15-logger-field-audit.md`.

**For MAIN** (paste):
- Logger audit done (report only). Four High items before an unattended campaign:
  (1) no low-battery behaviour — the card is written until the supply collapses (ties to the
  open night-energy item); (2) time — an RTC status read that fails can leave every row
  undated until a reboot, there is no fallback after a power cut with a weak RTC cell, and a
  stopped clock is accepted; (3) marker presses — about 10 % lost and a 3-press code logged as
  another code in 16.5 % of simulated trials (default build); (4) nothing in the field shows a
  failure, and the buffer covers about 10–11 h.
- Decisions needed: lamp power / battery cut-off (supervisor); a pin for a status LED.
