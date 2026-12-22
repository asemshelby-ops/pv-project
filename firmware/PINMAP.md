# Pin map — Freenove ESP32-WROVER, Phase 0 data logger

Proposed 2026-11-05; flow sensor on GPIO35 and the pump driver added 2026-11-21. The code reads every pin from one header,
`firmware/libraries/PvDaq/src/pv_config.h`; change a pin there and in this table together.

Board: Freenove ESP32-WROVER (ESP32-D0WD-V3 rev 3.1, 4 MB flash, 4 MB PSRAM), camera removed,
on the Freenove GPIO extension board. Facts about the GPIOs are from the ESP-IDF GPIO guide
(docs.espressif.com, "GPIO & RTC GPIO — ESP32"):
- strapping pins: GPIO0, 2, 5, 12, 15 — their level at reset selects boot mode / flash voltage;
- GPIO6–11 and 16–17 belong to the SPI flash and the PSRAM on WROVER — never use;
- GPIO34–39 are input-only and have no internal pull-up or pull-down;
- ADC2 pins cannot be used while Wi-Fi is on → analog inputs on ADC1 (GPIO32–39) only;
- GPIO1/3 are UART0, the USB-serial link (CH340) for flashing and Serial.

## Assignments

| Function | GPIO | Direction | Why this pin |
|---|---|---|---|
| I2C SDA | **21** | I/O | Arduino-ESP32 default `Wire` pins; not strapping; any GPIO works, but defaults make examples and tests match. |
| I2C SCL | **22** | O (open drain) | As above. |
| 1-Wire DQ (DS18B20 ×7: T1..T5 back sheet, T6, T7) | **4** | I/O | Plain bidirectional GPIO, not strapping, not used by anything else. Needs an external 4.7 kΩ pull-up to 3.3 V. |
| SD SCK | **18** | O | Default pins of the VSPI controller (`SPI` object): hardware SPI without pin remapping. |
| SD MISO | **19** | I | VSPI default. |
| SD MOSI | **23** | O | VSPI default. |
| SD CS | **13** | O | The VSPI default CS is GPIO5, a strapping pin → moved to 13 (not strapping, free on this board). |
| RS485 TX → MAX3485 (DI / "TXD") | **25** | O | UART2 is remapped here because its default pins (16/17) are the PSRAM pins. Not strapping. |
| RS485 RX ← MAX3485 (RO / "RXD") | **26** | I | As above. |
| PYR20 0–2 V analog | **34** | I (ADC1_CH6) | ADC1 (works with Wi-Fi); input-only pin is fine for an analog input and cannot be driven by mistake. Read by the logger every row since 2026-11-21 (column `pyr_mV`). |
| Pump MOSFET gate (PWM) | **32** | O (LEDC channel 2) | Not strapping; high-impedance at power-on and while EN is LOW, so the gate pull-down (10 kΩ) keeps the pump OFF until the firmware drives it LOW. After a crash or watchdog reset the PWM may go on until `setup()` (not measured, bench check in BRINGUP §11). Driven only with `ENABLE_PUMP 1` (`pv_pump.h`: soft start, cut-off from the pump INA226); held LOW otherwise. MOSFET AO3400A on a SOT-23 adapter, flyback 1N5822 across the pump (board decisions 2026-11-21). |
| Flow sensor pulse output | **35** | I (PCNT) | Added 2026-11-21. Input-only pin, so it cannot be driven by mistake; the pulse counter (PCNT) accepts any GPIO. **No internal pull-up or pull-down**: an open-collector output needs an external pull-up to 3.3 V (≈ 10 kΩ); a sensor that drives 5 V needs the 10k/20k divider to ≤ 3.3 V. Sensor: **YF-S401**. Vendor sheet (DFRobot SEN0216): 5–12 V supply, high level > 4.5 V and low < 0.5 V at 5 V, duty 50 ± 10 %, 0.3–6 L/min, "1 L = 5880 pulses". The sheet does **not** say whether the output is open-collector or driven → measure before wiring (BRINGUP §11). `FLOW_PULSES_PER_L` stays 0 until our own bucket calibration. Counted only with `HAS_FLOW 1`; with nothing wired the pin floats and would count noise. |
| Reserved: Stage 2 SK6812 LED (via 74AHCT125) | **14** | O | Nothing fitted. Held LOW at boot by `pvOutputsOff()` (`pins::STAGE2_LED`). It is a JTAG pin (MTMS) and toggles during boot: whatever is connected later needs a 10 kΩ pull-down. Until 2026-11-21 it was the gate of measurement-load branch B (PWM load removed). |
| Reserved: Stage 2 roller-blind motor PWM (DRV8871) | **33** | O | Nothing fitted. Held LOW at boot by `pvOutputsOff()` (`pins::STAGE2_MOTOR_PWM`). Floats during reset: the motor driver input needs its own pull-down. Until 2026-11-21 it was the gate of measurement-load branch A (PWM load removed; the lamp relay planned for it the same day was cancelled). |
| test_marker button (to GND) | **27** | I, internal pull-up | Needs an internal pull-up (34–39 have none); not strapping. Press = LOW. |
| Tank float switch | **39** (VN) | I (polled) | Input-only, **no internal pull-up or pull-down**: requires an external pull-up (≈ 10 kΩ to 3.3 V). Default polarity (`FLOAT_LOW_LEVEL = 1`, `[ASSUMPTION]`): closes to GND when tank is OK and opens when low so a broken/unplugged wire pulls HIGH = `TANK_LOW` (fail-safe). Polled with `FLOAT_DEBOUNCE_MS` debounce only with `HAS_FLOAT 1`; keep `HAS_FLOAT 0` when nothing is wired so a floating pin does not trigger false alarms. |

Spare pins (kept free on purpose):

| GPIO | Note |
|---|---|
| 36 (VP) | ADC1, input-only: anemometer (pulse or analog, if approved) or a second analog channel. Needs an external pull-up for a reed/pulse output. GPIO35 went to the flow sensor (2026-11-21); GPIO39 went to the tank float switch (`HAS_FLOAT`). |
| 0, 2, 5, 12, 15 | Strapping — avoided. GPIO12 HIGH at reset selects 1.8 V flash and stops the board from booting. |

## I2C bus

```
ESP32 (21/22) ── [level shifter if the M5 side idles near 5 V — measure first] ── PaHub V2.1 (0x70)
   │                                                                              ├─ port "0" = ch0: INA226-10A, panel (0x41)
   │                                                                              └─ port "1" = ch1: INA226-10A, pump/battery (0x41), in the battery + line: bus V = bat_V every row; current = pump protection (ENABLE_PUMP 1)
   ├─ DS3231 RTC (0x68) + its AT24C32 EEPROM (0x57)
   └─ BME280 (0x76 or 0x77, set by SDO on the breakout)
```

- The two INA226-10A units both have the fixed address 0x41 (M5Stack docs), so each sits on its own PaHub channel; the firmware selects a channel before talking to that unit and deselects afterwards. PaHub channel selection follows the PCA9548A command byte (TI/NXP datasheet: bit *n* = 1 enables channel *n*).
- **Port label = chip channel.** Bench check 2026-11-05, moving one unit between ports and then testing the second unit alone: the PaHub port printed "*n*" is PCA9548A channel *n* ("0" → 0, "1" → 1). Both INA226-10A units answer. The scan in `tests/ina226` covers all 8 chip channels; M5 brings out ports 0–5.
- RTC and BME280 are on the main (upstream) bus, always reachable; none of 0x57, 0x68, 0x76/0x77 collide with 0x41 or 0x70.
- 100 kHz bus clock (long leads, several modules with their own pull-ups).
- **Logic level (open):** M5Stack units and the PaHub run from 5 V on the HY2.0 port; the docs do not state the I2C pull-up voltage. Before connecting to GPIO21/22, power the PaHub alone and measure idle SDA and SCL to GND. Near 5 V → use a bidirectional 3.3 V ↔ 5 V I2C level shifter (likely the supervisor's "I2C converter"). Near 3.3 V → direct connection is acceptable.

## Power and grounds

- ESP32 board from USB (bench) or from the 5 V buck (field). M5 units, PaHub: 5 V. DS3231, BME280, DS18B20, MAX3485: 3.3 V from the ESP32 board. microSD module: see BRINGUP.md (depends on whether it has a regulator).
- PYR20: 3.9–30 V DC (manufacturer manual) → from the 12 V adapter (field) or 5 V (bench). Its ground must be common with the ESP32 ground for the 0–2 V input.
- All grounds meet at one point (see the load-grounding note in PROJECT_STATE §4).

## PWM outputs

LEDC, 20 kHz, 11-bit resolution since 2026-11-13 (20 kHz is above hearing; 20 kHz × 2¹¹ = 40.96 MHz is within the 80 MHz APB clock, 12 bits would not be; `pv_config.h` checks this at compile time). The pump output (GPIO 32) and the two reserved Stage 2 outputs (GPIO 33, 14) are driven LOW by the first statement of `setup()` in every sketch in this folder (`pvOutputsOff()`: pump first, and for each pin the LOW level is written before the pin is made an output). Only the pump uses LEDC (channel 2, timer 1), and only with `ENABLE_PUMP 1` after a typed `PUMP` command.
