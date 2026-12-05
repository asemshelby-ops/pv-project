# PYR20 Modbus No-Reply Diagnosis (`RX: (nothing)`)

**Bench symptom (2026-11-22/23):** INFWIN PYR20 via RS485 transceiver on 3.3 V, `TXD -> GPIO25`, `RXD -> GPIO26`, address `1`, `9600 8N1`, FC4 reg `0x0000`. Result was `RX: (nothing)` even after swapping A/B, swapping TX/RX, confirming 5 V at the PYR20, and fixing screw terminals.

---

## 1. Code Audit Summary (`PvPyr20Modbus` & `tests/pyr20_modbus`)

| Check | Result in current code | Verdict |
|---|---|---|
| **DE/RE direction pin** | **Not driven.** `PvPyr20Modbus` (`pv_pyr20.h/.cpp`) has no direction GPIO. `docs/STATUS.md` assumes an **auto-direction** RS485 board (4 MCU pins: `VCC, GND, TXD, RXD`). | **Prime hardware mismatch** if our board has `DE`/`RE` pins. |
| **Plain MAX3485 / MAX485 wiring & code change** | If the module has `DE` and `/RE` pins (8-pin board with `RO, RE, DE, DI`): tie `DE` + `/RE` together and connect to a free output GPIO (recommended: **GPIO33** with a **10 kΩ pull-down to GND**, unused in Phase 0). Firmware must drive `DE/RE` **HIGH** before `Serial2.write()`, wait for `Serial2.flush()`, then drive **LOW** to receive. | Supported via `#define RS485_DERE_PIN 33` in `tests/rs485_diag`. |
| **5 V-only MAX485 on 3.3 V** | `BRINGUP.md` powers the module from **3.3 V** assuming a true 3.3 V `MAX3485`/`SP3485`. Many AliExpress boards carry a 5 V-only `MAX485`/`SP485` (`VCC min = 4.75 V`) or 5 V auto-direction circuit that fails at 3.3 V. | **Top suspect.** Check the IC marking on the chip. |
| **FC4 vs FC3** | INFWIN manual allows FC3 or FC4 on reg `0x0000` (example uses FC4). `pyr20_modbus.ino` already sends **both** FC4 and FC3 every 2 s. A wrong FC would return a Modbus exception frame, not silence. | **Not the cause.** |
| **CRC-16 & UART config** | Standard Modbus RTU CRC-16 (`0xA001`, init `0xFFFF`, LSB-first) passes all 3 manual vectors (`31 CA`, `B8 FC`, `C5 B3`). `Serial2.begin(9600, SERIAL_8N1, 26, 25)` maps `RX=GPIO26`, `TX=GPIO25`, `8N1`. | **Correct.** |
| **Inter-frame timing & echo bug** | `300 ms` reply timeout and `15 ms` end-of-frame silence (`> 3.5` chars = `4.0 ms` at 9600 baud) are sound. (Minor: no explicit `t3.5` pause before back-to-back calls, irrelevant on `2 s` loops.) **Hidden clue in `pyr20_modbus.ino`:** if the transceiver echoed our 8-byte TX and the sensor did not reply, `pv_pyr20.cpp` strips the echo (`rxLen = 0`) and `pyr20_modbus.ino` prints `RX: (nothing)` without showing `[echo of the request removed]`. | `tests/rs485_diag` always prints **unstripped raw RX hex** and adds a `15 ms` pre-TX gap. |

---

## 2. Ranked List of Likely Causes

1. **Missing `DE`/`/RE` drive (plain MAX485/MAX3485 board instead of auto-direction)**
   If the board has `DE` and `/RE` pins left unconnected or tied statically, the chip is stuck in either RX-only (never transmits onto A/B) or TX-only (`RO` high-Z, ESP32 receives nothing). Swapping A/B or TX/RX cannot fix it.
2. **5 V-only `MAX485`/`SP485` (or 5 V auto-direction circuit) powered from 3.3 V**
   A 5 V `MAX485` at 3.3 V operates below its `4.75 V` minimum supply: bus differential drive collapses or the auto-direction switch fails to toggle.
   > **Safety warning:** If you test a 5 V-only module at `VCC = 5 V`, **never** wire its `RO`/`RXD` output directly to ESP32 `GPIO26` (ESP32 is not 5 V-tolerant). Put a **10 kΩ series + 20 kΩ to GND** divider on `RO/RXD -> GPIO26` (`5 V × 20/30 = 3.33 V`). `TX -> DI` and `GPIO -> DE/RE` work directly from 3.3 V (`V_IH = 2.0 V`).
3. **Dual-output PYR20 wire-colour mismatch or missing common GND**
   `BRINGUP.md` §7 notes that its wire colours (`red/black/yellow/white`) are from the **RS485-only** manual, while our unit is the **dual-output** model (`RS485 + 0–2 V`, 5 wires). If the 0–2 V analog wire was mistaken for A or B, swapping A/B will always stay silent. Also, PYR20 supply `GND` must be tied to ESP32/transceiver `GND` so the RS485 common-mode voltage stays in range.
4. **Non-default Modbus address or baud rate on the PYR20**
   Factory default is address `1`, `9600 8N1`, but units can ship at another address or baud (`4800` or `19200`). Wrong address/baud produces silence or CRC errors.
5. **Two faults at once (e.g., TX/RX and A/B never right simultaneously, or bad GPIO25/26 path)**
   Testing TX/RX swap separately from A/B swap misses the case where both were inverted. A broken jumper or bad Freenove extension-board trace on GPIO25/26 also causes total silence.
6. **Bus idle bias / missing 120 Ω termination, or faulty transceiver / PYR20 RS485 stage**
   Rare on short bench leads, but an un-biased bus floating near `0 V` differential can drop frames. A dead transceiver chip or dead PYR20 RS485 output stage is last to suspect after Steps 1–6 below.

---

## 3. Step-by-Step Bench Checklist (One Change at a Time)

Flash the diagnostic sketch:
```bash
python firmware/build_all.py rs485_diag
arduino-cli upload -p COM3 --input-dir out/firmware_build/rs485_diag firmware/tests/rs485_diag
arduino-cli monitor -p COM3 -c baudrate=115200
```

| Step | Change / Action (one thing only) | Pass criterion | If it fails |
|---:|---|---|---|
| **1. Prove ESP32 UART2 pins** | Unplug the RS485 transceiver completely. Put one jumper directly from **GPIO25 to GPIO26**. Type `L` + Enter in `rs485_diag` (or set `#define RS485_LOOPBACK 1`). | `LOOPBACK PASS` at 4800, 9600, 19200 (`RX` equals `01 04 00 00 00 01 31 CA`). | Bad jumper, wrong extension-board header pins, or damaged GPIO25/26. Fix before touching RS485. |
| **2. Identify the RS485 board** | Read the text printed on the 8-pin IC (use phone camera zoom) and count MCU-side pins: 4 pins (`VCC, GND, TXD, RXD`) = auto-direction; 6+ pins (`RO, RE, DE, DI`) = manual `DE/RE`. | Know exact chip (`MAX3485`/`SP3485` = 3.3 V; `MAX485`/`SP485` = 5 V) and board type. | — |
| **3. Fix transceiver power (if 5 V chip)** | If chip is `MAX485`/`SP485`: power transceiver `VCC` from **5 V** and put a **10 kΩ / 20 kΩ voltage divider** between `RO`/`RXD` and `GPIO26`. If chip is `MAX3485`/`SP3485`: keep on **3.3 V**. | Multimeter reads `5.0 V` at transceiver VCC and `<= 3.4 V` on GPIO26 side of divider (or `3.3 V` for MAX3485). | Do **not** connect 5 V `RO` straight to GPIO26. |
| **4. Wire `DE`/`/RE` (if manual board)** | If the board has `DE` and `RE` pins: tie `DE` + `RE` together → **GPIO33** with a **10 kΩ pull-down to GND**. Set `#define RS485_DERE_PIN 33` in `rs485_diag.ino`, rebuild, and upload. | Banner prints `DE/RE pin : GPIO33`. | If auto-direction board (no `DE`/`RE` pins), keep `RS485_DERE_PIN -1`. |
| **5. Prove PYR20 power & wire colours** | Read the wire-colour tag/label on the dual-output PYR20 cable (do not assume the RS485-only colours). Confirm **PYR20 GND is tied to ESP32 GND**. Measure the PYR20 **0–2 V analog wire** to GND with a multimeter while shining a phone torch on the dome. | Analog voltage rises smoothly when lit (proves sensor is alive and powered) and A/B wires match the cable label. | If analog stays `0.000 V` in bright light, fix PYR20 power/wiring first. |
| **6. Run `rs485_diag` (`Q`, then `S`)** | Reconnect transceiver (`GPIO25 -> TXD/DI`, `GPIO26 <- RXD/RO`, `A -> PYR20 A`, `B -> PYR20 B`). Type `Q` (quick check) then `S` (full scan: 4800/9600/19200 × addr `1..10` & `0xFF` × FC4/FC3). | **`HIT!`** with a sensible `W/m2` value that rises under a torch. | Interpret raw RX output below. |
| **7. Branch on raw RX hex** | **If `ECHO ONLY`**: ESP32 ↔ transceiver logic works; swap **A/B** once and re-run `S`.<br>**If `CRC MISMATCH` / garbage**: bytes are arriving; check scan results for another baud or swap **A/B**.<br>**If `(nothing)`**: test the remaining combinations of `(TX/RX straight/swapped) × (A/B straight/swapped)` one at a time, and try a **120 Ω resistor** across A–B. | **`HIT!`** found on one combination. | Swap in a spare 3.3 V auto-direction (or known-good MAX3485) transceiver, or test PYR20 on a PC USB-RS485 adapter. Fallback: `pyr_mV` (GPIO34 analog) works above ~150 mV (`tests/pyr20_analog`). |

Once a working setup is found:
- If `DE/RE` was needed, add an optional `de_re_pin` to `PvPyr20Modbus` (and `PINMAP.md` / `pv_config.h`) in a follow-up commit.
- If a non-default baud or address was found, either update `PYR20_BAUD`/`PYR20_SLAVE` in `pv_config.h` or verify register `0x0200..0x0207`.
