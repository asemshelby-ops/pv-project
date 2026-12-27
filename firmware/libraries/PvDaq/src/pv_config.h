// Pins and device constants for the Phase 0 logger. One place for all of them;
// keep firmware/PINMAP.md in step with this file. Every value has its source.
#pragma once
#include <stdint.h>

// ---- Build switches (decisions 2026-11-10) --------------------------------------------
#ifndef BUCKET_TEST
#define BUCKET_TEST 0      // 1 = the bucket-test build ("logger_bucket", BRINGUP section 14),
#endif                     // bench use only, never in the field: it switches the pump and the
                           // flow sensor on and lowers ONLY PUMP_D_MIN (0.15) and PUMP_I_DRY_A
                           // (0.05 A) so the low duties can be measured. Every other protection
                           // (over-current trip, sensor-loss stop, priming and dry times, the
                           // fuse in the pump line) is the same as in every other build.
#if BUCKET_TEST
#if defined(ENABLE_PUMP) || defined(HAS_FLOW)
#error "BUCKET_TEST 1 sets ENABLE_PUMP and HAS_FLOW itself: do not pass them as well"
#endif
#define ENABLE_PUMP 1
#define HAS_FLOW 1
#endif
#ifndef ENABLE_PUMP
#define ENABLE_PUMP 0      // 0 until the bucket test has replaced the assumed thresholds
                           // below (cooling is back in the paper since 2026-11-14, but the
                           // pump is not characterised): the pump is never driven
#endif                     // (pvOutputsOff still holds PUMP_PWM LOW: safety, not pump code).
                           // 1 = the pump driver with its protection (pv_pump.h) runs and the
                           // logger takes the PUMP serial commands (bucket test). Nothing in
                           // the firmware decides by itself to pump. build_all.py compiles
                           // this variant too ("logger_pump").
#define HAS_ANEMOMETER 0   // no anemometer in this phase: wind logged as NaN
#ifndef HAS_FLOW
#define HAS_FLOW 0         // 1 = the YF-S401 flow sensor is wired to GPIO35 (pv_flow.h).
#endif                     // Keep 0 while nothing is connected: the pin has no pull-up or
                           // pull-down and would count noise.
#ifndef ENABLE_WATER_GUARD
#define ENABLE_WATER_GUARD 1  // 1 = daily litre cap (CTRL_MAX_L_DAY) active once FLOW_PULSES_PER_L > 0
#endif
#ifndef ENABLE_PUMP_SELFTEST
#define ENABLE_PUMP_SELFTEST 1  // 1 = daily 2 s pump self-test in CTRL AUTO (pv_selftest_logic.h)
#endif
#ifndef ENABLE_MARKER_CODES
#define ENABLE_MARKER_CODES 1   // 1 = multi-press / long-press codes on GPIO27 (pv_marker_logic.h)
#endif
#ifndef ENABLE_PROBE_CHECK
#define ENABLE_PROBE_CHECK 1    // 1 = 10-min DS18B20 panel probe cross-check (pv_probe_logic.h)
#endif
#ifndef ENABLE_WASHOUT
#define ENABLE_WASHOUT 0        // 1 = return-to-trend lockout instead of fixed 15 min (Part 6);
#endif                          // keep 0 until first logging week fits the thermal model & thresholds
#ifndef ENABLE_BLOCKS
#define ENABLE_BLOCKS 0         // 1 = /schedule.csv spray-block scheduler (Part 7);
#endif                          // keep 0 until supervisor approves the scheduled-block protocol
#ifndef HAS_FLOAT
#define HAS_FLOAT 0        // 1 = tank low-level float switch wired to GPIO39 (external pull-up!)
#endif                     // Keep 0 while nothing is connected: GPIO39 is input-only with no
                           // internal pull-up and would float.
#ifndef HAS_WIFI
#define HAS_WIFI 0         // 1 = non-blocking Wi-Fi task, OTA (CTRL OFF only), Telegram alerts &
#endif                     // read-only status page (Part 8). Secrets in pv_secrets.h (gitignored).
// PV load (decision MAIN 2026-11-22): daily mode ONLY - PWM charge controller + 12 V battery +
// lamp, with no GPIO and no firmware (LOAD C). The fixed ~3 ohm resistor test mode is dropped
// (below ~950 W/m2 it held the module on the flat-current part of its I-V curve, so measured
// power hid the cooling gain); LOAD R stays in the firmware but is unused. The PWM measurement
// load, LAMP_RELAY and a third INA226 stay cancelled. Rows keep D = NaN, sweep_id = 0.

// ---- GPIO (firmware/PINMAP.md) ----------------------------------------------
namespace pins {
constexpr int I2C_SDA = 21;
constexpr int I2C_SCL = 22;
constexpr int ONEWIRE = 4;
constexpr int SD_SCK = 18;
constexpr int SD_MISO = 19;
constexpr int SD_MOSI = 23;
constexpr int SD_CS = 13;
constexpr int RS485_TX = 25;      // ESP32 TX -> MAX3485 DI ("TXD" on most modules)
constexpr int RS485_RX = 26;      // ESP32 RX <- MAX3485 RO ("RXD")
constexpr int PYR20_ANALOG = 34;  // ADC1_CH6
constexpr int PUMP_PWM = 32;
constexpr int FLOW_PULSE = 35;    // YF-S401 pulses -> PCNT; input-only, NO internal pull:
                                  // 10k/20k divider from the 5 V sensor output (PINMAP.md)
constexpr int STAGE2_MOTOR_PWM = 33;  // RESERVED, nothing fitted: Stage 2 roller-blind motor
                                     // (DRV8871). Held LOW at boot by pvOutputsOff().
constexpr int STAGE2_LED = 14;       // RESERVED, nothing fitted: Stage 2 SK6812 via 74AHCT125.
                                     // JTAG MTMS: toggles during boot. Held LOW by pvOutputsOff().
constexpr int MARKER_BUTTON = 27;  // to GND, internal pull-up
constexpr int FLOAT_SWITCH = 39;   // tank low-level float switch (VN): input-only, NO internal pull;
                                   // needs an external pull-up (e.g. 10 kOhm to 3.3 V) (PINMAP.md)
}  // namespace pins

// ---- I2C ------------------------------------------------------------------------
constexpr uint32_t I2C_CLOCK_HZ = 100000;      // long leads, several pull-ups
constexpr uint16_t I2C_TIMEOUT_MS = 50;        // longest ONE I2C transaction may take: the Wire
                                               // time-out (also the ESP32 core's default). A stuck
                                               // bus then costs each driver call a bounded time.
constexpr uint8_t PAHUB_ADDR = 0x70;           // M5Stack PaHub V2.1 default (M5 docs)
// PCA9548A channel numbers (bit n of the command byte). Bench check 2026-11-05, one unit
// moved between ports: the port printed "n" is chip channel n ("0" -> 0, "1" -> 1).
// The chip has 8 channels (TI/NXP datasheet); M5 brings out ports 0-5. Scans cover all 8.
constexpr uint8_t PAHUB_CHANNELS = 8;          // all chip channels, for scans and range checks
constexpr uint8_t PAHUB_CH_PANEL = 0;          // panel unit in port "0" (verified)
constexpr uint8_t PAHUB_CH_PUMP = 1;           // pump unit in port "1" (verified); only
                                               // talked to with ENABLE_PUMP 1
constexpr uint8_t INA226_ADDR = 0x41;          // M5Stack Unit INA226-10A, fixed (M5 docs)
constexpr float INA226_10A_SHUNT_OHM = 0.005f; // 5 mOhm (M5 docs; also their ESPHome config)
constexpr float INA226_10A_MAX_A = 10.0f;      // +/-10 A rating (M5 docs)
constexpr uint8_t DS3231_ADDR = 0x68;          // used by RTClib
constexpr uint8_t BME280_ADDR_A = 0x76;        // SDO low
constexpr uint8_t BME280_ADDR_B = 0x77;        // SDO high

// ---- PYR20 (INFWIN UM-PYR20 manual) ---------------------------------------------
constexpr uint8_t PYR20_SLAVE = 1;             // default address
constexpr uint32_t PYR20_BAUD = 9600;          // default, 8N1
constexpr uint16_t PYR20_REG_SR = 0x0000;      // solar radiation, UINT16, 0-2000 = 0-2000 W/m2
constexpr uint8_t PYR20_FC = 0x04;             // manual: FC 3 or 4; its read example uses 4

// ---- PWM (LEDC) -------------------------------------------------------------------
constexpr uint32_t PWM_FREQ_HZ = 20000;        // pump: above hearing
constexpr uint8_t PWM_RES_BITS = 11;           // 2048 duty steps (doc 07 section 2)
// The LEDC timer counts 2^bits steps per PWM period from the 80 MHz APB clock, so
// frequency x 2^bits must not exceed 80 MHz: 20 kHz x 2048 = 40.96 MHz fits, 12 bit
// (81.92 MHz) would not. The build stops here if either value is changed beyond that.
static_assert((uint64_t)PWM_FREQ_HZ << PWM_RES_BITS <= 80000000ULL,
              "PWM_FREQ_HZ x 2^PWM_RES_BITS exceeds the 80 MHz LEDC clock");

// ---- Pump protection (pv_pump_logic.h; used only with ENABLE_PUMP 1) ---------------------------
// NONE of these is a property of our pump: nobody has measured it. The only figures we
// have are seller listings of the R385 (6-12 V, 0.5-0.7 A under load; twin/params.py).
// The currents are what the pump's INA226 reads, i.e. the MEAN supply current, which
// falls with the PWM duty. Set all of them from the bucket test with the real nozzles:
// current at each duty with water, the same while the pump still draws air, the lowest
// duty at which it starts, and the current with the outlet blocked for a moment.
constexpr uint32_t PUMP_RAMP_MS = 1000;        // [ASSUMPTION] soft start, duty 0 -> 1
constexpr uint32_t PUMP_RAMP_MAX_STEP_MS = 20; // a busy loop advances the ramp by 2 % at most
// Lowest running duty and dry-run current: the bucket-test build lowers these two only, so
// the low duties can be tried. Replace the normal values with the measured ones (BRINGUP 14).
#if BUCKET_TEST
constexpr float PUMP_D_MIN = 0.15f;            // bucket test only: lets PUMP 15..45 be tried
#else
constexpr float PUMP_D_MIN = 0.50f;            // [ASSUMPTION] lowest running duty; the twin's
                                               // placeholder (6 V of 12 V, seller listing)
#endif
constexpr float PUMP_I_TRIP_A = 1.5f;          // [ASSUMPTION] about twice the listed 0.7 A
constexpr uint32_t PUMP_I_TRIP_N = 3;          // readings in a row (~35 ms each)
#if BUCKET_TEST
constexpr float PUMP_I_DRY_A = 0.05f;          // bucket test only: low duties draw little
#else
constexpr float PUMP_I_DRY_A = 0.20f;          // [ASSUMPTION] below the listed 0.5 A; the
                                               // dry-running current is NOT known
#endif
constexpr uint32_t PUMP_PRIME_MS = 10000;      // [ASSUMPTION] time allowed to draw water
constexpr uint32_t PUMP_DRY_MS = 3000;         // [ASSUMPTION] low current this long = dry
constexpr uint32_t PUMP_INA_FAIL_LIMIT = 3;    // failed readings in a row that stop the pump

// ---- Control loop (PROPOSAL pending the supervisor; pv_ctrl_logic.h) ----------------------------
// Used only in CTRL AUTO, which needs ENABLE_PUMP 1 and is never allowed in the bucket build.
// The arms are the duties of the bucket test (BRINGUP 13/14); the serial command ARMS changes
// them (saved in NVS). AUTO is REFUSED while an arm above 0 is below PUMP_D_MIN: with the
// assumed 0.50 that is the 30 % arm, until the bucket test sets PUMP_D_MIN.
constexpr uint8_t CTRL_ARMS[] = {0, 30, 50, 70, 100};   // percent duty; 0 = no spray (control)
constexpr uint32_t CTRL_SPRAY_S = 60;          // [ASSUMPTION] length of one event, soft start
                                               // included; to be set from the cooling tests
// Gates and caps (pv_ctrl_logic.h). An alarm that fails one is logged as skipped, uses no arm.
constexpr uint32_t CTRL_LOCKOUT_MIN = 15;      // [ASSUMPTION] no new event this long after the
                                               // last one's spray: the re-heat after its own
                                               // cooling (thermal tau ~6 min) is not a spike
constexpr float CTRL_G_MIN = 400.0f;           // [ASSUMPTION] W/m2: below it a spike costs little
constexpr float CTRL_BAT_MIN_V = 12.2f;        // [ASSUMPTION] resting voltage of a 12 V AGM at
                                               // roughly half charge; not from our battery's sheet
constexpr uint32_t CTRL_MAX_EVENTS_DAY = 12;   // [ASSUMPTION] events per UTC day, every arm
constexpr uint32_t CTRL_MAX_SPRAY_S_DAY = 900; // [ASSUMPTION] spray seconds per UTC day
constexpr float CTRL_MAX_L_DAY = 4.0f;         // [ASSUMPTION] L per UTC day (4.0 L of a 5 L tank);
                                               // set from tank size and first spray week; inactive
                                               // while FLOW_PULSES_PER_L == 0 (falls back to spray s)
constexpr uint32_t CTRL_FLOW_CHECK_S = 15;     // [ASSUMPTION] spraying this long with no flow
                                               // pulse = no flow (above PUMP_PRIME_MS 10 s)
constexpr uint32_t CTRL_MARK_VALID_MIN = 30;   // [ASSUMPTION] a marker press tags an alarm
                                               // this long after it (shade test ~20 min)

// ---- Tank float switch (pv_float_logic.h; used only with HAS_FLOAT 1) ---------------------------
constexpr uint32_t FLOAT_DEBOUNCE_MS = 2000;   // [ASSUMPTION] ms; switch must stay in new state this
                                               // long to ignore water slosh; verify on the bench
constexpr int FLOAT_LOW_LEVEL = 1;             // [ASSUMPTION] 1 = HIGH is tank low (switch closes to
                                               // GND when full, so an open/broken wire pulls HIGH via
                                               // the external pull-up and fails safe to TANK_LOW);
                                               // confirm switch polarity on the bench

// ---- Daily pump self-test (pv_selftest_logic.h; used only with ENABLE_PUMP_SELFTEST 1) ---------
// All limits are placeholders until the bucket test measures 100 % duty wet/dry/blocked currents
// and flow (BRINGUP 14). Runs once per UTC day in CTRL AUTO only, through the normal pump driver.
constexpr uint32_t SELFTEST_UTC_MIN = 6 * 60;      // [ASSUMPTION] 06:00 UTC = 09:00 Makkah local;
                                                   // set from morning cleaning/field schedule
constexpr uint32_t SELFTEST_WINDOW_MIN = 30;       // [ASSUMPTION] minutes after SELFTEST_UTC_MIN in
                                                   // which the daily self-test may start (reboot margin)
constexpr uint32_t SELFTEST_RUN_MS = 2000;         // [ASSUMPTION] 2 s run at 100 % duty (includes 1 s
                                                   // soft start); verify flow stabilization in bucket test
constexpr uint32_t SELFTEST_SETTLE_MS = 1000;      // [ASSUMPTION] ignore first 1 s (soft-start ramp) when
                                                   // recording current; set from bucket test ramp trace
constexpr float SELFTEST_I_LOW_A = 0.20f;          // [ASSUMPTION] median I below this = DRY_OR_OPEN;
                                                   // set from bucket test (dry vs 100 % wet current)
constexpr float SELFTEST_I_HIGH_A = 1.20f;         // [ASSUMPTION] median I above this = JAM (below the
                                                   // 1.5 A hard trip); set from bucket test blocked-outlet I
constexpr float SELFTEST_FLOW_MIN_LMIN = 0.30f;    // [ASSUMPTION] L/min min flow at 100 % when calibrated
                                                   // (YF-S401 lower range 0.3 L/min); set from bucket test
constexpr uint32_t SELFTEST_MIN_PULSES = 5;        // [ASSUMPTION] min raw pulses in 2 s when uncalibrated
                                                   // (FLOW_PULSES_PER_L == 0); set from bucket test

// ---- Marker press codes (pv_marker_logic.h; used with ENABLE_MARKER_CODES 1) -------------------
constexpr uint32_t MARKER_DEBOUNCE_MS = 40;        // [ASSUMPTION] ms contact bounce filter on GPIO27;
                                                   // verify tactile button on the bench
constexpr uint32_t MARKER_MIN_PRESS_MS = 50;       // [ASSUMPTION] ms; shorter taps ignored as glitches
constexpr uint32_t MARKER_WINDOW_MS = 2000;        // [ASSUMPTION] ms multi-press decode window (1/2/3 short)
constexpr uint32_t MARKER_LONG_MS = 2000;          // [ASSUMPTION] ms hold >= this = long press (shade off)

// ---- DS18B20 probe cross-check (pv_probe_logic.h; used with ENABLE_PROBE_CHECK 1) --------------
constexpr uint32_t PROBE_CHECK_S = 600;            // [ASSUMPTION] 10 min interval between panel checks
constexpr uint32_t PROBE_FAULT_MIN = 30;           // [ASSUMPTION] 30 min persistence (3 checks) to flag;
                                                   // set after the first logging week
constexpr float PROBE_DEV_MAX_C = 3.0f;            // [ASSUMPTION] degC max offset from T1..T5 median;
                                                   // set from water-bath calibration + first logging week
constexpr float PROBE_LSB_C = 0.0625f;             // DS18B20 12-bit LSB (Maxim datasheet, 1/16 degC)
constexpr float PROBE_MEDIAN_MOVE_C = 0.0625f;     // [ASSUMPTION] min median shift over 30 min before
                                                   // flagging an unchanged probe as stuck; check first week
// Detectors on the good back-sheet probes (decision Asim 2026-12-21): a probe is bad when empty,
// 85 / -127 degC, or flagged in probe_flag (probe_detector_inputs, pv_probe_logic.h). The
// on-board detectors use the mean of the good T1..T5 when at least this many are good, else the
// row gets no detector output (ST_DET_SKIPPED). MUST equal config.MIN_GOOD_PROBES (PC side;
// tests/test_board_probe_rule.py checks it).
constexpr int MIN_GOOD_PROBES = 3;

// ---- Return-to-trend lockout (pv_washout_logic.h; behind ENABLE_WASHOUT 0) ---------------------
// Uses the steady-state Faiman thermal model already in twin/thermal.py and CLAUDE.md:
//   T_exp = T_a + G / U_eff,   with U_eff = u0 + u1 * v_ref (no anemometer yet).
constexpr float WASHOUT_U_EFF = 38.68f;            // [ASSUMPTION] W/(m2 K) = 25.0 + 6.84 * 2.0 m/s
                                                   // (pvlib Faiman defaults in CLAUDE.md); fit after week 1
constexpr float WASHOUT_DT_C = 1.0f;               // [ASSUMPTION] degC; unlocked once T_mod >= T_exp - DT;
                                                   // set after the first logging week
constexpr uint32_t WASHOUT_MIN_LOCKOUT_MIN = 5;    // [ASSUMPTION] min hard floor before next spray
constexpr uint32_t WASHOUT_MAX_LOCKOUT_MIN = 30;   // [ASSUMPTION] min hard ceiling if T never recovers

// ---- Spray-block scheduler (pv_sched_logic.h; behind ENABLE_BLOCKS 0) --------------------------
constexpr uint32_t SCHED_GRACE_S = 60;             // [ASSUMPTION] s window after start_utc to launch block
constexpr uint32_t SCHED_MAX_BLOCK_MIN = 15;       // [ASSUMPTION] max minutes accepted per /schedule.csv line
                                                   // (safety guard against CSV typos; <= CTRL_MAX_SPRAY_S_DAY)

// ---- Wi-Fi, OTA & Telegram (pv_wifi_logic.h / pv_wifi.h; behind HAS_WIFI 0) --------------------
// Runs on its own FreeRTOS task (core 0) with bounded timeouts; never blocks logging or pump safety.
constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS = 10000;  // [ASSUMPTION] ms per Wi-Fi connect attempt
constexpr uint32_t WIFI_RETRY_BACKOFF_MS = 30000;    // [ASSUMPTION] ms wait before reconnecting if down
constexpr uint32_t WIFI_HTTP_TIMEOUT_MS = 5000;      // [ASSUMPTION] ms Telegram HTTPS request timeout
constexpr uint32_t WIFI_SUNSET_UTC_MIN = 15 * 60;    // [ASSUMPTION] 15:00 UTC = 18:00 Makkah daily summary
constexpr uint16_t WIFI_HTTP_PORT = 80;              // read-only status web page port
constexpr uint16_t WIFI_OTA_PORT = 3232;             // ArduinoOTA port (active ONLY in CTRL OFF)
constexpr uint32_t WIFI_OTA_CONFIRM_MS = 60000;      // [ASSUMPTION] ms healthy loop uptime before marking
                                                     // a newly flashed OTA image valid (rollback guard)

// ---- Flow sensor (pv_flow.h; used only with HAS_FLOW 1) ------------------------------------------
constexpr float FLOW_PULSES_PER_L = 0.0f;      // NOT KNOWN for our YF-S401 (seller figures
                                               // differ). 0 = log raw pulses only. Fill in
                                               // from the bucket test (BRINGUP 14: pulses / litres)
constexpr uint32_t FLOW_GLITCH_NS = 10000;     // PCNT ignores pulses shorter than 10 us; the
                                               // ESP32 filter cannot go above ~12.7 us
                                               // (1023 cycles of the 80 MHz clock)

// ---- Logging -------------------------------------------------------------------------
constexpr uint32_t SAMPLE_PERIOD_MS = 10000;   // one CSV row every 10 s (CLAUDE.md)
constexpr uint32_t EVENT_FLUSH_BUDGET_MS = 1000;  // [ASSUMPTION] max ms per row for writing
                                                  // queued events in pvlog_commit(); matches
                                                  // PVSTORE_FLUSH_BUDGET_MS. Remaining events
                                                  // wait in RAM for later rows, in order.
