# Phase 0 bring-up checklist

One device at a time: wire it, flash its test sketch, compare with "correct output",
then move on. Pins: [PINMAP.md](PINMAP.md). Example output lines below show the FORMAT
only — they are not measurements.

## Before logging

1. Set the RTC to UTC: flash `tests/ds3231`, close the serial monitor, then run
   `.venv/Scripts/python firmware/tools/set_rtc.py COM3` (step 2).
2. Confirm the RTC reads UTC: the ds3231 test must print Makkah time **minus 3 h**, matching
   `python -c "import datetime as d; print(d.datetime.now(d.timezone.utc))"` to the second.
3. Flash the logger and press the marker button once: Serial shows
   `# marker (panel_cleaned): <date>,<HH:MM:SS.mmm>,<millis>,…` with a UTC time, and `/markers.csv` gains that row
   (step 9).
4. **INA226 reset check (new 2026-11-13, not done yet):** the panel INA226 driver now resets
   the chip every time it starts it. Run step 4a below once with the logger that will go
   outdoors, before it goes.
5. Temperature sensors: water bath, `T_ROM` filled in (section 5), and written down with a photo which number sits
   where on the module.
6. Button check (section 9) and fault test: unplug a sensor, the hub, the card
   (`docs/paper/13-logger-robustness.md` section 9, about 30 min).
7. **USB check `[OPEN]`, 1 minute.** Outdoors the 5 V converter feeds the board; for the daily check a laptop is
   plugged in as well. Nobody has checked yet whether our board may have both. (Espressif says for its own
   ESP32-DevKitC: one supply at a time, or the board or the supply can be damaged.) Converter on, USB cable in the
   board, its other end free: hold a 1 kΩ resistor across the two **outer** contacts of the USB-A plug and measure the
   voltage over it `[REC]` (without the resistor the meter can show a few volts that are only leakage).
   Below 0.5 V: the board lets nothing back into the cable, so the laptop may be plugged in while the converter runs.
   More: **never plug the laptop in while the converter feeds the board**; read the card instead (doc 05 §2a). Write
   the result here.
8. Clear the bench data away: copy the whole card to `data/raw/bench_<date>/`, check that the copy opens, then delete
   the files on the card. Otherwise the button presses made on the bench that day are counted as the first lines of
   the first log sheet.
9. Spare card: let a second one run in this logger for a few rows, look at the rows on a PC, empty it, and write `card1` and
   `card2` on the two. The spare one goes along on every visit (doc 05 §2).
10. First evening outdoors: read two rows (doc 05 §2a). Do not wait a week for the first look.

## Soiling: cleaning schedule and markers (short form)

Full protocol and log sheet: `docs/paper/05-daily-logging-and-cleaning.md`.

- **Schedule `[ASSUMPTION]`:** module glass and PYR20 dome, once every day before 07:30
  local. Distilled or RO water, microfibre cloth, no detergent; dome wiped damp, then dry.
- **Markers:** press the button before and after every cleaning: two rows in
  `/markers.csv`, two lines on the day's sheet (`cleaning start`, `cleaning end`).
  A skipped day: write "not cleaned".
- **Dust storm:** press the marker when it is noticed and write `dust storm`. Do not
  clean in the middle of the day; clean the next morning as usual.
- **In the analysis:** days after a `dust storm` line are flagged until the next cleaning,
  and the power per irradiance at midday is compared before and after each cleaning
  (`soiling_check.csv`). A check only: soiling is not a topic of the study.

## Build and flash

```bash
python firmware/build_all.py                 # compile everything (no flashing)
arduino-cli upload -p COM3 --input-dir out/firmware_build/ds3231 firmware/tests/ds3231
arduino-cli monitor -p COM3 -c baudrate=115200
```

`build_all.py <name>` builds only the sketches with that name in theirs; each build lies in
`out/firmware_build/<name>`, so every upload needs its `--input-dir`. The logger needs the NASIM include paths, so
always build it that way, then
`arduino-cli upload -p COM3 --input-dir out/firmware_build/logger firmware/logger`.

Every sketch drives the pump (GPIO32) LOW first, then the two outputs reserved for Stage 2 (GPIO33, GPIO14). Even so, fit
the 10 kΩ gate pull-down before connecting the pump MOSFET.

Build switches in `pv_config.h`: `ENABLE_PUMP 0` and `HAS_FLOW 0` — the pump and the flow
sensor are not driven or counted until the bucket test (§11; build-checked as `logger_pump`);
`HAS_ANEMOMETER 0` — no anemometer in this phase, so the logger writes `NaN` in the wind
column. The PV load (decision 2026-11-21, supervisor; MAIN 2026-11-22): a PWM charge controller
with the 12 V 9 Ah battery and a 12 V lamp (§15), **every day — the only mode**. The fixed
≈ 3 Ω resistor test mode (§12) is **dropped**. The logger controls no load: `LOAD C` (default)
sets `load_mode = controller` on every row; `LOAD R` is kept in the firmware but unused. `D` and
`sweep_id` stay `NaN` and `0` (the PWM measurement load was removed on 2026-11-21).

### Pinned build environment (every `sketch.yaml`)

| Item | Version | Used for |
|---|---|---|
| arduino-cli | 1.4.1 | build tool |
| esp32:esp32 core | 3.3.8 | board support (FQBN esp32:esp32:esp32wrover) |
| RTClib (Adafruit) | 2.1.4 | DS3231 |
| Adafruit BME280 Library | 2.3.0 | BME280 |
| Adafruit BMP280 Library | 3.0.0 | BMP280 fallback |
| Adafruit Unified Sensor | 1.1.15 | dependency of the two above |
| Adafruit BusIO | 1.17.4 | dependency of RTClib / Adafruit sensors |
| INA226 (Rob Tillaart) | 0.6.6 | INA226 |
| OneWire | 2.3.8 | 1-Wire bus |
| DallasTemperature | 4.0.6 | DS18B20 |
| PvDaq (this repo) | 0.1.0 | our drivers, `firmware/libraries/PvDaq` |

SD, SPI, Wire and the ADC come with the ESP32 core. Modbus RTU and the PaHub are
written by hand (no library).

## Order

Any I2C device that is not found: flash `tests/i2c_lines` first. It reports, without any
I2C traffic, whether SDA/SCL have pull-ups, float, are held low, or are shorted together.

1. I2C level check (before any I2C wiring) → 2. DS3231 → 3. BME280 → 4. PaHub + INA226 →
5. DS18B20 → 6. microSD → 7. PYR20 Modbus → 8. PYR20 analog → 9. button → 10. logger.

---

## 1. I2C logic level (supervisor's "I2C converter")

Power the PaHub from 5 V with nothing else connected. Measure SDA→GND and SCL→GND.

| Reading | Action |
|---|---|
| ≈ 3.3 V | Connect PaHub SDA/SCL directly to GPIO21/22. |
| ≈ 5 V | Use a bidirectional 3.3 V ↔ 5 V I2C level shifter between the ESP32 and the PaHub. GPIO pins are not 5 V tolerant. |

Do the same for each M5 unit if it is ever wired without the PaHub.

## 2. DS3231 RTC — `tests/ds3231`

| Module pin | ESP32 |
|---|---|
| VCC | 3.3 V |
| GND | GND |
| SDA | GPIO21 |
| SCL | GPIO22 |
| SQW, 32K | not connected |

Set the time: run the sketch, close the serial monitor, then
`.venv/Scripts/python firmware/tools/set_rtc.py COM3` (UTC from the PC clock). The RTC holds
UTC; every logged timestamp is UTC, and the logger adds +3 h (Makkah) only for NASIM's inputs.

Drift record: before it sets the clock, the script asks the sketch for the RTC time
(command `NOW`, answered at the RTC's second edge) and appends one line to
`firmware/tools/rtc_set_log.csv`: the offset RTC − PC and, from the second run on, the
drift in s/day and ppm since the previous setting. During the campaign compare the clock once a week by eye (doc 05
§6) and set it again only if it is more than 5 s off: setting it needs the ds3231 test sketch flashed, then the logger
flashed again. Commit the log file. Expect below ≈ 0.3 s/day (datasheet); an older ds3231 sketch without `NOW`
still sets the clock, and the log line says the offset was not measured.

Correct output: one line per second, the seconds counting up, die temperature near room
temperature, and no "time not set" note after setting.
`2026-11-05 14:30:01  die 27.25 C  [ok]`

| Symptom | Likely cause |
|---|---|
| `not found (no ACK at 0x68)`, scan shows nothing or a stray address (e.g. 0x0A) | Flash `tests/i2c_lines`. "HELD LOW" on both lines = module VCC not powered (its pull-ups then pull the lines to 0 V) or lines on GND; "FLOATING" = wire not on GPIO21/22. Seen on our bench 2026-11-05: module VCC unpowered. |
| `not found` but i2c_lines shows "external pull-up present" | SDA/SCL swapped |
| `time not set` after every power-up | Backup cell flat or missing. This board charges its cell → use an LIR2032, not a CR2032 (CLAUDE.md) |
| Time drifts by seconds per day | Not a DS3231 (fake chip) or bad crystal: compare with internet time after 24 h |

The module's AT24C32 EEPROM also answers at 0x57. That is normal.

## 3. BME280 — `tests/bme280`

| Breakout pin | ESP32 |
|---|---|
| VIN / VCC | 3.3 V (check the breakout: some have a regulator and accept 5 V) |
| GND | GND |
| SDA | GPIO21 |
| SCL | GPIO22 |
| SDO (if present) | GND → 0x76, 3.3 V → 0x77 |
| CSB (if present) | 3.3 V (selects I2C) |

Correct output: `chip ID 0x60 -> BME280`, then T within about 1–2 °C of a reference
thermometer, RH plausible, P a few percent below 1013 hPa (it depends on the site's
altitude and the weather; compare with a nearby weather station).

| Symptom | Meaning / cause |
|---|---|
| `chip ID 0x58 -> BMP280 (NO humidity sensor)` | The seller shipped a BMP280. The humidity column will stay empty; buy a real BME280 if humidity is needed. |
| `unknown chip ID 0x61` | A BME680 |
| `not found` | Wiring, or CSB floating on a 6-pin board |
| T a few degrees high | Self-heating or heat from the board/enclosure: mount it in the radiation shield, away from the ESP32 |

## 4. PaHub + 2× INA226-10A — `tests/ina226`

| Connection | Detail |
|---|---|
| ESP32 → PaHub input port | HY2.0-4P: black GND, red 5 V, yellow SDA → GPIO21, white SCL → GPIO22 (through the level shifter if step 1 said so) |
| PaHub port "0" (= chip channel 0) | INA226-10A **panel** unit |
| PaHub port "1" (= chip channel 1) | INA226-10A **pump / battery** unit, in the battery + line that feeds the buck and the pump: the logger reads its bus voltage at every row as `bat_V`; its current is the pump protection's input with `ENABLE_PUMP` 1 |
| Panel unit current path | In the module's + wire **between the module and the charge controller's PV + terminal** (daily, §15), or between the module and the resistor (spray days, §12) |

First test with a bench supply and a resistor (for example 12 V across a power resistor),
not with the panel.

Correct output:
- The scan lists the PCA9548A's 8 chip channels (0–7); port "n" is channel n (bench check
  2026-11-05). Upstream devices (0x70, and 0x68/0x57 when the RTC is connected) appear on
  every channel.
- The scan shows `0x70` on the main bus, `0x41` on channel 0 (and on channel 1 if the pump unit
  is plugged in), and nothing at 0x41 on the main bus. With `ENABLE_PUMP 0` only the panel unit
  is started and printed.
- Plug and unplug Grove cables with USB disconnected: hot-plugging glitched the bus on our bench,
  and a half-seated cable made one unit disappear from the scan.
- `IDs 0x5449 / 0x2260`; `current LSB 500.0 uA`. The INA226 library rounds 10 A / 32768 = 305 µA
  up to a round value; nothing is lost, because the shunt ADC step is 2.5 µV ÷ 5 mΩ = 0.5 mA
  (TI datasheet: shunt-voltage LSB 2.5 µV). Bench check 2026-11-05: 500 µA, as expected.
- With no current flowing, I ≈ 0 A (a few mA of offset is normal). Bus V should match a
  multimeter within about 1 %. The current sign is positive in the intended direction.

| Symptom | Cause |
|---|---|
| Only one 0x41, or 0x41 on the main bus | A unit plugged into the wrong port, or two channels selected at once |
| `IDs are not TI INA226` | Not an INA226 at that address |
| Current negative | Current path wired backwards: swap the two current leads. Always on the **pump** unit: with a minus sign a healthy pump is stopped as a dry run after 13 s |
| Bus V 0 while current flows | **TODO:** check which terminal the M5 unit senses VBUS on (not stated in the M5 docs) |
| Readings stuck or noisy | Default conversion time and averaging (not yet chosen; **TODO** from the TI datasheet, PROJECT_STATE §4) |

### 4a. INA226 reset check — with the logger as flashed for the field

Why: since 2026-11-13 `PvIna226::begin()` writes the chip's reset bit before it writes the
calibration (so that the chip always converts continuously, even if an earlier test left it
in single-shot mode, as the pump protection uses it). This runs in today's logger at every start and at the row after
every failed read of the unit (since 2026-11-21; before: every 60 s). It compiles; it has **not been run on the board**. A reset that went
wrong would show as voltage that never changes, or as current and power stuck at 0.

Set-up: bench supply 12 V, current limit 2 A, a power resistor that draws ≈ 0.5–1 A, the
panel unit in the + lead, a multimeter for V at the unit and one in series for I.
Flash the logger (`build_all.py logger`, upload from `out/firmware_build/logger`).

| # | Do | Correct result |
|---|---|---|
| 1 | Read three rows (30 s). | `voltage` within ≈ 1 % of the meter; `current` within ≈ 1 % of the meter and **not 0**; `power` ≈ V × I; `status` without bit 16 (`PANEL_FAIL`). A current of exactly 0 with a correct voltage = the calibration was lost in the reset |
| 2 | Change the supply to 9 V, wait two rows, back to 12 V. | The rows follow within one row (10 s). Values that do not move = the chip is not converting |
| 3 | Press the ESP32 reset button (the unit stays powered). Repeat 1. | Same values as before the reset |
| 4 | Unplug USB and the supply, wait 5 s, power up again. Repeat 1. | Same values |
| 5 | The case the reset was added for: a unit left in single-shot mode. The sketch that did this (`tests/load_bench`) was removed with the PWM load on 2026-11-21; after the bucket test, repeat this step with the pump unit: `logger_pump`, `PUMP 60`, `PUMP OFF`, then flash the default logger **without removing power** and move that unit to port "0". Repeat 1 and 2. | Rows are correct and follow the supply. If they are frozen, the reset does not work |
| 6 | Re-start path: while the logger runs, pull the panel unit's Grove cable, wait two rows, plug it back. (Hot-plugging glitched the bus on our bench once: if other devices drop out, note it and power-cycle.) | Rows without the unit: empty `voltage,current,power`, `status` with bit 16, `sens_fail` with 1024 (INA226) and `f_ina` counting. First row after plugging back: values as in 1, bit 16 gone, and **`current` not 0** (the unit was re-powered: the calibration must have been written again) |
| 7 | Flash `tests/ina226`. | Still `IDs 0x5449 / 0x2260` and `current LSB 500.0 uA`; values update every second |

Record date, meter model, and the rows of steps 1–6. Steps 1–4, 6 and 7 must pass before the
logger is installed outdoors; step 5 needs the pump, so it follows after the bucket test. If one fails: do not
deploy; the fix is to remove the
`ina_.reset()` line in `pv_ina226.cpp` (the logger then behaves as before 2026-11-13) and
report it.

Range: ±10 A and 0–30 V bus (M5 docs). The 100 W module's Voc is 21.5 V and Isc 5.88 A,
inside the range. The unit sees only the module's current, at most I_sc, with the controller
(§15). With a PWM controller that current is chopped when the battery
is full; the unit's conversion averages it (`[EST]`: the controller's PWM frequency is not
known — read the manual).

## 5. DS18B20 ×5 (+ water/tank) — `tests/ds18b20`

| Cable wire (typical) | ESP32 |
|---|---|
| Red | 3.3 V |
| Black | GND |
| Yellow (sometimes white) | GPIO4 |
| **4.7 kΩ** | between GPIO4 and 3.3 V. The resistor that was ordered is 4.7 Ω, the wrong part: buy 4.7 kΩ. |

Correct output: every sensor listed with `CRC ok`. Genuine Maxim parts read
`28-xx-xx-xx-xx-00-00-xx` ("pattern ok"). Temperatures update every second in 0.0625 °C
steps, and all sensors agree within about 0.5 °C in the same air.

Cross-calibration: all sensors in one stirred water bath (2–3 temperatures if possible),
log for 10 min each, compute per-sensor offsets. Then copy each mounted sensor's ROM
into `T_ROM` in `logger/logger.ino` (T1..T5 = positions on the back sheet, T6 and T7 = the
two further probes). The logger also prints every ROM at boot and appends the list to
`/rom_scan.txt` on the card; a ROM that is in no `T_ROM` row is printed as a ready-made
row to paste (`NOT in T_ROM -> {0x28, ...}`).

**One command: `ROMS`** (since 2026-11-21). With the logger
running, type `ROMS` in the serial monitor (`arduino-cli monitor -p COM3 -c
baudrate=115200`, then `ROMS` + Enter). It scans the bus, reads every probe once and
prints the whole `T_ROM` statement between `// ---- T_ROM block ...` and
`// ---- end of T_ROM block ----`: copy the lines from `static const uint8_t T_ROM` to
`};` over the `T_ROM` statement in `logger/logger.ino`. Rows already filled keep their
place; new probes fill the empty rows in bus order and are marked **`position NOT
checked`**: the scan cannot know where a probe is mounted. To tie each row to its
position, hold one probe in your hand for ~30 s and type `ROMS` again: its row shows the
warmest temperature; move that line to its row (T1..T5 = back-sheet positions, T6 and T7
= the two further probes), and repeat. ROMs with a bad CRC are never
placed (a `// not placed:` note says why). Then flash again.
**The rows must be filled in before
logging:** since 2026-11-21 a column is the probe with the ROM of its row and nothing
else. A row left at zero gives an empty column (and, for T1..T5, status bit 32 and no
detector); the logger never falls back to the bus-scan order.

| Symptom | Cause |
|---|---|
| `no sensor` | Pull-up missing (or the 4.7 Ω part fitted!), DQ on the wrong pin |
| Some sensors missing on a long cable | Weak pull-up on long cables: try a lower value (for example 2.2 kΩ) after checking the total cable length |
| `-127` → empty / "no valid reading" | Contact or cable fault |
| Exactly 85.0 → treated as invalid | The power-on value of the register (Maxim datasheet): the conversion did not run. Often a supply problem in parasite mode; use 3-wire (powered) mode. |
| "LIKELY CLONE" | Bytes 5–6 are not 00-00. The sensor still works; keep it in the calibration and note it. Clones can show larger offsets or self-heating. |

## 6. microSD — `tests/sdcard`

| Module pin | ESP32 |
|---|---|
| VCC | 5 V if the module has a regulator (AMS1117) and level shifter, which most "Micro SD card adapter" boards have; 3.3 V if it has none. **Check the board before powering it.** |
| GND | GND |
| CS | GPIO13 |
| SCK | GPIO18 |
| MOSI | GPIO23 |
| MISO | GPIO19 |

The card goes into this separate board. The ESP32 board can have a slot of its own (Freenove's pin plan V3.0 shows one, on
GPIO2, 14 and 15): the logger does not use it. Leave it empty and tape over it.

Card: FAT32 (or FAT16 on small cards), ≤ 32 GB. Our bench card: 1 GB SDSC, shown as 960 MB.
Recommended: a 10 kΩ pull-up from CS (GPIO13) to 3.3 V, so the card stays deselected while
the ESP32 resets (see the first-mount note below).

Correct output: `card SDSC` or `SDHC/SDXC, N MB (mounted on attempt 1 or 2)`,
`write/read test: PASS`, then `append ...: ok` every 5 s. Pull the card: the next append shows a
failure, and after reinserting it mounts again.

No PC card reader? A card with no valid FAT volume can be formatted from the ESP32: run this
test and type `FORMAT` in the serial monitor. It ERASES the card, and only acts when the mount
fails with "no valid FAT volume" (a readable card is never touched). Used once on 2026-11-05.

First mount after a reset (bench 2026-11-05): with the card staying powered, the first mount
after an ESP32 reset failed in alternating resets, then in every reset; a second attempt
always worked (14/14). The driver therefore retries once after 100 ms. Suspected cause, not
proven: CS floats during the reset. A CS pull-up should make attempt 1 succeed.

| Symptom | Cause |
|---|---|
| `mount failed` | exFAT / NTFS format, card > 32 GB, wiring, or a module without a regulator fed from 5 V |
| Debug log `f_mount failed: (13) There is no valid FAT volume` | The card answers (wiring OK) but has no FAT file system: format it (FAT32/FAT), or use `FORMAT` above. Build with `--board-options DebugLevel=debug` to see this log. |
| Works on USB power, fails in the field | Supply dips during writes: add 100 µF near the module |
| MISO shared with another SPI device | Some adapters' level shifters do not release MISO. Keep the SD alone on this bus. |

## 7. PYR20 Modbus — `tests/pyr20_modbus`

| Connection | Detail |
|---|---|
| PYR20 red (V+) | 5–12 V (manual: 3.9–30 V DC) |
| PYR20 black (G) | GND, common with the ESP32 |
| PYR20 yellow (RS485 A / T+) | MAX3485 module A |
| PYR20 white (RS485 B / T−) | MAX3485 module B |
| MAX3485 VCC / GND | 3.3 V / GND (MAX3485 is a 3.3 V part; check the module) |
| MAX3485 TXD (DI) | GPIO25 |
| MAX3485 RXD (RO) | GPIO26 |

Wire colours are from the INFWIN manual for the RS485-only version. **TODO:** our unit is
the dual-output version (RS485 + 0–2 V); read the colours on its label or tag.

Correct output:
- `CRC self-test`: three `PASS` (frames from the manual). This runs without the sensor.
- `settings: address 1, baud code 3 (3 = 9600) ...`
- `FC 4: SR raw N -> N W/m2 [ok]` and the same value with FC 3. RX frame
  `01 04 02 hh ll crc crc`. Indoors N is small; shade the sensor and N drops, put a lamp on it and N rises.

| Symptom | Cause |
|---|---|
| `no reply` | A/B swapped (the most common), TXD/RXD swapped (module labels differ — swap GPIO25/26 wires), no sensor power, ground not common |
| `CRC mismatch` | Noise or a baud mismatch: check the settings line, use shielded twisted pair, add 120 Ω termination only on long cables |
| `Modbus exception code 2` | Register address not supported with that function code |
| `[echo of the request removed]` | The module echoes the request. Harmless; the driver strips it. |

Calibration: compare with a reference on a clear day (CLAUDE.md). The register is
1 W/m² per count (manual).

## 8. PYR20 analog — `tests/pyr20_analog`

| Connection | Detail |
|---|---|
| PYR20 analog output (blue, O1, per manual) | GPIO34, through a 1 kΩ series resistor (protection) |
| PYR20 ground | ESP32 GND (same point as the sensor's power ground) |

Correct output: mV ≈ the Modbus W/m² value (SR = 1000 × V), within a few % in steady
light. Below about 150 mV it reads "outside the 150–2450 mV ADC range": the ESP32 ADC
is not accurate there (ESP-IDF docs). Use Modbus for low light.

| Symptom | Cause |
|---|---|
| Random values with nothing connected | Normal: a floating input. The analog driver cannot detect the sensor. |
| Analog ≠ Modbus by a constant offset | Ground offset between the sensor and the ESP32: return the analog ground to the ESP32 GND |

## 9. test_marker button

| Button | ESP32 |
|---|---|
| One leg | GPIO27 (internal pull-up) |
| Other leg | GND |

Check with the logger: each press code (§16, §17 row 4) prints `# marker (panel_cleaned): …` and appends the same row to
`/markers.csv` (header `date,time,millis,code,meaning`), for example
`2026-11-05,07:12:34.567,1234567,1,panel_cleaned`, about 2 s after the first press:

- `date`, `time` — UTC, time with milliseconds (`HH:MM:SS.mmm`), for alignment with an
  external data logger.
- `millis` — ESP32 uptime in ms at the first press of the code (taken in the interrupt).

The DS3231 counts whole seconds, so the logger notes `millis()` at the moment the RTC second
changes (after the first sample, then every 60 s) and times each press from that edge.
Accuracy is a few ms `[EST]`: check it against the external logger. A press before the
first edge is found, or with the RTC missing since the start, writes `,,millis,…`. If the RTC fails
later, the last edge that was found still serves; the time of a press then drifts like that of the rows
(`TIME_ESTIMATED`), about 1–2 s a day `[EST]`. 40 ms debounce; a press counts from 50 ms on. **Hold each press
about half a second**, and wait for the `# marker` line: it says what the logger understood. (While the internal flash
erases a block, the button is not read: typically 45 ms, at most 400 ms by the data sheet of a common 4 MB chip,
W25Q32JV; which chip is in our module is not known. That is why 0.2 s, the old advice, is too short.)

**Bench check, about 20 minutes (firmware since 2026-12-22, checked on a PC only).** The logger used to miss
presses while it read a row, about 1 s of every 10 s.

1. Card in. Give 20 times **3 quick presses**, about 7 s apart, so they fall on every moment of the 10 s row. Quick: about
   0.2 s each, and the third begins within 2 s of the first. Right: 20 rows `shade_cloth_on` in `/markers.csv`, no other
   code, none missing. `tank_refilled` with `panel_cleaned` right after it = pressed too slowly, no fault: repeat that one.
   Anything else: look for the cause (button, wire, GPIO27) before the logger goes out.
2. Pull the card out, wait 10 minutes, give 10 more. Put it back in and give 10 more at once, while the waiting rows
   are copied. Wait 1 minute: 40 rows `shade_cloth_on`. These presses compete with the writes to the internal flash,
   so up to 2 of these 20 may be missing or have another code (2 presses seen instead of 3 = `tank_refilled`). That is
   no reason to stop: on the roof every mark is **one** press of half a second. More than 2: tell the team. Write the
   number down.

The 10 s CSV schema has no test_marker column yet: it is a proposed addition awaiting
confirmation (CLAUDE.md), so presses go to their own file. Rows written before 2026-11-10
hold local time with whole seconds.

## 10. Logger — `firmware/logger`

Correct output on Serial:

```
# PV Phase 0 logger. NASIM-GBT (no wind, double) trained on SYNTHETIC data.
# alarm = 1 NASIM-GBT (p >= 0.980, 2 rows) + 2 threshold (rise >= 2.70 C in 10 min) + 4 CUSUM (kappa 0.020 C, h 2.00 C); settings from SYNTHETIC data
# timestamps are UTC (DS3231)
# boot ROM scan, UTC 2026-12-02 07:00:00: 5 DS18B20 on the bus, T_ROM has 5 of 7 rows
# 0,28-xx-xx-xx-xx-00-00-xx,crc ok,genuine pattern,T1
# ... (one line per sensor; the same lines go to /rom_scan.txt)
# watchdog on the loop task: 30000 ms; LittleFS ring: ready, 0 lines waiting
# nasim-logger-csv v7
date,time,T1,T2,T3,T4,T5,T_ambient,humidity,irradiance,voltage,current,power,wind,p,alarm,D,load_mode,sweep_id,uptime_ms,status,T6,T7,pyr_mV,sens_fail,f_T1,f_T2,f_T3,f_T4,f_T5,f_T6,f_T7,f_env,f_rtc,f_hub,f_ina,f_pyr,f_sd,ring_rows,ring_dropped,cycle_ms,bat_V,ctrl_mode,event_id,arm,T_encl,probe_flag
2026-12-02,07:00:00,30.0115,30.1116,30.2117,30.3118,30.4119,20.00,20.00,100,10.0008,1.0004,10.0047,NaN,0.010000,0,NaN,controller,0,353,0,,,800,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,12.800,off,,,40.00,0
# status: DS3231=ok; BME280=ok; PaHub=ok; INA226 panel=ok; DS18B20=ok; PYR20 Modbus=ok; PYR20 analog=ok; microSD=ok; LittleFS ring=ok;
```

(The values come from the logger's program on a PC, not from a measurement. `T_ROM has 5 of 7 rows`: the two further
probes, T6 and T7, are not fitted yet, so their columns are empty.) The `# status:` line comes after the first row and
then only when the place the rows go to changes. For a daily look use the rows: doc 05 §2a.

- Date and time are UTC (10:00 in Makkah = 07:00 in the log).
- One row every 10 s; the time column steps by 10 s with no drift (millis schedule).
- A failed or missing device → its own fields empty, and the logger keeps running. It is
  started and read again at the next row, every row (`docs/paper/13-logger-robustness.md`).
  After 3 failed rows in a row it is reported once: `# event: ...,sensor_fail,...` on Serial
  and in `/events.csv`; once more when it is back (`sensor_ok`).
- Columns after `status` (CSV v2, 2026-11-21): `T6,T7`; `pyr_mV` (PYR20 analog output on
  GPIO 34, raw mV); `sens_fail` (which sensor failed at this row: 4 = T3, 512 = PaHub, ...);
  `f_T1 ... f_sd` (failed rows per sensor since boot); `ring_rows,ring_dropped`;
  `cycle_ms` (how long the row before took). Table: doc 13 section 4.
- Read order in a row: time, then irradiance at once, then air, panel V/I, and the
  DS18B20 conversion last (so the temperatures are ≈ 0.1–0.9 s after the timestamp `[EST]`).
- `p` is empty outside 06:00–18:00 Makkah time (03:00–15:00 UTC in the log), during the first 10 min of data each day (warm-up),
  and when ambient, irradiance, the time or more than two of T1–T5 are missing. It is also empty for 10 min each time one
  of T1–T5 drops out, is flagged or comes back: NASIM starts again on the probes that are good then.
- `wind` is `NaN` (not measured) while `HAS_ANEMOMETER` is 0; an empty field elsewhere means a failed read.
- SD files: `/YYYYMMDD.csv` per UTC day (03:00 to 03:00 Makkah time). A new file, and the
  first rows after every boot, start with the line `# nasim-logger-csv v7` and the header.
- A file that the card refuses six times in a row goes on in a second one, for example `/20261125_2.csv` or
  `/markers_2.csv` (event `file_bad`). **Copy everything that is on the card** (doc 05 §6); the PC programs read both, and up to
  `_9` for the files of several cards in one folder. After `file_bad` check the card on the PC, or change it.
- `D` and `sweep_id` are always `NaN` and `0`; `load_mode` is `controller` (what `LOAD C` set;
  `LOAD R` / `resistor` exists but is unused since 2026-11-22; kept across reboots; each change
  is an event in `/events.csv`);
- `bat_V` (since CSV v3): the battery voltage from the pump/battery INA226, every row;
  empty = no reading. The analysis flags rows where it stays ≥ 13.7 V for more than two rows
  (`charge_limited`, `config.CHARGE_LIMIT_V`): a full battery, the controller cuts the
  module's current and the module heats;
  `uptime_ms` is `millis()`; `status` is a bit field (table in
  `docs/paper/07-load-firmware-spec.md` §7). `32` = a T1..T5 row of `T_ROM` is not filled
  in (that column is empty); `0` = clean.
- One failed read of ambient, irradiance or the time costs one row of `p` (status bit 64), not the detector
  state: NASIM is reset only after 5 such rows in a row (bit 128, and a `# detector reset` line). A failed
  read of one of T1–T5 resets it at once (bit 128, not 64), and again when the probe is back.
- A row without RTC time is still written (date and time empty, status bit 1).
- **Card missing or failing (since 2026-11-21):** rows, events and markers then wait in a
  ring buffer on the ESP32's own flash (LittleFS, 10 to 11 h of rows) and are copied to the
  card, in order, when it is back; the card is tried again at every row. Such rows carry
  status 256 + 512 and `sens_fail` 4096; `ring_rows` shows how many lines wait. The logger
  never formats the card. On its very first boot this firmware formats the *internal*
  flash partition once (`ring_formatted`, "it held no LittleFS (first use)", in `/events.csv`). The same event with
  another reason later on means that the internal flash was damaged and what waited in it is lost.
- **Watchdog (since 2026-11-21):** if `loop()` does not come round for 30 s the chip
  resets and goes on logging. Every boot writes a `boot` line to `/events.csv` with the
  reset reason (`POWERON`, `TASK_WDT`, `BROWNOUT`, ...) and, after a watchdog reset, the
  last stage reached. Banner line: `# watchdog on the loop task: 30000 ms; LittleFS ring: ready, 0 lines waiting`.
- On-board test of all this (unplug a DS18B20, the PaHub, pull the card):
  `docs/paper/13-logger-robustness.md` section 9. Do it once before the logger goes outdoors.
- A day file started by older firmware needs no care any more: the new rows come after
  their own version line and header, and `analysis/ingest.py` reads the file block by block.

| Symptom | Cause |
|---|---|
| Date/time empty, status odd | RTC missing or not set (step 2). The rows are kept; times are rebuilt from `uptime_ms` |
| status has 256 | The row did not reach the card at the first attempt. With 512 as well: it waited in the LittleFS ring and was copied later (nothing lost). Check the card and its wiring; `ring_dropped` > 0 means lines were given up |
| `# event: ...,boot,reset=TASK_WDT ...` | The watchdog restarted the board; the event names the stage that did not come back. One is a note; several are a fault to find (which sensor? look at `cycle_ms` before it) |
| `# event: ...,boot,reset=BROWNOUT ...` | The supply dipped: check the 5 V buck and its wiring |
| Time 3 h ahead of UTC | RTC still on Makkah local time: re-run `set_rtc.py` (Before logging) |
| `# warning: sample period overrun` | A device is blocking for too long: look at the status line |
| A T column empty, status has 32 | That row of `T_ROM` is not filled in yet (step 5) |
| A T column empty, `sens_fail` has its bit (1, 2, 4, ... 64) | That probe gives no reading: connector, cable, or a ROM typed wrongly (compare with `/rom_scan.txt`) |
| `# event: ...,unknown_rom,...` | A probe is on the bus whose ROM is in no `T_ROM` row: it is not logged |

## 11. Pump and flow sensor — `logger_pump` build (hardware not bought yet; compiled, never run)

Cooling is back in the paper (supervisor, 2026-11-14) and the second INA226 stays on the pump.
`ENABLE_PUMP` and `HAS_FLOW` are still 0 in `pv_config.h` until the pump is bought and the bucket
test has replaced the assumed thresholds: the logger as flashed today never drives
GPIO32 and does not count on GPIO35. The code exists so the bucket test can start the day the
pump arrives: the bucket test uses its own build, `logger_bucket` (§14).

Wiring (PINMAP.md): pump INA226 unit in PaHub port "1", in the pump's supply line; GPIO32 →
100 Ω → gate of a logic-level N-MOSFET, 10 kΩ gate pull-down, flyback diode across the pump,
fuse in the pump line; flow sensor pulse output → GPIO35 with a pull-up to 3.3 V or a divider
(the pin has no internal pull).

| Command | Does |
|---|---|
| `CTRL MANUAL` | **first**: typed `PUMP <percent>` runs only in this mode (control loop, PROPOSAL; default `CTRL OFF` = the pump never runs; kept in NVS) |
| `PUMP 60` | soft start to 60 % duty (1 s from 0 to 100 %); below `PUMP_D_MIN` (50 %) is refused |
| `PUMP OFF` | stop now |
| `PUMP` | state, duty, last V and I, trip reason, and what it is stopped for |
| `PUMP RESET` | clear every stop — after looking for the cause; also once at the first start of a pump build |

The pump is cut off, and stays off until `PUMP RESET`, when its INA226 reads: more than
`PUMP_I_TRIP_A` three times in a row, in either direction (over-current); less than `PUMP_I_DRY_A` for 3 s once
10 s have passed since the start (dry run); or nothing three times in a row. **Every one of
these numbers is an assumption** (`pv_config.h`, pump block): the first job of the bucket
test is to replace them — current at each duty with water, while still drawing air, and the
lowest duty that starts the pump. Expect false dry-run trips until then.
**First run of a newly wired pump:** `PUMP 60`, then `PUMP`: the current must be positive. A `TRIP` line that ends
in `minus: the two current wires of the pump's sensor are swapped` says the same: swap them, `PUMP RESET`.

**A reset does not clear a stop, and a reset while the pump runs is a stop.** Before every start the board
writes "running" to NVS (key `pump_latch`); if that write fails, the pump does not start. Trips, the no-flow
stop (§16) and the self-test fault (§17) are kept in the same record. After a reset, a power cut or a new flash
the board says `PUMP_FAULT … still stopped after the reset: <why>`, and nothing starts the pump, not even a
typed `PUMP 60`, until `PUMP RESET`. Look at the pump first.

| `<why>` | Means |
|---|---|
| `reset while the pump ran` | the power went, or the board reset, during a spray or a typed run. If it comes back at every start, the pump pulls the supply down |
| `over-current` · `dry run` · `current sensor not readable` · `no-flow stop` · `self-test fault` | the stop from before the reset |
| `no record from before the reset` | the first start of a pump build on this board (normal, once), or NVS takes no writes |

`pump_latch: NVS takes no writes` in `/events.csv`: the pump stays off, in AUTO and typed. Reset the board; if the
line comes back, change the ESP32.

Bench check (5 min, pump in a bucket, `CTRL MANUAL`; the first start needs one `PUMP RESET`):
1. Lift the inlet out of the water, `PUMP 60`, wait for `TRIP: dry run`; press reset, then cut the power. After
   each boot `PUMP` says `stopped until PUMP RESET: dry run` and `PUMP 60` is refused.
2. Inlet back in the water, `PUMP RESET`, `PUMP 60`; cut the power while it runs. After the boot: `reset while the
   pump ran`, and `PUMP 60` is refused. `PUMP RESET`, `PUMP OFF`, reset: `PUMP` says `off`.
3. **How long the pump runs on in a hang** (open: read in the ESP-IDF source, never measured). A crash or watchdog
   reset probably does not release GPIO32 by itself: the PWM may run until `setup()` holds the pin LOW, after a
   hang of up to 30 s. In a scratch copy of the logger put `if (millis() > 60000) while (true) {}` at the top of
   `loop()`, start `PUMP 60` before that minute is over, and watch the gate (scope or voltmeter): note when it goes LOW.
   Do this before the first day with a pump outdoors.
Files: `/pump_log.csv` (commands, starts, stops, trips), `/PPYYYYMMDD.csv` (per 10 s row in
which the pump ran or water flowed: duty, V, I, P, state, `flow_pulses`, `flow_Lmin`).
`flow_Lmin` stays empty until `FLOW_PULSES_PER_L` is measured (pulses counted ÷ litres caught).
Nothing in the firmware starts the pump by itself in `CTRL OFF` or `CTRL MANUAL`; `CTRL AUTO`
(the control-loop proposal, §16) is refused unless the supervisor's OK is in and the build allows it.

**YF-S401 output, measure first (2 min, multimeter).** Its vendor sheet gives only the levels
(> 4.5 V high, < 0.5 V low at 5 V), not the output type. Power the sensor from 5 V, signal
wire connected to nothing, rotor still (blow gently until the reading is the high one):

| Signal wire to GND reads | Then add 10 kΩ from signal to GND | Meaning | Wiring to GPIO35 |
|---|---|---|---|
| ≈ 0 V or drifting, never a steady high | — | open collector, no pull-up inside | 10 kΩ pull-up to **3.3 V**, no divider |
| ≈ 5 V | stays > 4.5 V | driven output | divider 10 kΩ (top) / 20 kΩ (to GND): 3.3 V at the pin |
| ≈ 5 V | drops to V | pull-up inside: R = 10 kΩ × (5 − V) / V | pin sees 5 V × 20k / (R + 30k) through the 10k/20k divider: must be 2.6–3.3 V, i.e. R below ≈ 8 kΩ; otherwise change the divider |

Do not add a 10 kΩ pull-up to 5 V in front of the 10k/20k divider: the high level at the pin
would be 5 V × 20/40 = 2.5 V, at the ESP32's input threshold (0.75 × 3.3 V = 2.475 V).

## 12. Fixed resistor load — DROPPED (MAIN, 2026-11-22); kept for the record only

**Dropped 2026-11-22 (MAIN):** at 3 Ω and below ≈ 950 W/m² the module sits on the
flat-current part of its I-V curve, so the measured power hides the cooling gain anyway
(control-loop simulation, `docs/control/`; synthetic). Daily mode (§15) is the only mode, on
spray days too; the main outcome of the spray tests is the temperature drop, and every power
gain is γ-based (literature range). `LOAD R` stays in the firmware but is not used. Nothing
below is to be built.


**Changed 2026-11-21 (supervisor):** the daily load is the charge controller with battery and
lamp (§15). The resistor is used **only on spray-test days**, if the supervisor agrees: the
module's MC4 plug is moved from the controller to the resistor for the test, then back.
No GPIO, no firmware. Switching, in this order: press the marker → unplug the module's MC4
from the controller line → plug it into the resistor line → type `LOAD R` → note the time on
the log sheet ("fixed resistor, R_total = … Ω"). Back: marker → MC4 to the controller →
`LOAD C`. The battery stays on the controller all the time (the lamp and the logger keep
running from it; on a spray day it also feeds the pump, and the module does not recharge it —
check the battery before the test).

**Parts.** Two 1.5 Ω, 100 W aluminium-housed resistors in series (≈ 3.0 Ω, total rating
≥ 200 W) bolted with thermal paste to an aluminium plate; MC4 extension cable (kept from the
teammates' list); 10 A blade fuse (holder already bought; the listing's max series fuse is
10 A). Dissipation at the listing's I_mp ≈ 5.5 A: ≈ 45 W per resistor, ≈ 90 W in all `[EST]`.
The 100 W rating of such a resistor holds only on the heatsink and at the ambient its
datasheet states: **read the derating curve and heatsink size of the resistors actually
bought before mounting** `[OPEN]`.

**Wiring.** Module → MC4 cable → fuse → INA226 (PaHub port "0", panel channel) → resistor →
back to the module's negative. Current ≤ I_sc ≈ 5.9 A, bus voltage ≤ V_oc ≈ 21.5 V if the
resistor branch opens: both inside the unit's ± 10 A / 0–30 V.

**Placement.** In shade, **≥ 1.5 m from the module and from the BME280, downwind** of both
(its warm plume must not reach the air-temperature sensor or the module), nothing flammable
under or beside it, plate vertical with fins/edges free for air.

| Step | Do | Accept |
|---|---|---|
| 1 | Bench: measure each resistor and the pair with the meter's leads shorted first (subtract the lead reading) | pair within the resistors' tolerance of 3.0 Ω; write R_total |
| 2 | Install as above; fuse in; logger running | INA226 current positive and steady |
| 3 | Clear noon, 10 min: compare logged `voltage` with a multimeter **at the module's terminals** | the difference is the module-side cable and fuse drop (≈ 0.2 V at 5.5 A `[EST]`); write it, it is a correction to logged power (`docs/paper/01`) |
| 4 | Same: logged `voltage` ÷ `current` | ≈ R_total (plus the cable after the INA226) |
| 5 | After 1 h at noon: plate temperature (a spare DS18B20 on the plate, or a contact thermometer) | below the limit in the resistor datasheet with margin `[OPEN until read]` |
| 6 | Pull the fuse for 10 s, press the marker | logged `current` = 0 and `voltage` ≈ V_oc: write V_oc. Do not leave it open: an open-circuit module runs ≈ 4 °C hotter `[EST]` |

**For the analysis (not coded):** a row with `current` ≈ 0 while G > ≈ 200 W/m² means the
load is open (fuse, connector): those rows and the next ≈ 30 min are excluded from spike
counts, because the module heats by about one spike's worth for an electrical reason.

**What this load does to the measurement (simulation, twin model with placeholder
parameters, not our module):** a fixed 3.0 Ω sits on the maximum-power point only near
≈ 950 W/m² on a hot module; at 500 W/m² it takes ≈ 0.56–0.65 of P_mp. So measured power is
not P_mp, and γ is **not** measured with this load (`docs/paper/02` §9).

## 13. Pump duty tests — flow-rate control (plan 2026-11-21; pump not bought)

Paper focus: spike detection on the ESP32 + flow-rate control — pump PWM duty and burst
duration against net energy (cooling gain minus pump energy). Three tests, in this order.
Wiring, commands and protection: §11. Test 1 uses the `logger_bucket` build (§14), which
accepts duties down to 15 %; the normal logger refuses anything below `PUMP_D_MIN` (0.50)
until test 1 has replaced it.

**Test 1 — bucket (no module needed): the procedure is §14.** Output: one table, duty →
flow, power, coverage, pulses per litre; it also sets `PUMP_D_MIN`, `PUMP_I_DRY_A` and
`FLOW_PULSES_PER_L`, and replaces the pump-curve placeholder of the twin
(`twin/data/pump_curve_R385_measured.csv`).

**Test 2 — flow step on the module.** Clear day, ± 2 h of solar noon, module cleaned in the
morning (the first spray also washes: clean first, so washing and cooling stay separate),
PYR20 out of the spray, tank water temperature logged. Module at a steady temperature
(< ≈ 0.3 °C change in 10 min `[ASSUMPTION]`) → marker → one burst at duty *d* for *t* s →
wait until the temperature is steady again (≈ 5 τ ≈ 30 min, τ ≈ 6.3 min `[LIT]`) → next.
Grid: d = the duties of test 1 that cover the glass, t = 15 / 30 / 60 s `[ASSUMPTION]`; order
shuffled, each pair twice. Record per burst: temperature drop of T1..T5 (mean), time back to
steady, G and its change, T_water, tank weight before/after (evaporation + drift loss).
About 6 bursts per noon → **≈ 3–4 clear days** `[EST]`.

**Test 3 — the duty with the highest net gain (analysis, no new hardware).** For each burst:
E_gain = ∫ |γ| · P_mp,est · ΔT(t) dt over the recovery, with P_mp,est = 100 W × G/1000 ×
[1 + γ (T_cell − 25)] (seller listing, unverified) and ΔT(t) the measured drop below the
no-spray course; E_pump = ∫ P_pump dt from the pump INA226; E_net = E_gain − E_pump.
γ is the literature range (`docs/paper/02` §9): compute E_net at both ends and report the
best (d, t) for each end — a result whose sign flips inside the range is reported as such.
The main outcome is the temperature drop; the power gain is γ-based only (MAIN 2026-11-22:
no resistor days, and the charge controller's logged power is not P_mp).

**Spray method (decision 2026-11-21, supervisor):** a garden hose, capped at its end, fixed
along the module's top edge, with holes drilled along it facing the glass. The misting-nozzle
kit is rejected. Hole diameter, spacing and the hose's position are `[OPEN]`: choose them so
the bucket test (§14) shows the water reaching the whole glass width at the duties used.

## 14. Bucket test — `logger_bucket` build (pump curve, lowest duty, flow calibration)

Bench only, never installed outdoors. Purpose: measured values for `PUMP_D_MIN`,
`PUMP_I_DRY_A` and `FLOW_PULSES_PER_L`, and the pump curve (flow and power against duty).

**Build.** `python firmware/build_all.py logger_bucket`, upload from
`out/firmware_build/logger_bucket`. The banner must show `# BUCKET TEST BUILD (bench only, not
for the field): PUMP_D_MIN 0.15, PUMP_I_DRY_A 0.05 A`. Only those two values differ from the
other builds: the over-current trip (`PUMP_I_TRIP_A`), the sensor-loss stop, the priming and
dry-run times and the soft start are the same. The fuse stays in the pump line.

**Set-up.** Pump from the 9 Ah battery (or a 12 V supply) through the 2 A fuse; pump INA226
in PaHub port "1", in the battery + line; YF-S401 in the line between the pump and the hose,
wired as the §11 measurement found; the real perforated hose (§13, spray method) laid over a
tray or gutter that drains into the bucket, so every drop is caught; RO water in
the supply tank, inlet well under the surface. A kitchen scale (write its model and
resolution), a stopwatch, RTC set, card in, serial monitor at 115200.

**Mode.** The first start of this build says `PUMP_FAULT … no record from before the reset` (§11, normal, once): type
`PUMP RESET`. Then type `CTRL MANUAL` once (the default `CTRL OFF` refuses `PUMP <percent>`; the mode is
kept in NVS across reboots). `CTRL OFF` at the end of the session.

**Prime.** `PUMP 100` until water comes out steadily, then `PUMP OFF`. This water is not weighed.

**Steps at 30, 50, 70 and 100 % duty, 2 minutes each:**

| # | Do | Write down |
|---|---|---|
| 1 | Weigh the empty bucket, put it under the tray outlet | m0 (g) |
| 2 | Press the marker; type `PUMP 30` (then 50, 70, 100); start the stopwatch | start time (Serial `# pump:` line) |
| 3 | During the run type `PUMP` twice (around 60 s and 110 s) | the printed V and A; whether water leaves every hole along the hose (= the glass width) |
| 4 | At 120 s type `PUMP OFF`, press the marker, wait 20 s for the drips | stop time |
| 5 | Weigh the bucket | m1 (g); any `TRIP` line on Serial |

**Lowest duty with water.** After the four steps: `PUMP 25`, then 20, then 15, 30 s each.
Note the lowest duty at which water still comes out of **every** hole along the hose (and,
separately, the lowest at which any water comes out). Then check that it also
**starts from rest** at that duty: `PUMP OFF`, wait 5 s, `PUMP <that duty>`. The build
refuses anything below 15 %.

**Dry current (optional, short).** At 50 %, lift the inlet out of the water for at most 5 s
`[ASSUMPTION: keep it short, the pump's dry-run tolerance is not known]`, then put it back.
Read `PUMP` while it draws air. If it trips (`TRIP: dry run`), the dry current is below
0.05 A at that duty.

**Reading pump_I for each step.** `/PPYYYYMMDD.csv` (UTC date) has one row per 10 s while
the pump runs: `pump_duty, pump_V, pump_I, pump_P, pump_state, flow_pulses, flow_Lmin`.
`pump_I` is the **mean** supply current (INA226, 16 averages), not the peak of the PWM
pulses. For each step take the rows between its start and stop times, drop the first one
(soft start and the line filling), and use the **median** of the rest (about 10 rows) for
`pump_I`, `pump_V` and `pump_P`.

**Pulses per litre.** In the same file, add up `flow_pulses` over all rows from the start
of the step to 10 s after `PUMP OFF` (each row counts the pulses since the row before, so the
row after the stop holds the last ones). Then:
- litres V = (m1 − m0) / ρ, with ρ ≈ 0.997 kg/L for water at 25 °C (≈ 1 g per mL);
- K = pulses ÷ V for each step, flow = V ÷ 2 min in L/min.

Compare the four K values. If they agree within ≈ 10 % `[ASSUMPTION]`, use their median. If
not, K depends on flow for our sensor: keep the table per duty and report it; one constant
does not fit. The vendor's "1 L = 5880 pulses" is for comparison only, never used.

**Results table** (copy into the bench log and the commit message):

| duty % | time s | m1 − m0 g | L/min | pulses | pulses/L | pump_I A (median) | pump_V V | pump_P W | covers glass? | trips |
|---|---|---|---|---|---|---|---|---|---|---|

**Then set the constants** in `pv_config.h`, in the **normal** branch of each `#if BUCKET_TEST`
(the bucket values stay as they are), rebuild `logger` and commit with the table:
- `PUMP_D_MIN` = the lowest duty that gave water **and** started from rest, plus about
  0.05 margin `[REC]`.
- `PUMP_I_DRY_A`: below the `pump_I` measured at that `PUMP_D_MIN` with water, and above
  the dry current if it was measured. If the two are not clearly apart at the lowest duty,
  dry-run detection cannot work there: say so and raise `PUMP_D_MIN` until they are.
- `FLOW_PULSES_PER_L` = the median K (or the per-duty table, see above).
- Check `PUMP_I_TRIP_A` (1.5 A `[ASSUMPTION]`): it should stay well above the highest
  `pump_I` (at 100 %), e.g. about 1.5–2 × `[REC]`. The blocked-outlet current is still not
  measured.
- Update `docs/STATUS.md` (open items) with the measured values.

## 15. Daily mode — PWM charge controller, 12 V 9 Ah battery, 12 V lamp (decision 2026-11-21)

The supervisor's decision of 2026-11-21: every day the module charges the 12 V 9 Ah AGM battery
through a PWM charge controller, and a 12 V lamp on the controller's load output stays on. The
battery also feeds the logger (through the 5 V buck) and, later, the pump. Rows carry
`load_mode = controller` (`LOAD C`, the default) and `bat_V`.

**Connect in this order** (and disconnect in the reverse order: lamp, module, battery):
1. **Battery → controller.** A fuse on the battery's + wire, **close to the battery** (rating
   `[OPEN]`: from the controller manual and the wire size; it must carry lamp + logger + pump).
2. **Module → controller.** The panel INA226 (PaHub port "0") in the module's **+ wire**,
   between the module and the controller's PV + terminal (current ≤ I_sc ≈ 5.9 A).
3. **Lamp → controller load output.** Lamp **≥ 1.5 m from the module** (and away from the
   BME280: it is a heat source), always on.

**Do not tie the module's minus to the battery's minus** (or to the logger ground). Many PWM
controllers switch the negative side; a wire between the two minus terminals bypasses that
switch `[REC — check in the controller's manual whether it is common-positive or
common-negative]`. The logger's ground is the battery minus only, through the buck.

**Battery voltage.** The pump/battery INA226 (PaHub port "1") sits in the battery + line after
the battery fuse, feeding the buck and the pump. The logger writes its bus voltage as `bat_V`
at every row. Bench check: `bat_V` agrees with a multimeter on the battery terminals within
≈ 0.05 V `[ASSUMPTION]`; check also which point the unit measures its bus voltage against
`[OPEN: M5 docs]`.

**Charge limit.** When the battery is full the controller cuts the module's current and the
module heats for an electrical reason (a false spike). `config.CHARGE_LIMIT_V` = 13.7 V is an
`[ASSUMPTION]`: set it from the controller manual (its absorption / float voltage), so
`charge_limited` marks those rows. A lamp that is too small lets the battery sit full and the
flag covers the afternoon; one that is too big empties the battery at night. Lamp power
`[OPEN]`.

**Night energy — check before the first night `[EST]`:** a lamp that is always on also runs
all night. A 10 W lamp draws ≈ 0.8 A, ≈ 10 Ah over a 12 h night; an AGM battery should not be
taken much below half its 9 Ah `[REC: check the battery's datasheet]`. So a lamp of even a few
watts can flatten it overnight. The controller's load output usually switches the lamp off at
low voltage (LVD — check the manual), but the logger is on the battery itself, through the
buck: once the battery is that low the logger loses power too. Decide with the supervisor:
lamp power, and whether the lamp may follow the controller's LVD or a timer at night.
**Until that is decided `[REC]`:** lamp off in the evening (after 18:00), on again at the morning check, both times on
the log sheet.

**First check (10 min):** type `LOAD` → `controller`; rows show `load_mode = controller` and a
plausible `bat_V`; `/events.csv` has a `load_mode` line at the boot. (Command check only:
`LOAD R`, then `LOAD C` straight back — R is unused — two events, and the rows follow.) Reset the ESP32: the mode is kept.

## 16. Control loop in the field — `CTRL AUTO` (PROPOSAL, pending the supervisor's OK)

**Not to be run before the supervisor agrees.** Everything stays off by default: `CTRL OFF` is
the default and the mode stored in a fresh board, the normal `logger` build has no pump at all,
and `CTRL AUTO` is refused by the bucket build. What AUTO does: at a NASIM alarm it takes the
next arm of a randomized design and sprays at that arm's duty for `CTRL_SPRAY_S` (60 s
`[ASSUMPTION]`), with the pump's soft start; arm 0 = an event without spray (the control).
Code: `PvDaq/src/pv_ctrl_logic.h` (rules), `control/` (PC copy, simulation, analysis).

**Before the first AUTO day — all of these, or AUTO stays off:**

| # | Check | Why |
|---|---|---|
| 1 | Bucket test done (§14); `PUMP_D_MIN`, `PUMP_I_DRY_A`, `FLOW_PULSES_PER_L` set from it in `pv_config.h` | AUTO is **refused** while an arm above 0 is below `PUMP_D_MIN` (the 30 % arm against the assumed 0.50). The assumed dry-run current (0.20 A) is also above what the twin's pump draws at 30 % (≈ 0.17 A, simulation): it would trip the low arms |
| 2 | Build `logger_pump` (`ENABLE_PUMP 1`, `HAS_FLOW 1`), never `logger_bucket` | AUTO needs the pump driver and the flow sensor (litres, no-flow stop) |
| 3 | The gate values in `pv_config.h` (control block) agreed: `CTRL_LOCKOUT_MIN` 15, `CTRL_G_MIN` 400 W/m², `CTRL_BAT_MIN_V` 12.2 V, `CTRL_MAX_EVENTS_DAY` 12, `CTRL_MAX_SPRAY_S_DAY` 900 s, `CTRL_FLOW_CHECK_S` 15 s — all `[ASSUMPTION]` | each is a rule of the experiment, written in the paper |
| 4 | `ARMS` agreed (default `0 30 50 70 100`): only duties that cover the glass in the bucket test, plus 0 | the arms are the experiment's treatments |
| 5 | Spray hose, gutter, tank, fuse; PYR20 out of the spray; tank DS18B20 | §13 |
| 6 | Load: daily mode, `LOAD C` (the only mode; `LOAD R` is unused) | rows say `load_mode = controller`; the battery feeds the pump |

**Commands.**

| Command | Does |
|---|---|
| `CTRL` | prints the mode |
| `CTRL OFF` / `CTRL MANUAL` / `CTRL AUTO` | sets it (saved in NVS, an event in `/events.csv`); a change stops the pump and ends a running event (`end = mode_change`). A saved mode that a boot refuses (another build, a damaged design) is forgotten: type it again |
| `ARMS` | the design: arms, seed, block, position, next arm, next event id, and whether AUTO is possible |
| `ARMS 0 30 50 70 100` | a NEW design (2–8 duties): new seed, block 0. Refused in AUTO. Do it once, before the first AUTO day, and then leave it |
| `PUMP OFF` | stops the pump at once; in AUTO also ends the running event (`end = operator_stop`) |
| `PUMP RESET` | after any stop (a trip, no flow, the self-test, a reset during a spray), once the cause is found; AUTO then sprays again |
| marker button | Part 4 codes (`ENABLE_MARKER_CODES 1`, §17): 1 short press = `panel_cleaned`; 2 short presses (within 2 s) = `tank_refilled` (resets the daily litre counter); 3 short presses (within 2 s) = `shade_cloth_on` (in AUTO: tags the **next alarm** within 30 min as `controlled`); long hold (≥ 2 s) = `shade_cloth_off`. Logged in `/markers.csv` with `code,meaning` |

**A field day.**
1. Morning: clean the module and the PYR20 dome, then give **1 short press** of the marker button
   (`panel_cleaned`) — do **not** press twice within 2 s (2 short presses = `tank_refilled`, which
   resets the daily litre counter) — **before** typing `CTRL AUTO`.
2. Type `PUMP` (check: no `stopped until PUMP RESET`) and `ARMS` (check: AUTO possible), then `CTRL AUTO`. Serial: `# ctrl mode: off -> auto`.
3. Controlled spikes: give **3 short presses** within 2 s (`shade_cloth_on` — in AUTO this tags the
   next alarm within 30 min as `controlled`), put the 20 % shade mesh over the module **and** the
   PYR20 for ≈ 20 min, then take it off and give a **long hold (≥ 2 s)** (`shade_cloth_off`); the
   rise after it is the spike (the supervisor counts it). Write the times on the day's sheet.
4. Leave it. Each alarm → an event (≈ 6 rows with `event_id`/`arm`) or a skipped alarm with its
   reason in `/ctrl_events.csv`. Re-heat alarms after a spray are skipped as `lockout`.
5. Evening: `CTRL OFF`. Copy **everything** on the card (doc 05 §5 and §6). Weigh the tank.

**What stops a spray** (each is in the events file):

| Before an event (alarm skipped, no arm used) | During an event (event ends) |
|---|---|
| `busy` · `no_time` (RTC) · `lockout` · `cap_events` · `cap_spray` · `g_low` · `bat_low` · `pump_fault` · `flow` · `cap_litres` (§17, part 1) · `tank_low` (§17, part 1) | `pump_fault` (the pump protection tripped — it always wins) · `no_flow` (15 s without a new pulse, at the start or later in the spray; latched until `PUMP RESET`, also through a reset; the daily self-test waits too) · `tank_low` · `mode_change` · `operator_stop` · `reboot` (written at the next boot; if the pump ran, AUTO then waits for `PUMP RESET`) |

The gates are checked **before** the arm is drawn and never look at it; arm 0 events pass the
same gates, count in the caps and start a lockout like the rest — so a skip cannot favour an arm.
A reboot keeps the design, the position in the block, the lockout and the day's caps (NVS key
`ctrl_state`); the arm of the event it cut is used up, not repeated.

**Files.** Rows (CSV v5): `ctrl_mode`, `event_id`, `arm` at the end. `/ctrl_events.csv`: one line
per event at its end, per skipped alarm, and per event cut by a reboot:
`event_id,date,time,uptime_ms,origin,arm,duty_pct,block,pos,seed,score,G,bat_V,load_mode,sprayed_s,flow_pulses,litres,pump_Wh,end,skip,pump_J,mean_pump_I`
(UTC; `litres` empty until `FLOW_PULSES_PER_L` is set). The arm sequence can be checked from
the logged seed: `python -m control.design <seed> 0 30 50 70 100`.

**Analysis.** `python -m control.analyze <folder> --real` (the folder with the day files and
`ctrl_events.csv`): per event the temperature drop — **the main outcome** — (mean T1..T5,
3 min before the trigger against 1–3 min after it) and its difference from the arm-0 mean; the
energy gained over 15 min against the arm-0 course, **γ-based** (literature γ, central and
range; P_ref = 100 W × G/1000 `[EST]`), minus the pump energy; litres; per arm mean and SD, and
a figure. Decision MAIN 2026-11-22: the gain is γ-based everywhere — the charge controller's
logged power is not P_mp, and the dropped resistor mode hid the gain (flat-current side of the
I-V curve below ≈ 950 W/m², simulation).

**First check on the bench (no module, 20 min, `logger_pump`, pump in a bucket):** `CTRL` →
`off`; `PUMP RESET` if `PUMP` says `stopped until PUMP RESET` (the first start of a pump build, §11);
`PUMP 50` → refused; `CTRL MANUAL`, `PUMP 50` → runs; `CTRL AUTO` → refused while
check 1 is open (the message names `PUMP_D_MIN`); with a test `ARMS 0 50 100` → `CTRL AUTO`
accepted. An alarm cannot be made on the bench without heating the probes: warm the five
DS18B20 by hand (≈ +3 °C in a few minutes) in daylight hours with the PYR20 above 400 W/m²,
or skip this part. Reset the ESP32 during an event: after the boot `/ctrl_events.csv` has the
line with `end = reboot`, `ARMS` shows the next position, `CTRL` is still `auto`, and the pump waits for
`PUMP RESET` (`reset while the pump ran`, §11).

## 17. Firmware free-upgrades bench checks (Parts 1–8)

Every feature below sits behind a flag in `pv_config.h`. Features that need no new hardware
default ON (`ENABLE_WATER_GUARD 1`, `ENABLE_PUMP_SELFTEST 1`, `ENABLE_MARKER_CODES 1`,
`ENABLE_PROBE_CHECK 1`); features that need hardware, field data, or supervisor approval
default OFF (`HAS_FLOAT 0`, `ENABLE_WASHOUT 0`, `ENABLE_BLOCKS 0`, `HAS_WIFI 0`).

| Part | Build / flag | Bench procedure | Expected result |
|---|---|---|---|
| **1. Water guard (litre cap)** | `logger` (default) | Boot with `FLOW_PULSES_PER_L = 0`, type `WATER`. After bucket test sets `FLOW_PULSES_PER_L`, run sprays in a bucket until daily total ≥ `CTRL_MAX_L_DAY` (4.0 L), then reboot. | Boot logs `water_guard`: litre cap disabled, fallback to 900 s/day spray cap. After calibration, `WATER` prints `today X.XXX / 4.00 L`, persists across reset, skips further alarms as `cap_litres`, and resets at 00:00 UTC. |
| **1. Tank float switch** | `logger_pump_float` (`HAS_FLOAT 1`) | Wire **external 10 kΩ pull-up from GPIO 39 (VN) to 3.3 V** and float switch to GND (closes to GND when tank OK). Measure idle voltage, tap open < 2 s, hold open ≥ 2 s (or unplug wire). | Full ≈ 0 V, low/unplugged ≈ 3.3 V (fail-safe; flip `FLOAT_LOW_LEVEL` to `0` if switch polarity is inverted). Short tap ignored; ≥ 2 s logs `TANK_LOW` in `/events.csv`, `WATER` prints `tank: LOW`, manual `PUMP` is refused, active spray stops (`end = tank_low`), and `AUTO` alarms skip as `tank_low`. |
| **2. Daily pump self-test** | `logger_pump` (`ENABLE_PUMP_SELFTEST 1`) | First `PUMP RESET` if `PUMP` asks for it, and arms that `CTRL AUTO` accepts: until the bucket test has set `PUMP_D_MIN` (now 50 %) that is e.g. `ARMS 0 50 100`; the default arms are refused. In `CTRL AUTO` with tank OK and `bat_V >= 12.2 V`, set RTC to 05:59:50 UTC (08:59:50 Makkah). First test with water flowing; then repeat with flow disconnected or hose pinched. | At the first row from 06:00 UTC on, right after it, the pump runs 2 s at 100 % via soft start. Good run logs `pump_selftest: PASS` in `/events.csv`. Bad run classifies `CLOG` / `DRY_OR_OPEN` / `JAM`, logs `PUMP_FAULT`, and keeps the pump off (AUTO and typed), across a reboot too, until `PUMP RESET`. Replace `SELFTEST_*` limits from the bucket test. |
| **3. Energy & water per spray** | `logger_pump` | Run one `AUTO` spray in a bucket while monitoring bus V and current with a multimeter; weigh caught water. | `/ctrl_events.csv` (v2, 22 columns) appends `pump_J` and `mean_pump_I`: verify `pump_J ≈ pump_Wh × 3600`, `mean_pump_I` matches multimeter, `sprayed_s` matches stopwatch, and `litres` matches bucket weight once calibrated. |
| **4. Marker press codes** | `logger` (`ENABLE_MARKER_CODES 1`) | Press GPIO 27 button: 1 short, 2 short (within 2 s), 3 short (within 2 s), and 1 long hold (≥ 2 s). | `/markers.csv` appends `code,meaning`: `1,panel_cleaned`, `2,tank_refilled` (also resets `WATER` daily litres to `0.000 L` and logs `tank_refilled`), `3,shade_cloth_on` (in `CTRL AUTO` logs `ctrl_mark` to tag next alarm), `4,shade_cloth_off`. Contact bounce and < 50 ms glitches ignored. |
| **5. Probe cross-check** | `logger` (`ENABLE_PROBE_CHECK 1`) | Hold one DS18B20 probe (T1..T5) > 3 °C warmer than the other four for 30 min (three 10-min checks), then release. | Raw `T1..T5` stay logged untouched; CSV v7 last column `probe_flag` sets that probe's bit (`1 << k` for deviation, `1 << (k+5)` for stuck) and `/events.csv` logs `probe_fault`, then `probe_ok` on recovery. `analysis/ingest.py` (`detector_frame`) empties the flagged probe and keeps the row as `probe_degraded` (rule of 2026-12-21). |
| **5b. Detectors on the good probes** (2026-12-22) | `logger` | In the detector window (06:00-18:00 local), after 10 min of warm-up: unplug ONE back-sheet probe for 15 min, plug it back; then unplug THREE for 2 min. | One probe out: `status` has `DET_RESET` (128) on the first row and never `DET_SKIPPED` (64); **`p` is empty for 10 min**, then has values again (mean of the 4 good probes). The same once more after plugging it back; wait until `p` is there before the next step. Three out: `p` empty and `DET_SKIPPED` on those rows, `DET_RESET` after 5 rows; `p` comes back 10 min after the probes return. Copy the card and run `python -m analysis.daily_report --data <copy>`: the same rows counted degraded / stopped. |
| **6. Washout lockout** | `ENABLE_WASHOUT 1` (keep `0` until week 1) | After fitting `WASHOUT_U_EFF` and `WASHOUT_DT_C` from the first logging week, run two sprays and observe recovery time; also unplug BME280 once. | Next event allowed once `T_mod >= T_a + G/U_eff - WASHOUT_DT_C` after 5 min floor; forced open at 30 min ceiling; missing sensor falls back cleanly to 15 min fixed lockout. |
| **7. Spray-block scheduler** | `ENABLE_BLOCKS 1` (keep `0` until supervisor OK) | Generate `/schedule.csv` with `python -m control.schedule --seed 42 --start <YYYY-MM-DD> --days 1 --times <HH:MM> --minutes 1`, copy to SD, boot, type `SCHED`. | Serial prints loaded block count and `0 bad lines`. In `CTRL AUTO` at `start_utc`, block passes all gates (refused if low G/bat/tank) and logs in `/ctrl_events.csv` with `origin = scheduled` without advancing natural randomization `block`/`pos`. |
| **8. Wi-Fi, OTA & Telegram** | `logger_wifi` (`HAS_WIFI 1`, `PartitionScheme=min_spiffs`) | Copy `firmware/logger/pv_secrets.example.h` → `firmware/logger/pv_secrets.h` (gitignored), enter SSID/pass/bot token/chat ID and a **non-empty** `PV_OTA_PASSWORD`, flash with `min_spiffs` partition scheme. Test with Wi-Fi router OFF, then ON. Also test booting with `PV_OTA_PASSWORD ""` once; then with password set, **flash a deliberately crashing build over OTA** (crashes/resets before 60 s) and afterward a healthy build. | With router OFF, 10 s SD logging and pump loop continue with zero overruns. With `PV_OTA_PASSWORD ""`, boot Serial prints `# wifi: OTA disabled ...` and OTA is refused. With router ON and password set: `http://<esp-ip>/` serves read-only status (no pump controls); Telegram receives event, skip, `PUMP_FAULT`, `TANK_LOW`, and sunset summary; OTA is accepted **only** in `CTRL OFF` (forces pump LOW); **the deliberately crashing OTA build automatically rolls back to the previous working image**; the healthy build confirms after 60 s uptime (`pvWifiConfirmOtaIfReady`) and persists across reboot. |
