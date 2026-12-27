// Phase 0 data logger. Every 10 s (millis schedule, no drift): read every sensor, leave
// the fields of a failed one empty, and write one CSV row to the microSD card and to
// Serial. Columns: the schema of CLAUDE.md + wind (data/schema.py COLUMNS), then p (the
// NASIM-GBT probability; no wind, double precision) and alarm, then five columns:
// D, load_mode, sweep_id, uptime_ms, status. D and sweep_id are always NaN and 0 (the logger
// controls no load). load_mode says what the module feeds (decision 2026-11-21): "controller"
// (daily: PWM charge controller + battery + lamp, the only mode since MAIN 2026-11-22) or
// "resistor" (the dropped fixed ~3 ohm test mode: LOAD R is kept but UNUSED), set by the serial
// command LOAD C | LOAD R and kept in NVS across reboots.
// alarm holds one bit per on-board detector (data/schema.py ALARM_BITS): 1 = NASIM-GBT,
// 2 = threshold rule, 4 = CUSUM; values add up, 0 = no alarm. All three see the same rows.
// CSV v2 (2026-11-21) appends, after status: T6, T7, pyr_mV, sens_fail, one fail counter
// per sensor (f_T1 ... f_sd), ring_rows, ring_dropped, cycle_ms. The header and the row
// text are built in PvDaq/src/pv_log_logic.c (pvlog_header, pvlog_format_row); every block
// of rows starts with the line "# nasim-logger-csv v3" and the header. CSV v3 (2026-11-21)
// appends bat_V: the 12 V battery's voltage, the bus voltage of the pump INA226 (PaHub
// port 1, in the battery + line), read at every row in every build. CSV v4 (control loop,
// PROPOSAL pending the supervisor) appends ctrl_mode: off | manual | auto (CTRL command).
//
// ROBUSTNESS (docs/paper/13-logger-robustness.md): what is read, retried, counted and
// reported is decided in pv_log_logic.c, which is also compiled on the PC and tested with
// fake drivers (tests/test_logger_robustness.py). This sketch only connects it to the
// real drivers (the io... functions below), runs the detectors and writes the files.
//
// CARD AND WATCHDOG (same document, sections 5 and 6): rows, events and markers go to the
// card through pv_store_logic.c. While the card is missing or a write fails they wait in
// a ring buffer on the ESP32's own flash (LittleFS) and are copied to the card, in order,
// when it is back; the card is tried again at every row and is NEVER formatted here. The
// task watchdog watches loop(): if it does not come round for LOOP_WDT_MS the chip resets,
// and the next boot writes the reset reason and the last stage reached to /events.csv.
//
// Timestamps are UTC (the DS3231 holds UTC). Missing value = empty field. Lines starting
// with '#' on Serial are status messages, not data. Files: /YYYYMMDD.csv per day (UTC
// date), /markers.csv for button presses, /rom_scan.txt for the DS18B20 ROMs found at boot,
// /events.csv for things that are reported once (a boot, a sensor failing, an unknown ROM,
// the card going and coming back).
// A row is never dropped: without a valid RTC time it is written with empty date and time,
// its uptime_ms and the ST_RTC_INVALID status bit (bits: PvDaq/src/pv_status.h), into the
// last day file used since boot, or /nodate.csv if there was none.
// Build: python firmware/build_all.py logger   (adds the include paths to export/c).
//
// With the pump (ENABLE_PUMP 1 in pv_config.h; PvDaq/src/pv_pump.h): the serial commands
// PUMP <percent> | PUMP OFF | PUMP RESET drive it for the bucket test, with soft start and
// the over-current / dry-run cut-off from the pump's INA226. /pump_log.csv = starts, stops
// and trips; /PPYYYYMMDD.csv = one row per 10 s row in which the pump ran or water flowed.
// With the flow sensor (HAS_FLOW 1; PvDaq/src/pv_flow.h): pulses on GPIO35 are counted by
// the PCNT hardware and written to the same /PPYYYYMMDD.csv (flow_pulses, flow_Lmin).
// These two files go straight to the card (no LittleFS ring): bench and spray-test use.
//
// CONTROL MODES (PROPOSAL, pending the supervisor; PvDaq/src/pv_ctrl_logic.h): CTRL OFF
// (default) | CTRL MANUAL | CTRL AUTO, kept in NVS (namespace "pvdaq", key "ctrl_mode"), an
// event per change and per boot, the mode in the ctrl_mode column of every row. OFF: the
// pump never runs. MANUAL: only the typed PUMP commands (the bucket test types CTRL MANUAL
// first). AUTO: only in a build with ENABLE_PUMP 1 that is not the bucket-test build.
// In AUTO a NASIM alarm takes the next arm of the randomized design (ARMS; block
// randomization, seed and position kept in NVS key "ctrl_state") and runs the pump at that
// arm's duty for CTRL_SPRAY_S with the pump's soft start; arm 0 = an event without spray.
// Only if every gate holds (pv_config.h control block): no lockout, daily caps not reached,
// irradiance >= CTRL_G_MIN, bat_V >= CTRL_BAT_MIN_V, pump not tripped, flow sensor answering.
// Otherwise the alarm is logged as skipped with its reason. A pump trip or no flow ends an
// event. The marker button in AUTO tags the next alarm as a controlled spike (shade cloth).
// CSV v5: event_id and arm on every row of a running event (empty otherwise); one line per
// event, per skipped alarm and per event a reboot cut short in /ctrl_events.csv (through the
// same card / LittleFS store as the rows; columns: pv_ctrl_logic.c ctrl_events_header).
//
// SAFETY: the pump output is held LOW while ENABLE_PUMP is 0; with ENABLE_PUMP 1 it starts
// LOW, and in modes OFF and MANUAL nothing in this sketch pumps by itself (no alarm, no
// temperature): only a typed command in MANUAL turns it on. The PV load (charge controller, daily) has no GPIO.
// The alarms are only logged; NASIM is trained and the baselines are tuned on SYNTHETIC
// data: all must be redone on real data before they drive anything.
#include <PvDaq.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include <pv_flashring.h>
#include <pv_flow.h>
#include <pv_log_logic.h>
#include <pv_pump.h>
#include <Preferences.h>
#include <pv_status.h>
#include <pv_ctrl_logic.h>
#include <pv_float_logic.h>
#include <pv_marker_logic.h>
#include <pv_probe_logic.h>
#include <pv_sched_logic.h>
#include <pv_selftest_logic.h>
#include <pv_store_logic.h>
#include <pv_wifi.h>
#if HAS_WIFI
#if __has_include("pv_secrets.h")
#include "pv_secrets.h"
#else
#include "pv_secrets.example.h"
#endif
#endif

extern "C" {  // export/c is C, compiled here through nasim_core.c / nasim_model.c
#include "nasim.h"
#include "nasim_tuned.h"
void nasim_score_nowind(real *input, real *output);
}

// ---- configuration -------------------------------------------------------------------
// Detector settings: generated, never typed here. nasim_tuned.h = the run's tuned.json
// (analysis/export_model.py); nasim_config.h = config.py.
static const real NASIM_P_THRESHOLD = NASIM_TUNED_P_THRESHOLD;
static const int NASIM_PERSIST = NASIM_GBT_PERSIST;
static const real THR_RISE_C = NASIM_TUNED_THR_RISE_C;        // threshold rule, degC in 10 min
static const real CUSUM_KAPPA_C = NASIM_TUNED_CUSUM_KAPPA_C;  // CUSUM allowance, degC per row
static const real CUSUM_H_C = NASIM_TUNED_CUSUM_H_C;          // CUSUM alarm level, degC
static const int NASIM_START_MIN = 6 * 60;    // detector window = synthetic day window,
static const int NASIM_END_MIN = 18 * 60;     // config.DAY_START / DAY_END (local time)
static const int32_t UTC_OFFSET_S = 3 * 3600; // Makkah = UTC+3: NASIM's time inputs are local
static const uint8_t RESYNC_EVERY = 6;        // re-find the RTC second edge every 60 s
// A sensor that failed is started and read again at the very next row (pv_log_logic.c).
static const uint32_t FAIL_REPORT_AFTER = 3;  // failed rows in a row before the ONE report
static const uint32_t ROM_SCAN_EVERY = 6;     // 1-Wire bus scan for unknown ROMs every 60 s
static const uint8_t I2C_RESTART_AFTER = 3;   // rows with RTC, BME280 and PaHub all silent
// A row with a missing detector input is skipped by the detector, which keeps its state.
// Only this many skipped rows in a row clear the state (the 10 s spacing the features
// assume is then too far off). The value is config.py DET_RESET_AFTER_FAILS, through the
// generated nasim_config.h: the offline analysis (analysis/ingest.py) uses the same one.
static const uint8_t DET_RESET_AFTER_FAILS = NASIM_DET_RESET_AFTER_FAILS;

// DS18B20 columns by ROM: row 0 = T1 ... row 6 = T7. T1..T5 are the back-sheet sensors
// (the detectors' inputs); T6 and T7 are the two further probes on the bus.
// TODO(user): fill in the rows after the water-bath cross-calibration and mounting. The
// boot ROM scan (Serial and /rom_scan.txt) prints every ROM it finds as a ready-made row,
// e.g. 28-FF-64-1E-0F-00-00-A1 -> {0x28, 0xFF, 0x64, 0x1E, 0x0F, 0x00, 0x00, 0xA1}.
// A column is ALWAYS the probe with the ROM of its row, never a position in the bus
// search. A row left at zero means "no probe for this column": the column stays empty;
// for T1..T5 the row also carries ST_TROM_UNMAPPED and the detectors do not run. A probe
// that is unplugged leaves only its own column empty.
// T1..T5 filled 2026-11-18 (bench bring-up, hand-warming test; labels on the cables T1..T5).
// Bench mapping only: the positions on the back sheet are set when the sensors are mounted.
static const uint8_t T_ROM[PVLOG_N_T][8] = {
    {0x28, 0x89, 0x59, 0xD5, 0x00, 0x00, 0x00, 0x84},  // T1
    {0x28, 0xE7, 0x85, 0xD2, 0x00, 0x00, 0x00, 0xAD},  // T2
    {0x28, 0x7C, 0x4D, 0xD6, 0x00, 0x00, 0x00, 0xF6},  // T3
    {0x28, 0x0F, 0xA6, 0xD2, 0x00, 0x00, 0x00, 0x93},  // T4
    {0x28, 0x3F, 0x12, 0xD3, 0x00, 0x00, 0x00, 0xA1},  // T5
    {0},                                               // T6 (not fitted)
    {0},                                               // T7 (not fitted)
};

// Loop watchdog (always on since 2026-11-21): if loop() does not come round for this long
// the chip resets and logging starts again by itself. 30 s = three row periods, and well
// above the longest pass that is still normal: every sensor at its time-out (about 7 s
// [EST], doc 13 section 2) + a failed card mount + the 1 s flush + the RTC edge (1.1 s).
// [ASSUMPTION]; check on the bench (doc 13 section 9, step 4). This reset does not stop the
// pump by itself (pv_pump.h, SAFE STATE); pvOutputsOff() at the start of setup() does.
static const uint32_t LOOP_WDT_MS = 30000;
static const uint32_t HEALTH_EVERY = 360;     // rows between two "health" events (1 h)
// Button presses: one file, one format (BRINGUP.md step 9; Part 4 appends code,meaning).
static const char MARKERS_PATH[] = "/markers.csv";
static const char MARKERS_HEADER[] = "date,time,millis,code,meaning";

// ---- devices -----------------------------------------------------------------------------
PvDs3231 rtc;
PvBme280 env;
PvPaHub hub;
PvIna226 panel("INA226 panel", &hub, PAHUB_CH_PANEL);
PvDs18b20 probes(pins::ONEWIRE);
PvPyr20Modbus pyr(Serial2, pins::RS485_RX, pins::RS485_TX);
PvPyr20Analog pyr_analog(pins::PYR20_ANALOG);  // the same sensor's 0-2 V output (GPIO 34)
PvSdCard sd;
PvFlashRing flash_ring;           // LittleFS on the internal flash: the ring behind the card
PvDevice *const DEVICES[] = {&rtc, &env, &hub, &panel, &probes, &pyr, &pyr_analog, &sd, &flash_ring};

pvlog_t plog;                     // fail counters, events, time base (pv_log_logic.c)
pvstore_t store;                  // card first, LittleFS ring behind it (pv_store_logic.c)

// Where the program is, written before every call that talks to hardware. The three words
// live in RTC memory, which a watchdog or software reset does not clear (a power cut
// does), so the boot after a watchdog reset can say which call did not come back.
enum Stage : uint32_t { AT_SETUP, AT_IDLE, AT_RTC, AT_PYR20, AT_BME280, AT_PAHUB, AT_INA226,
                        AT_DS18B20, AT_DETECTORS, AT_STORE, AT_RTC_EDGE, AT_PUMP, AT_BATTERY,
                        AT_COUNT };
const char *const STAGE_NAME[AT_COUNT] = {"setup", "between rows", "DS3231", "PYR20", "BME280",
                                          "PaHub", "INA226", "DS18B20", "detectors",
                                          "card / LittleFS", "RTC second edge", "pump", "battery INA226"};
static const uint32_t CRUMB_MAGIC = 0x4E415349;  // "NASI": the words below were written by us
RTC_NOINIT_ATTR uint32_t crumb_magic;
RTC_NOINIT_ATTR uint32_t crumb_stage;
RTC_NOINIT_ATTR uint32_t crumb_ms;
void at(Stage s) {
  crumb_stage = s;
  crumb_ms = millis();
}

gbt_detector_t det;               // NASIM-GBT
thr_detector_t det_thr;           // baseline: temperature-rise threshold
cusum_inc_t det_cusum;            // baseline: CUSUM on the temperature increment
det_gate_t det_gate;              // detector window / good-probe / fail-reset gate (pv_probe_logic.c)

PvIna226 pump_ina("INA226 pump", &hub, PAHUB_CH_PUMP);  // battery V every row (bat_V);
                                  // with ENABLE_PUMP 1 also the pump protection's current
bool pump_ina_single_shot = false;  // the protection put the unit in single-shot mode
PvPump pump(pump_ina);            // serviced only with ENABLE_PUMP 1
bool pump_ran = false;            // the pump was on at some time since the last 10 s row
pump_latch_t pump_latch = {};     // what must stop the pump after a reset, in flash (pv_pump_logic.h)
bool ctrl_mode_saved = true;      // false: the flash still holds another mode
PvFlow flow;                      // read only with HAS_FLOW 1
const char *PUMP_HEADER =
    "date,time,uptime_ms,pump_duty,pump_V,pump_I,pump_P,pump_state,flow_pulses,flow_Lmin";

volatile uint32_t mark_ms = 0;    // last button press (ISR / decoder), 0 = none pending
int mark_code = MARKER_NONE;      // decoded press code (1..4; Part 4)
marker_dec_t marker_dec;          // GPIO27 multi-press / long-press decoder (pv_marker_logic.c)
marker_edges_t marker_edges;      // the presses it has not decoded yet, noted by the interrupt
probe_check_t probe_check;        // 10-min DS18B20 panel probe cross-check (pv_probe_logic.c)
sched_table_t sched;              // /schedule.csv spray blocks (pv_sched_logic.c, ENABLE_BLOCKS 1)
uint32_t last_alarm_unix_s = 0;   // UTC of last detector alarm (status page)
int32_t last_alarm_bits = 0;      // alarm bitmask of last detector alarm
uint32_t wifi_sunset_day = 0;     // UTC day of last Telegram sunset summary
uint32_t wifi_stats_day = 0;      // UTC day of skips/energy daily counters
uint32_t wifi_skips_day = 0;
float wifi_energy_j_day = 0.0f;

// Millisecond UTC for marker rows. The DS3231 counts whole seconds, so the logger notes
// millis() at the moment the RTC second changes: UTC second anchor_s began at anchor_ms.
uint32_t anchor_s = 0;            // 0 = none since boot (RTC missing or not set)
uint32_t anchor_ms = 0;

// ---- PV load mode (LOAD C | LOAD R; decision 2026-11-21) ----------------------------------------
// What the module feeds, typed by hand when the MC4 plug is moved: 'C' = PWM charge controller
// (daily, the ONLY mode since MAIN 2026-11-22), 'R' = fixed ~3 ohm resistor (test mode DROPPED:
// the command is kept so old files stay readable, but R is unused). Kept in NVS (namespace "pvdaq", key
// "load_mode"), so it survives a reboot or a watchdog reset; 'C' when nothing was saved.
Preferences nvs;
bool nvs_ready = false;
char load_mode = 'C';
const char *loadModeText(char m) { return m == 'R' ? "resistor" : "controller"; }

// ---- control mode (CTRL OFF | MANUAL | AUTO; PROPOSAL, pending the supervisor) ------------------
// Kept in NVS (namespace "pvdaq", key "ctrl_mode", one byte). OFF when nothing was saved, and
// when the saved mode is one this build may not run (pv_ctrl_logic.c, ctrl_boot_mode).
int ctrl_mode = CTRL_OFF;
ctrl_t ctrl;                      // arms, randomization, the running event (pv_ctrl_logic.c)
float_guard_t float_guard;        // tank low-level float switch debouncer (pv_float_logic.c)
selftest_t selftest;              // daily 2 s pump self-test (pv_selftest_logic.c)
uint32_t selftest_last_seq = 0;   // tracks pump.readSeq for fresh INA226 samples
struct { bool have_time; uint32_t unix_s; float bat_v; } last_row;  // what its gates need of the last row
bool tankLow() { return HAS_FLOAT && float_guard.tank_low != 0; }

void saveSelfTest() { nvs.putUInt("st_day", selftest.last_day); }  // its fault: savePumpLatch

// Something the pump depends on could not be saved: no start until the flash takes writes again
// (pumpMayStart), then it is saved after all (ctrlLoop).
void pumpNvsFailed() {
  if (ENABLE_PUMP) pump_latch_written(&pump_latch, 0, 0, millis());
}

// The saved part of the controller goes to NVS whenever the logic changed it: at every event
// start (the arm is used up BEFORE the pump runs) and end, and when the arms change.
void saveCtrl() {
  if (!ctrl.dirty || pump_latch.failed) return;
  ctrl.dirty = 0;
  if (nvs.putBytes("ctrl_state", &ctrl.s, sizeof(ctrl.s)) == sizeof(ctrl.s)) return;
  ctrl.dirty = ENABLE_PUMP;
  pumpNvsFailed();
  pvlog_event(&plog, "ctrl_nvs", "controller state NOT saved: a reboot may repeat an arm");
}

// The pump's stops, and whether it runs, go to NVS (key "pump_latch") the moment they change: a
// reset at any time later finds them there. Read back, because a write that says OK is not proof.
bool writePumpLatch(uint32_t record) {
  const bool ok = nvs_ready && nvs.putUInt("pump_latch", record) == sizeof(record) &&
                  nvs.getUInt("pump_latch", 0) == record;
  pump_latch_written(&pump_latch, record, ok ? 1 : 0, millis());
  return ok;
}
uint32_t pumpLatchNow(bool runs) {
  return pump_latch_record(&pump_latch, pump.P.trip_reason,
                           (ctrl.flow_fault ? PUMP_KEEP_NO_FLOW : 0) |
                               (selftest.fault ? PUMP_KEEP_SELFTEST : 0) |
                               (runs ? PUMP_KEEP_RUNNING : 0));
}
// On every pass of the pump. It logs nothing: it also runs while a row is being written
// (pumpLoop reports a failed write).
void savePumpLatch() {
  const uint32_t record = pumpLatchNow(pump.P.d_req > 0.0f || pump.P.d > 0.0f);
  if (pump_latch_due(&pump_latch, record, millis())) writePumpLatch(record);
}
// Before every start of the pump: "running" is in the flash, or the pump does not start.
bool pumpMayStart() { return !pump_latch.failed && writePumpLatch(pumpLatchNow(true)); }

void ctrlDesignEvent(const char *why) {
  char text[120];
  int n = snprintf(text, sizeof(text), "%s: arms", why);
  for (int k = 0; k < ctrl.s.n_arms && n < (int)sizeof(text) - 8; k++)
    n += snprintf(text + n, sizeof(text) - n, " %u", ctrl.s.arm_pct[k]);
  snprintf(text + n, sizeof(text) - n, " %%; seed %lu; block %lu pos %lu; next event %lu",
           (unsigned long)ctrl.s.seed, (unsigned long)ctrl.s.block, (unsigned long)ctrl.s.pos,
           (unsigned long)ctrl.s.next_event_id);
  pvlog_event(&plog, "ctrl_design", text);
}

// ---- helpers ------------------------------------------------------------------------------
void IRAM_ATTR onMarkerEdge() {
  marker_edge(&marker_edges, digitalRead(pins::MARKER_BUTTON) == LOW, millis());
}
void IRAM_ATTR onMarker() {       // ENABLE_MARKER_CODES 0: every press is the same marker
  static uint32_t last = 0;
  uint32_t now = millis();
  if (now - last > 200) mark_ms = now;  // 200 ms debounce
  last = now;
}

// Appends ",value" (or "," if NaN) to the row.
void addField(String &row, double v, int decimals) {
  row += ',';
  if (!isnan(v)) row += String(v, decimals);
}

bool romIsZero(const uint8_t *r) {
  for (int i = 0; i < 8; i++)
    if (r[i]) return false;
  return true;
}

// One code at a time: while it waits for logMarker() the edges after it wait too.
void pollMarker() {
  if (!ENABLE_MARKER_CODES || mark_ms) return;
  noInterrupts();
  onMarkerEdge();                 // an edge the interrupt missed (it is off during a flash write)
  interrupts();
  uint32_t ts = 0;
  const int code = marker_decode(&marker_dec, &marker_edges, millis(), &ts);
  if (code != MARKER_NONE) {
    mark_code = code;
    mark_ms = ts ? ts : 1u;
  }
}

// What must go on while the logger waits for something (a DS18B20 conversion, the RTC edge).
void background() {
  pollMarker();
  if (ENABLE_PUMP) {
    pump.service();
    savePumpLatch();
    pump_ran |= pump.P.d > 0.0f;
    pump_ina_single_shot |= pump.P.d > 0.0f;
  }
}

// Right before and after a card write, which can block for seconds. A trip needs PUMP_I_TRIP_N readings
// in a row (~35 ms each) and one background() takes at most one: while the pump runs, stay for a whole
// reading, and after a bad one until it has tripped or read well again.
void protectPump() {
  const uint32_t t0 = millis();
  uint32_t waited = 0;
  do {
    background();
    waited = millis() - t0;
  } while (ENABLE_PUMP && pump.P.d > 0.0f && waited < (pump.P.over_n || pump.P.fail_n ? 200u : 40u));
}

// bat_V: bus voltage of the pump INA226 (battery + line). While the pump runs the protection
// owns the unit (single-shot readings), so its last reading is used. Otherwise a plain read;
// after a pump run the unit is started again first, because single-shot mode leaves read()
// with old values (pv_ina226.h). NaN = no reading. Bounded: I2C time-outs only.
float batteryVolts() {
  if (!hub.ok()) return NAN;
  if (ENABLE_PUMP && pump.P.d > 0.0f) return pump.busV;
  if (pump_ina_single_shot || !pump_ina.ok()) {
    pump_ina_single_shot = false;
    if (!pump_ina.begin()) return NAN;
  }
  return pump_ina.read() ? pump_ina.busV : NAN;
}
void pumpRow(bool have_time, const DateTime &t, uint32_t uptime_ms);
void ctrlAlarm(const pvlog_row_t &row, float score);
void ctrlScheduled(const pvlog_row_t &row, const sched_entry_t &se);

// ---- the driver table of pv_log_logic.c: each function is one bounded driver call -------------
// Longest time each can take is listed in docs/paper/13-logger-robustness.md, section 2.
PvDevice *deviceOf(int dev) {
  switch (dev) {
    case PV_SENSOR_RTC: return &rtc;
    case PV_SENSOR_ENV: return &env;
    case PV_SENSOR_HUB: return &hub;
    case PV_SENSOR_INA: return &panel;
    case PV_SENSOR_PYR: return &pyr;
    default: return nullptr;
  }
}
uint32_t ioMillis(void *) { return millis(); }
int ioBegin(void *, int dev) {
  static const Stage stage[] = {AT_BME280, AT_RTC, AT_PAHUB, AT_INA226, AT_PYR20};
  if (dev >= PV_SENSOR_ENV && dev <= PV_SENSOR_PYR) at(stage[dev - PV_SENSOR_ENV]);
  PvDevice *d = deviceOf(dev);
  return d && d->begin();
}
const char *ioDetail(void *, int dev) {
  PvDevice *d = deviceOf(dev);
  return d ? d->detail() : "";
}
int ioRtcRead(void *, uint32_t *unix_s, int *time_valid) {
  at(AT_RTC);
  if (!rtc.read()) return 0;
  *unix_s = rtc.time().unixtime();
  *time_valid = rtc.timeValid;
  return 1;
}
int ioPyrRead(void *, float *g) {
  at(AT_PYR20);
  if (!pyr.read()) return 0;
  *g = pyr.irradiance;
  return 1;
}
int ioPyrAnalog(void *, float *mv) {
  pyr_analog.read();  // 64 ADC samples, a few ms; an ADC cannot "fail"
  *mv = (float)pyr_analog.millivolts;
  return 1;
}
int ioEnvRead(void *, float *t_c, float *rh) {
  at(AT_BME280);
  if (!env.read()) return 0;
  *t_c = env.temperatureC;
  *rh = env.humidityPct;
  return 1;
}
int ioHubCheck(void *) {
  at(AT_PAHUB);
  return hub.read();
}
int ioInaRead(void *, float *v, float *i, float *p) {
  at(AT_INA226);
  if (!panel.read()) return 0;
  *v = panel.busV;
  *i = panel.currentA;
  *p = panel.powerW;
  return 1;
}
int ioDsConvert(void *) {
  at(AT_DS18B20);
  if (ENABLE_PUMP && probes.count && probes.startConversion()) {
    // the same conversion, but the pump's protection keeps running while it lasts
    const uint32_t t0 = millis();
    while (millis() - t0 < PvDs18b20::CONVERSION_MS + 10) background();
    return 1;
  }
  return probes.convert();  // blocks until the probes are done, 750 ms at most
}
int ioDsRead(void *, const uint8_t *rom, float *t_c) {
  *t_c = probes.readRom(rom);
  return !isnan(*t_c);
}
int ioDsScan(void *, uint8_t *roms, int max) {
  at(AT_DS18B20);
  probes.begin();  // 1-Wire search of the whole bus
  const int n = min((int)probes.count, max);
  memcpy(roms, probes.rom, 8 * n);
  return n;
}
void ioLog(void *, const char *text) { Serial.printf("# %s\n", text); }
const pvlog_io_t PIO = {nullptr,    ioMillis,   ioBegin,     ioDetail, ioRtcRead,
                        ioPyrRead,  ioPyrAnalog, ioEnvRead,  ioHubCheck, ioInaRead,
                        ioDsConvert, ioDsRead,  ioDsScan,    ioLog};

// ---- the driver table of pv_store_logic.c: the card (never formatted) and the flash ring ------
int sioMount(void *) { return sd.begin(); }  // mounts only; two attempts 100 ms apart
int32_t sioSize(void *, const char *path) { return sd.fileSize(path); }
int sioAppend(void *, const char *path, const char *data, int n) {
  protectPump();
  const int r = sd.appendBytes(path, data, (size_t)n);
  protectPump();
  return r;
}
int sioTail(void *, const char *path, char *buf, int n) { return sd.tail(path, buf, (size_t)n); }
int sioRange(void *, uint32_t *first, uint32_t *last) {
  const int have = flash_ring.range(first, last);  // also mounts it again if need be
  if (flash_ring.formatted) {
    char text[100];
    snprintf(text, sizeof(text), "internal flash formatted: %s", flash_ring.formatted);
    pvlog_event(&plog, "ring_formatted", text);
    flash_ring.formatted = nullptr;
  }
  return have;
}
int32_t sioSegSize(void *, uint32_t seq) { return flash_ring.size(seq); }
int sioSegAppend(void *, uint32_t seq, const char *data, int n) { return flash_ring.append(seq, data, (size_t)n); }
int sioSegRead(void *, uint32_t seq, uint32_t off, char *buf, int n) { return flash_ring.readAt(seq, off, buf, (size_t)n); }
int32_t sioSegLines(void *, uint32_t seq, uint32_t off) {
  feedLoopWDT();  // called once per segment at boot: up to 128 files after a long outage
  return flash_ring.countLines(seq, off);
}
int sioSegRemove(void *, uint32_t seq) { return flash_ring.remove(seq); }
int sioSave(void *, const char *text) { return flash_ring.save(text); }
int sioLoad(void *, char *buf, int n) { return flash_ring.load(buf, (size_t)n); }
const pvstore_io_t SIO = {nullptr,      ioMillis,     sioMount,     sioSize,   sioAppend,
                          sioTail,      sioRange,     sioSegSize,   sioSegAppend, sioSegRead,
                          sioSegLines,  sioSegRemove, sioSave,      sioLoad,   ioLog};

// Column of a ROM: "T1".."T7", or "-" if no table lists it.
void romColumn(const uint8_t *rom, char *out, size_t size) {
  snprintf(out, size, "-");
  for (int k = 0; k < PVLOG_N_T; k++)
    if (memcmp(T_ROM[k], rom, 8) == 0) snprintf(out, size, "T%d", k + 1);
}

// One line for a side file, not a row: true = it is there. If the write fails while the card is there, only this
// file is damaged: the rows must not find the card in error.
bool sideLine(const char *file, const char *line, const char *header) {
  if (!sd.ok()) return false;
  if (sd.appendLine(file, line, header)) return true;
  sd.read();
  return false;
}

// One line of the boot ROM scan: to Serial as a '#' message and to /rom_scan.txt, until the card refuses one:
// a refusal can take seconds, and the first row waits for the whole scan.
bool scan_to_card;
void scanLine(const char *line) {
  feedLoopWDT();
  Serial.printf("# %s\n", line);
  scan_to_card = scan_to_card && sideLine("/rom_scan.txt", line, nullptr);
}

// Every DS18B20 on the bus: index in the bus search, ROM, CRC, clone screening and the CSV
// column its ROM has in T_ROM. A ROM in no table is printed as a row to paste into T_ROM.
void reportRomScan() {
  char line[128], rom[24], when[40];  // when: 19 chars used, sized for the compiler's check
  if (rtc.ok() && rtc.read() && rtc.timeValid) {
    const DateTime t = rtc.time();
    snprintf(when, sizeof(when), "%04u-%02u-%02u %02u:%02u:%02u", t.year(), t.month(), t.day(),
             t.hour(), t.minute(), t.second());
  } else {
    snprintf(when, sizeof(when), "unknown (RTC)");
  }
  scan_to_card = true;
  int filled = 0;
  for (int k = 0; k < PVLOG_N_T; k++) filled += !romIsZero(T_ROM[k]);
  snprintf(line, sizeof(line), "boot ROM scan, UTC %s: %u DS18B20 on the bus, T_ROM has %d of %d rows",
           when, probes.count, filled, PVLOG_N_T);
  scanLine(line);
  for (uint8_t i = 0; i < probes.count; i++) {
    char col[12];
    const uint8_t *r = probes.rom[i];
    romColumn(r, col, sizeof(col));
    PvDs18b20::romText(r, rom);
    snprintf(line, sizeof(line), "%u,%s,%s,%s,%s", i, rom,
             PvDs18b20::romCrcOk(r) ? "crc ok" : "CRC BAD",
             PvDs18b20::looksGenuine(r) ? "genuine pattern" : "clone?", col);
    scanLine(line);
    if (col[0] == '-') {  // not in T_ROM: not logged. Ready to paste:
      snprintf(line, sizeof(line),
               "  NOT in T_ROM -> {0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X}",
               r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]);
      scanLine(line);
    }
  }
  for (int k = 0; k < PVLOG_N_T; k++) {
    if (romIsZero(T_ROM[k])) {
      snprintf(line, sizeof(line), "T%d: no ROM in T_ROM, the column stays empty", k + 1);
    } else if (probes.indexOf(T_ROM[k]) < 0) {
      snprintf(line, sizeof(line), "T%d: its T_ROM address is NOT on the bus", k + 1);
    } else {
      continue;
    }
    scanLine(line);
  }
}

int dayOfYear(const DateTime &t) {
  return (int)((t.unixtime() - DateTime(t.year(), 1, 1).unixtime()) / 86400UL) + 1;
}

void printStatus() {
  Serial.print("# status:");
  for (PvDevice *d : DEVICES) {
    Serial.printf(" %s=%s", d->name(), d->statusText());
    if (d->detail()[0]) Serial.printf(" (%s)", d->detail());
    Serial.print(';');
  }
  Serial.println();
}

// The three detectors always start, skip and reset together.
void resetDetectors() {
  gbt_reset(&det);
  thr_reset(&det_thr);
  cusum_inc_reset(&det_cusum);
}

// ---- one sample ---------------------------------------------------------------------------
// RTC, BME280 and PaHub share the main I2C bus. If all three are silent for several rows
// the bus itself may be stuck: start the I2C driver again. A chip that was cut off in the
// middle of an answer is freed by the driver at the next transfer (ESP-IDF 5.5.4 clocks it
// out; read in its source, not seen on the board). One that holds SDA or SCL for good needs
// its supply switched off (docs/LOGGER_FIELD_AUDIT.md, M4).
void watchI2C(uint32_t sens_fail) {
  static uint8_t dead_rows = 0;
  const uint32_t all = (1u << PV_SENSOR_RTC) | (1u << PV_SENSOR_ENV) | (1u << PV_SENSOR_HUB);
  dead_rows = (sens_fail & all) == all ? dead_rows + 1 : 0;
  if (dead_rows < I2C_RESTART_AFTER) return;
  dead_rows = 0;
  Wire.end();
  Wire.begin(pins::I2C_SDA, pins::I2C_SCL, I2C_CLOCK_HZ);
  Wire.setTimeOut(I2C_TIMEOUT_MS);
  pvlog_event(&plog, "i2c_restart", "RTC; BME280 and PaHub all silent: I2C driver started again");
}

void sample(uint32_t n) {
  // Read order (pv_log_logic.c): the timestamp, then at once the irradiance (the fastest-
  // changing input, one short Modbus exchange), then the slower devices; the DS18B20
  // conversion (750 ms) comes last. A sensor that failed at the last row is started
  // again here, at this row. uptime_ms is taken with the timestamp.
  pvlog_row_t row;
  pvlog_read(&plog, &PIO, &row);
  {
    uint32_t nvs_t = 0;
    if (nvs_ready && pvlog_nvs_take_save(&plog, row.uptime_ms, &nvs_t)) {
      nvs.putUInt("last_utc", nvs_t);
    }
  }
  background();  // service pump safety before battery read
  // Battery voltage from the pump unit (started again here if needed, never while the pump
  // runs: begin() resets the chip, and the protection reads it).
  at(AT_BATTERY);
  row.bat_v = batteryVolts();
  row.t_encl = rtc.ok() ? rtc.temperatureC : NAN;
  // Part 5: 10-min DS18B20 panel probe cross-check (never drops raw data in firmware).
  {
    const uint32_t changed = probe_update(&probe_check, row.uptime_ms / 1000u, row.t);
    row.probe_flag = probe_check.flags;
    if (changed) {
      for (int k = 0; k < PROBE_N_PANEL; k++) {
        char ptext[112];
        if (changed & PROBE_DEV_BIT(k)) {
          const bool set = (probe_check.flags & PROBE_DEV_BIT(k)) != 0u;
          snprintf(ptext, sizeof(ptext), "T%d deviation %s (T=%.2f C; med=%.2f C)", k + 1,
                   set ? "FAULT" : "cleared", (double)row.t[k], (double)probe_check.last_median);
          pvlog_event(&plog, set ? "probe_fault" : "probe_ok", ptext);
        }
        if (changed & PROBE_STUCK_BIT(k)) {
          const bool set = (probe_check.flags & PROBE_STUCK_BIT(k)) != 0u;
          snprintf(ptext, sizeof(ptext), "T%d stuck %s (T=%.4f C; med=%.2f C)", k + 1,
                   set ? "FAULT" : "cleared", (double)row.t[k], (double)probe_check.last_median);
          pvlog_event(&plog, set ? "probe_fault" : "probe_ok", ptext);
        }
      }
    }
  }
  background();
  watchI2C(row.sens_fail);

  const bool have_time = row.have_time;
  const DateTime t(row.unix_s);                     // UTC: every logged timestamp
  const DateTime lt = t + TimeSpan(UTC_OFFSET_S);   // local time: NASIM inputs only
  const double ta = row.ta, g = row.g;
  uint32_t status = row.status;  // the sensor bits; the detector bits are added below

  // Detectors: gated in pv_probe_logic.c (probe_det_gate_step, tested on the PC via ctypes).
  at(AT_DETECTORS);
  double T[5], p = NAN;
  int alarm = 0;
  uint8_t good_mask = 0;
  const int minute = have_time ? lt.hour() * 60 + lt.minute() : -1;
  const int doy = have_time ? dayOfYear(lt) : -1;
  const uint32_t gate = probe_det_gate_step(&det_gate, have_time ? 1 : 0, doy, minute,
                                            row.t, row.probe_flag, ta, g, T, nullptr, &good_mask);
  if (gate & PROBE_GATE_RESET) resetDetectors();
  if (gate & PROBE_GATE_SKIPPED) status |= ST_DET_SKIPPED;
  if (gate & PROBE_GATE_RESET_FAILS) {
    status |= ST_DET_RESET;
    Serial.printf("# detector reset: %u rows in a row without valid inputs\n",
                  (unsigned)DET_RESET_AFTER_FAILS);
  }
  if (gate & PROBE_GATE_RESET_PROBES) {
    status |= ST_DET_RESET;
    Serial.printf("# detector reset: good back-sheet probe set changed (mask 0x%02X)\n",
                  (unsigned)good_mask);
  }
  if (gate & PROBE_GATE_RUN) {
    sample_t s;
    for (int k = 0; k < N_BACK; k++) s.t_back[k] = T[k];
    s.ta = ta;
    s.g = g;
    s.wind = NAN;
    s.doy = doy;
    s.minute = minute + lt.second() / 60.0;
    if (gbt_update(&det, &s)) alarm |= NASIM_ALARM_NASIM;
    if (thr_update(&det_thr, &s)) alarm |= NASIM_ALARM_THRESHOLD;
    if (cusum_inc_update(&det_cusum, &s)) alarm |= NASIM_ALARM_CUSUM;
    p = det.p;  // NAN while the 10-min buffers fill
  }

  // What the sensors did not measure: the detector outputs and the load mode. D and sweep_id
  // keep their defaults (NaN, 0): the logger controls no load.
  row.load_mode = loadModeText(load_mode);
  row.ctrl_mode = ctrl_mode_text(ctrl_mode);
  if (alarm & NASIM_ALARM_NASIM) ctrlAlarm(row, (float)p);  // acts only in CTRL AUTO
  if (ENABLE_BLOCKS && ENABLE_PUMP && ctrl_mode == CTRL_AUTO && row.have_time &&
      !ctrl.active && !selftest.active) {
    sched_entry_t se = {};
    if (sched_due(&sched, row.unix_s, SCHED_GRACE_S, &se)) ctrlScheduled(row, se);
  }
  last_row = {row.have_time != 0, row.unix_s, row.bat_v};  // for selftestStart()
  row.event_id = ctrl.active ? ctrl.ev.id : 0;  // the trigger row already carries its event
  row.arm = ctrl.active ? ctrl.ev.arm : -1;
  row.p = p;
  row.alarm = alarm;
  if (alarm && row.have_time) {
    last_alarm_unix_s = row.unix_s;
    last_alarm_bits = alarm;
  }
  if (HAS_WIFI) {
    if (row.have_time && (row.unix_s / 86400u) != wifi_stats_day) {
      wifi_stats_day = row.unix_s / 86400u;
      wifi_skips_day = 0;
      wifi_energy_j_day = 0.0f;
    }
    wifi_status_t wst = {};
    wst.t_mod_c = rowPanelMeanT(row);
    wst.irradiance_wm2 = row.g;
    wst.bat_v = row.bat_v;
    wst.last_alarm_unix_s = last_alarm_unix_s;
    wst.last_alarm_bits = last_alarm_bits;
    wst.tank_low = HAS_FLOAT ? (float_guard.tank_low ? 1 : 0) : -1;
    wst.ctrl_mode = ctrl_mode;
    const bool same_day = !row.have_time || (row.unix_s / 86400u) == ctrl.s.day;
    wst.events_day = same_day ? ctrl.s.events_day : 0u;
    wst.spray_s_day = same_day ? (ctrl.s.spray_ms_day / 1000u) : 0u;
    wst.litres_day = ctrl_litres_day(&ctrl, row.unix_s, row.have_time);
    wst.probe_flag = row.probe_flag;
    wst.uptime_s = row.uptime_ms / 1000u;
    pvWifiSetStatus(wst, ENABLE_PUMP && pump.P.d > 0.0f ? 1 : 0);
    if (wifi_sunset_due(&wifi_sunset_day, row.have_time, row.unix_s, WIFI_SUNSET_UTC_MIN)) {
      char dstr[16], smsg[TG_MSG_MAX];
      snprintf(dstr, sizeof(dstr), "%04u-%02u-%02u", t.year(), t.month(), t.day());
      if (tg_fmt_summary(dstr, wst.events_day, wst.spray_s_day, wst.litres_day,
                         wifi_energy_j_day, wifi_skips_day, float_guard.tank_low, HAS_FLOAT,
                         smsg, sizeof(smsg)) > 0) {
        pvWifiEnqueueTelegram(smsg);
      }
    }
  }
#if HAS_ANEMOMETER
#error "HAS_ANEMOMETER 1: no anemometer driver exists yet (pv_log_logic.c writes wind = NaN)"
#endif

  if (n && n % HEALTH_EVERY == 0) {  // once an hour: memory, so a slow loss shows in the log
    char text[112];
    flash_ring.read();
    snprintf(text, sizeof(text), "heap free %u B; lowest %u B; loop stack never used %u B; "
             "LittleFS %u of %u B used", (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getMinFreeHeap(),
             (unsigned)uxTaskGetStackHighWaterMark(NULL), (unsigned)flash_ring.usedBytes,
             (unsigned)flash_ring.totalBytes);
    pvlog_event(&plog, "health", text);
  }

  // The row and this row's events go to the card, or wait in the LittleFS ring
  // (pvlog_commit, pv_log_logic.c). A row without RTC time goes to the file of the last
  // row that had one, or to /nodate.csv if there was none since boot.
  static int last_where = PVSTORE_SD;
  char line[PVLOG_LINE_MAX];
  row.status = status;
  at(AT_STORE);
  const int where = pvlog_commit(&plog, &store, &SIO, &row, line, sizeof(line));
  Serial.println(line);
  if (where != last_where || n == 0) printStatus();  // the card went, or came back
  last_where = where;
  if (ENABLE_PUMP || HAS_FLOW) {
    at(AT_PUMP);
    pumpRow(have_time, t, row.uptime_ms);
  }
  at(AT_IDLE);
}

// Polls the RTC until its second changes and records that edge (blocks up to ~1.1 s).
// The edge is found to within one RTC read over I2C, a few ms [EST: check on the bench].
// Repeated every RESYNC_EVERY samples so the ESP32 crystal drift between edges stays small. If the
// clock does not answer or gives an unbelievable read, the older good edge stays.
void syncRtcEdge() {
  at(AT_RTC_EDGE);
  const uint32_t days = (millis() - anchor_ms) / 86400000u;
  if (anchor_s) {  // the old edge goes along with millis(): a difference is only good for 24.8 days
    anchor_s += days * 86400u;
    anchor_ms += days * 86400000u;
  }
  if (!plog.base_valid || !rtc.ok() || !rtc.read() || !rtc.timeValid) return;
  const uint32_t s0 = rtc.time().unixtime();
  const uint32_t start = millis();
  if (!pvlog_edge_ok(&plog, s0, s0 + 1u, start + 1000u)) return;
  while (millis() - start < 1100) {
    background();  // the hold loop and the pump protection go on meanwhile
    if (!rtc.read() || !rtc.timeValid) return;
    const uint32_t s = rtc.time().unixtime();
    if (s != s0) {
      const uint32_t edge_ms = millis();
      if (!pvlog_edge_ok(&plog, s0, s, edge_ms)) return;
      // Confirm the new second persists on a second read (rejects a single +1 s glitch).
      if (!rtc.read() || !rtc.timeValid || rtc.time().unixtime() != s) return;
      anchor_ms = edge_ms;
      anchor_s = s;
      return;
    }
  }
}

// UTC of a millis() value, from the last RTC second edge. False if there is none.
// unix_s: whole UTC seconds (Unix time); milli: the milliseconds within that second.
bool utcOf(uint32_t ms, uint32_t &unix_s, unsigned &milli) {
  if (!anchor_s) return false;
  const int64_t utc_ms = (int64_t)anchor_s * 1000 + (int32_t)(ms - anchor_ms);
  unix_s = (uint32_t)(utc_ms / 1000);
  milli = (unsigned)(utc_ms % 1000);
  return true;
}

// One row in /markers.csv: UTC date, UTC time with milliseconds, millis, code, meaning.
void writeMarker(uint32_t ms, int code, const char *what) {
  char line[96];
  uint32_t unix_s;
  unsigned milli;
  const char *meaning = marker_code_text(code);
  if (utcOf(ms, unix_s, milli)) {
    const DateTime t(unix_s);
    snprintf(line, sizeof(line), "%04u-%02u-%02u,%02u:%02u:%02u.%03u,%lu,%d,%s", t.year(), t.month(),
             t.day(), t.hour(), t.minute(), t.second(), milli, (unsigned long)ms, code, meaning);
  } else {
    snprintf(line, sizeof(line), ",,%lu,%d,%s", (unsigned long)ms, code, meaning);
  }
  if (what) Serial.printf("# marker (%s): %s\n", what, line);
  else Serial.printf("# marker: %s\n", line);
  // through the store, like a row: a press while the card is away waits in the ring
  at(AT_STORE);
  pvstore_put(&store, &SIO, PVK_MARKER, MARKERS_PATH, line, 0);
  at(AT_IDLE);
}

void logMarker() {
  uint32_t ms = mark_ms;
  int code = ENABLE_MARKER_CODES ? mark_code : MARKER_SHADE_ON;
  mark_ms = 0;
  mark_code = MARKER_NONE;
  writeMarker(ms, code, marker_code_text(code));
  if (code == MARKER_TANK_REFILLED) {
    ctrl_reset_litres_day(&ctrl);
    saveCtrl();
    pvlog_event(&plog, "tank_refilled", "marker 2-short: daily litre counter reset to 0.000 L");
  } else if (code == MARKER_SHADE_ON) {
    if (ctrl_mode == CTRL_AUTO) {  // in AUTO shade_cloth_on tags the next alarm as controlled
      ctrl_mark(&ctrl, ms);
      pvlog_event(&plog, "ctrl_mark", "marker shade_cloth_on in AUTO: the next alarm is a controlled spike");
    }
  } else if (code == MARKER_PANEL_CLEANED || code == MARKER_SHADE_OFF) {
    pvlog_event(&plog, "marker_code", marker_code_text(code));
  }
}

// One event line (mode change, trip, command) to Serial and to an event file on the card.
void eventLog(const char *file, const char *tag, const char *text) {
  char line[176];
  uint32_t unix_s;
  unsigned milli;
  const uint32_t ms = millis();
  if (utcOf(ms, unix_s, milli)) {
    const DateTime t(unix_s);
    snprintf(line, sizeof(line), "%04u-%02u-%02u,%02u:%02u:%02u,%lu,%s", t.year(), t.month(),
             t.day(), t.hour(), t.minute(), t.second(), (unsigned long)ms, text);
  } else {
    snprintf(line, sizeof(line), ",,%lu,%s", (unsigned long)ms, text);
  }
  Serial.printf("# %s: %s\n", tag, line);
  protectPump();
  sideLine(file, line, "date,time,uptime_ms,event");
  protectPump();
}

void pumpLog(const char *text) { eventLog("/pump_log.csv", "pump", text); }

// ---- control loop (CTRL AUTO) ---------------------------------------------------------------------
// One line of /ctrl_events.csv, through the store like a row: it waits in the LittleFS ring
// while the card is away.
void ctrlEventsLine(const ctrl_event_t &e) {
  char utc[24] = "", line[PVSTORE_LINE_MAX];
  if (e.unix_s) pvlog_utc_text(e.unix_s, utc, sizeof(utc));
  if (!ctrl_event_line(&e, utc, loadModeText(load_mode), FLOW_PULSES_PER_L, line, sizeof(line)))
    return;
  at(AT_STORE);
  pvstore_put(&store, &SIO, PVK_CTRL, CTRL_EVENTS_PATH, line, 0);
  at(AT_IDLE);
}

void ctrlEndEvent(const ctrl_event_t &e) {
  ctrlEventsLine(e);
  char text[120];
  snprintf(text, sizeof(text), "id %lu end: %s; arm %u %%; sprayed %.1f s", (unsigned long)e.id,
           ctrl_end_text(e.end), (unsigned)e.pct, e.sprayed_ms / 1000.0);
  pvlog_event(&plog, "ctrl_event", text);
  pumpLog(text);
  if (HAS_WIFI) {
    if (!isnan(e.pump_j) && e.pump_j > 0.0f) wifi_energy_j_day += e.pump_j;
    char utc[24] = "", msg[TG_MSG_MAX];
    if (e.unix_s) pvlog_utc_text(e.unix_s, utc, sizeof(utc));
    if (tg_fmt_event(&e, utc, FLOW_PULSES_PER_L, msg, sizeof(msg)) > 0)
      pvWifiEnqueueTelegram(msg);
  }
}

void wifiFaultAlert(const char *kind, const char *detail) {
  if (!HAS_WIFI) return;
  char utc[24] = "", msg[TG_MSG_MAX];
  uint32_t unix_s = 0;
  if (pvlog_time_at(&plog, millis(), &unix_s)) pvlog_utc_text(unix_s, utc, sizeof(utc));
  if (tg_fmt_fault(kind, detail, utc, msg, sizeof(msg)) > 0)
    pvWifiEnqueueTelegram(msg);
}

// AUTO and the self-test do not pump while this is true.
bool pumpFault() { return pump.P.state == PUMP_TRIP || !pump.ok() || !pump_ina.ok() || selftest.fault || pump_latch.failed; }
// Never goes back: a sensor that stops answering during a spray looks like no new pulse.
uint32_t flowCount() {
  static uint32_t last = 0;
  const uint32_t n = HAS_FLOW && flow.ok() ? flow.runningCount() : last;
  if ((int32_t)(n - last) > 0) last = n;
  return last;
}

// Module temperature for the controller gates and the status page: the mean of the good
// back-sheet probes, the detectors' rule (probe_detector_inputs); NAN with fewer than
// MIN_GOOD_PROBES good ones. (Until 2026-12-21: NAN if any probe was empty, 85 / -127 counted.)
float rowPanelMeanT(const pvlog_row_t &row) {
  double good[5];
  const int n = probe_detector_inputs(row.t, row.probe_flag, good);
  if (n < MIN_GOOD_PROBES) return NAN;
  double sum = 0.0;
  for (int k = 0; k < 5; k++) {
    if (!isnan(good[k])) sum += good[k];
  }
  return (float)(sum / n);
}

// A NASIM alarm at a row: in AUTO the next arm starts, or the alarm is logged as skipped with
// the first gate that failed (pv_ctrl_logic.c). The gates use this row's readings.
void ctrlAlarm(const pvlog_row_t &row, float score) {
  ctrl_in_t in = {};
  in.now_ms = millis();
  in.have_time = row.have_time;
  in.unix_s = row.unix_s;
  in.score = score;
  in.g = row.g;
  in.bat_v = row.bat_v;
  in.t_mod = rowPanelMeanT(row);
  in.ta = row.ta;
  in.pump_fault = ENABLE_PUMP ? pumpFault() : 1;
  in.flow_ok = HAS_FLOW && flow.ok();
  in.flow_pulses = flowCount();
  in.tank_low = tankLow();
  ctrl_event_t e;
  const int r = ctrl_alarm(&ctrl, ctrl_mode, &in, &e);
  saveCtrl();  // the arm is used up in NVS before the pump is asked to run
  char text[128];
  if (r == CTRL_STARTED) {
    snprintf(text, sizeof(text), "id %lu start (%s): arm %ld = %u %%; block %lu pos %lu; "
             "seed %lu; score %.3f", (unsigned long)e.id, e.controlled ? "controlled" : "natural",
             (long)e.arm, (unsigned)e.pct, (unsigned long)e.block, (unsigned long)e.pos,
             (unsigned long)e.seed, (double)score);
    pvlog_event(&plog, "ctrl_event", text);
    pumpLog(text);
    if (ENABLE_PUMP && ctrl.duty > 0.0f && pumpMayStart()) pump.request(ctrl.duty);  // soft start
  } else if (r == CTRL_SKIPPED) {
    snprintf(text, sizeof(text), "alarm skipped (%s): %s; score %.3f; G %.0f; bat_V %.2f",
             e.controlled ? "controlled" : "natural", ctrl_skip_text(e.skip), (double)score,
             (double)e.g, (double)e.bat_v);
    pvlog_event(&plog, "ctrl_skip", text);
    if (e.skip == CTRL_SKIP_TANK_LOW)
      pvlog_event(&plog, "TANK_LOW", "alarm skipped: tank low (GPIO39)");
    ctrlEventsLine(e);
    if (HAS_WIFI) {
      wifi_skips_day++;
      char utc[24] = "", msg[TG_MSG_MAX];
      if (e.unix_s) pvlog_utc_text(e.unix_s, utc, sizeof(utc));
      if (tg_fmt_skip(&e, utc, msg, sizeof(msg)) > 0) pvWifiEnqueueTelegram(msg);
    }
  }
}

// A scheduled spray block (/schedule.csv, ENABLE_BLOCKS 1): passes the exact same gates and
// protections as a natural spike event, logged with origin = "scheduled".
void ctrlScheduled(const pvlog_row_t &row, const sched_entry_t &se) {
  ctrl_in_t in = {};
  in.now_ms = millis();
  in.have_time = row.have_time;
  in.unix_s = row.unix_s;
  in.score = NAN;
  in.g = row.g;
  in.bat_v = row.bat_v;
  in.t_mod = rowPanelMeanT(row);
  in.ta = row.ta;
  in.pump_fault = ENABLE_PUMP ? pumpFault() : 1;
  in.flow_ok = HAS_FLOW && flow.ok();
  in.flow_pulses = flowCount();
  in.tank_low = tankLow();
  ctrl_event_t e;
  const int r = ctrl_scheduled(&ctrl, ctrl_mode, &in, se.duty_pct, se.duration_s * 1000u, &e);
  saveCtrl();
  char text[128];
  if (r == CTRL_STARTED) {
    snprintf(text, sizeof(text), "id %lu start (scheduled): duty %u %% for %lu s",
             (unsigned long)e.id, (unsigned)e.pct, (unsigned long)se.duration_s);
    pvlog_event(&plog, "ctrl_event", text);
    pumpLog(text);
    if (ENABLE_BLOCKS && ENABLE_PUMP && ctrl.duty > 0.0f && pumpMayStart()) pump.request(ctrl.duty);
  } else if (r == CTRL_SKIPPED) {
    snprintf(text, sizeof(text), "scheduled block skipped: %s; duty %u %%",
             ctrl_skip_text(e.skip), (unsigned)se.duty_pct);
    pvlog_event(&plog, "ctrl_skip", text);
    if (e.skip == CTRL_SKIP_TANK_LOW)
      pvlog_event(&plog, "TANK_LOW", "scheduled block skipped: tank low (GPIO39)");
    ctrlEventsLine(e);
    if (HAS_WIFI) {
      wifi_skips_day++;
      char utc[24] = "", msg[TG_MSG_MAX];
      if (e.unix_s) pvlog_utc_text(e.unix_s, utc, sizeof(utc));
      if (tg_fmt_skip(&e, utc, msg, sizeof(msg)) > 0) pvWifiEnqueueTelegram(msg);
    }
  }
}

// Read /schedule.csv from SD into `sched` (used only with ENABLE_BLOCKS 1).
void loadSchedule() {
  sched_init(&sched);
  if (!ENABLE_BLOCKS) return;
  if (!sd.ok()) {
    Serial.println("# schedule: SD not mounted, 0 blocks loaded");
    return;
  }
  File f = SD.open(SCHED_PATH, FILE_READ);
  if (!f) {
    Serial.println("# schedule: /schedule.csv not found, 0 blocks loaded");
    return;
  }
  static char buf[2048];
  const size_t n = f.readBytes(buf, sizeof(buf) - 1);
  buf[n] = '\0';
  f.close();
  sched_parse_text(&sched, buf, SCHED_MAX_BLOCK_MIN);
  char text[96];
  snprintf(text, sizeof(text), "loaded %lu blocks from %s (%lu bad lines)",
           (unsigned long)sched.count, SCHED_PATH, (unsigned long)sched.bad_lines);
  pvlog_event(&plog, "schedule", text);
  Serial.printf("# schedule: %s\n", text);
}

// Every loop pass (ENABLE_PUMP 1): the running event's clock, the pump-fault and no-flow
// stops; at its end the pump stops. The pump protection itself runs in pumpLoop() first.
void ctrlLoop() {
  ctrl_tick_t t = {};
  t.now_ms = millis();
  t.pump_on = pump.P.d > 0.0f;
  t.pump_fault = pump.P.state == PUMP_TRIP;
  if (pump_latch.failed) t.pump_fault = 1;  // the flash takes no writes: a stop would be lost
  t.flow_pulses = flowCount();
  t.pump_w = pump.powerW;  // fallback W if V/I not yet read
  t.pump_v = pump.busV;    // INA226 bus voltage for V*I J integration
  t.pump_i = pump.currentA; // INA226 current for V*I J and mean_pump_I
  t.tank_low = tankLow();
  ctrl_event_t e;
  if (ctrl_service(&ctrl, &t, &e)) {
    pump.off();
    savePumpLatch();  // a no-flow stop: in NVS before the event's lines go to the card
    ctrlEndEvent(e);
  }
  saveCtrl();
  if (!ctrl_mode_saved && !pump_latch.failed) {
    ctrl_mode_saved = nvs.putUChar("ctrl_mode", (uint8_t)ctrl_mode) == 1;
    if (!ctrl_mode_saved) pumpNvsFailed();
  }
}

// After every row (ENABLE_PUMP && ENABLE_PUMP_SELFTEST), as the last thing of it. While the test runs nothing
// else may take long, or its 2 s and its readings are gone: no row, no marker line and no line about the pump's
// state until selftestLoop() has ended it. Commands, the tank switch and the pump's protection go on.
void selftestStart() {
  if (!selftest_maybe_start(&selftest, ctrl_mode, ctrl.active ? 1 : 0, last_row.have_time, last_row.unix_s,
                            tankLow() ? 1 : 0, last_row.bat_v, (pumpFault() || ctrl.flow_fault) ? 1 : 0,
                            (HAS_FLOW && flow.ok()) ? 1 : 0, flowCount(), millis())) return;
  saveSelfTest();
  pvlog_event(&plog, "pump_selftest", "daily 2 s self-test started at 100 % duty");
  pumpLog("daily self-test started (2 s at 100 %)");
  selftest_last_seq = pump.readSeq;
  selftest_begin_run(&selftest, flowCount(), millis());
  if (pumpMayStart()) pump.request(1.0f);  // through normal pump driver: soft start + trips active
  else selftest_abort(&selftest);          // pumpLoop() says why
}

// Every loop pass (ENABLE_PUMP && ENABLE_PUMP_SELFTEST): sample fresh INA226 current readings
// and classify once the 2 s run finishes (or trips). Fail latches PUMP_FAULT until PUMP RESET.
void selftestLoop() {
  if (!selftest.active) return;
  const uint32_t now = millis();
  if (pump.readSeq != selftest_last_seq) {
    selftest_last_seq = pump.readSeq;
    selftest_sample(&selftest, now, pump.currentA, !isnan(pump.currentA) ? 1 : 0);
  }
  selftest_out_t out = {};
  const int r = selftest_service(&selftest, now, flowCount(), pump.P.state == PUMP_TRIP ? 1 : 0,
                                 pump.P.trip_reason, tankLow() ? 1 : 0, &out);
  if (r == 0) return;
  pump.off();
  if (r < 0) {
    pvlog_event(&plog, "pump_selftest", "aborted: TANK_LOW");
    pumpLog("selftest aborted: TANK_LOW");
    return;
  }
  saveSelfTest();
  char text[128];
  snprintf(text, sizeof(text), "%s; med_I=%.3f A; flow=%.2f L/min; pulses=%lu; run=%lu ms",
           selftest_result_text(out.result), (double)out.median_i_a, (double)out.flow_lmin,
           (unsigned long)out.pulses, (unsigned long)out.run_ms);
  pvlog_event(&plog, "pump_selftest", text);
  pumpLog(text);
  if (out.result != SELFTEST_PASS) {
    char ftext[128];
    snprintf(ftext, sizeof(ftext),
             "selftest %s (med_I=%.3f A; flow=%.2f L/min; pulses=%lu): AUTO blocked until PUMP RESET",
             selftest_result_text(out.result), (double)out.median_i_a, (double)out.flow_lmin,
             (unsigned long)out.pulses);
    pvlog_event(&plog, "PUMP_FAULT", ftext);
    pumpLog(ftext);
    wifiFaultAlert("PUMP_FAULT", ftext);
  }
}

// Ends a running event early (mode change, operator) and stops the pump.
void ctrlAbort(uint32_t why) {
  ctrl_event_t e;
  if (ctrl_abort(&ctrl, millis(), why, &e)) {
    pump.off();
    ctrlEndEvent(e);
  }
  saveCtrl();
}

// ARMS                 print the design: arms, seed, block, position, next event
// ARMS <p1> <p2> ...   a new design (2..8 duties in percent, 0 = no spray): a new seed, block
//                      0. Refused in CTRL AUTO: stop the experiment first (CTRL OFF).
void armsCommand(const char *c) {
  while (*c == ' ') c++;
  if (!*c) {
    Serial.printf("# arms:");
    for (int k = 0; k < ctrl.s.n_arms; k++) Serial.printf(" %u", ctrl.s.arm_pct[k]);
    const char *why = ctrl_auto_refusal(&ctrl);
    Serial.printf(" %%; seed %lu; block %lu, position %lu (next arm %d %%); next event %lu; AUTO %s%s\n",
                  (unsigned long)ctrl.s.seed, (unsigned long)ctrl.s.block, (unsigned long)ctrl.s.pos,
                  ctrl.s.arm_pct[ctrl_next_arm(&ctrl)], (unsigned long)ctrl.s.next_event_id,
                  why ? "refused: " : "possible", why ? why : "");
    return;
  }
  if (ctrl_mode == CTRL_AUTO) {
    Serial.println("# arms: refused in CTRL AUTO; CTRL OFF first");
    return;
  }
  uint8_t pct[CTRL_MAX_ARMS + 1];
  int n = 0;
  while (*c && n <= CTRL_MAX_ARMS) {
    if (!isdigit((unsigned char)*c)) {
      Serial.println("# arms: ARMS <percent> <percent> ... (2 to 8 numbers, 0..100)");
      return;
    }
    const long v = strtol(c, (char **)&c, 10);
    pct[n++] = (uint8_t)(v > 255 ? 255 : v);
    while (*c == ' ') c++;
  }
  const int err = *c ? CTRL_ARMS_COUNT : ctrl_set_arms(&ctrl, pct, n, esp_random());
  if (err) {
    Serial.printf("# arms: refused: %s\n", ctrl_arms_error_text(err));
    return;
  }
  saveCtrl();
  ctrlDesignEvent("new design (command)");
  armsCommand("");
}

// ---- pump (called only with ENABLE_PUMP 1) -------------------------------------------------------
// PUMP <percent>   run at this PWM duty (soft start); below PUMP_D_MIN is refused
// PUMP OFF         stop now
// PUMP RESET       clear a trip, after the cause was looked at
// PUMP             print the state
void pumpCommand(const char *c) {
  while (*c == ' ') c++;
  char text[96];
  if (!*c) {
    Serial.printf("# pump: %s, duty %.0f %%, %.2f V, %.3f A, trip: %s; selftest: %s; INA226 %s\n",
                  pump_state_text(pump.P.state), 100.0 * pump.P.d, pump.busV, pump.currentA,
                  pump_trip_text(pump.P.trip_reason),
                  selftest.fault ? "FAULT (PUMP RESET)" :
                  selftest.last_result ? selftest_result_text(selftest.last_result) : "none",
                  pump_ina.statusText());
    if (*pump_latch_text(pumpLatchNow(false), text, sizeof(text)))
      Serial.printf("# pump: stopped until PUMP RESET: %s\n", text);
  } else if (!strcmp(c, "OFF")) {
    ctrlAbort(CTRL_END_OPERATOR);  // an AUTO event ends here too (nothing if none runs)
    selftest_abort(&selftest);
    pump.off();
    pumpLog("command PUMP OFF");
  } else if (!strcmp(c, "RESET")) {
    pump.clear();
    ctrl_clear_fault(&ctrl);  // the controller's no-flow latch too
    selftest_clear_fault(&selftest);
    savePumpLatch();
    pumpLog("command PUMP RESET");
  } else if (isdigit((unsigned char)*c)) {
    const float d = constrain(atol(c), 0L, 100L) / 100.0f;
    if (d > 0.0f && !ctrl_manual_pump_allowed(ctrl_mode)) {
      Serial.printf("# pump: refused in CTRL %s; typed PUMP commands run only in CTRL MANUAL\n",
                    ctrl_mode_text(ctrl_mode));
    } else if (d > 0.0f && *pump_latch_text(pumpLatchNow(false), text, sizeof(text))) {
      Serial.printf("# pump: refused, stopped: %s. Find the cause, then PUMP RESET\n", text);
    } else if (d > 0.0f && tankLow()) {
      Serial.println("# pump: refused, tank low (TANK_LOW)");
    } else if (d > 0.0f && d < PUMP_D_MIN) {
      Serial.printf("# pump: refused, below the lowest running duty (%.0f %%)\n", 100.0 * PUMP_D_MIN);
    } else if (d > 0.0f && !pumpMayStart()) {
      Serial.println("# pump: refused, the flash (NVS) takes no writes: a stop would be lost at a reset");
    } else {
      pump.request(d);
      snprintf(text, sizeof(text), "command PUMP %.0f %%", 100.0 * d);
      pumpLog(text);
    }
  } else {
    Serial.println("# commands: PUMP <percent> | PUMP OFF | PUMP RESET | PUMP");
  }
}

// One pass of the pump: the protection logic, and a log line when its state changed.
void pumpLoop() {
  static uint32_t state = pump.P.state;  // after a boot with a kept trip: setup() logged it
  static uint32_t not_saved = 0;
  background();
  if (pump_latch.failed != not_saved) {
    not_saved = pump_latch.failed;
    if (not_saved)
      pvlog_event(&plog, "pump_latch", "NVS takes no writes: the pump stays off until it does (tried every 10 s)");
  }
  const pump_t &P = pump.P;
  const uint32_t now = P.state;  // a trip during the card write below is the next pass's news
  if (now == state || (selftest.active && now != PUMP_TRIP)) return;
  char text[144];
  if (now == PUMP_TRIP) {
    snprintf(text, sizeof(text), "TRIP: %s (last I %.3f A). Pump off until PUMP RESET%s",
             pump_trip_text(P.trip_reason), P.i_last,
             P.i_last < -P.cfg.i_dry_a ? "; minus: the two current wires of the pump's sensor are swapped" : "");
    pumpLog(text);
    wifiFaultAlert("PUMP_FAULT", text);
  } else if (now != PUMP_RUN || state != PUMP_RAMP) {  // ramp -> run is not worth a line
    snprintf(text, sizeof(text), "%s -> %s (request %.0f %%)", pump_state_text(state),
             pump_state_text(now), 100.0 * P.d_req);
    pumpLog(text);
  }
  state = now;
}

// One line in /PPYYYYMMDD.csv for a 10 s row in which the pump ran or water flowed: the duty
// at the row, the last current reading of the protection (mean supply current, 16
// averages), and the flow pulses counted since the row before. Raw values; pump fields are
// empty with ENABLE_PUMP 0, flow fields with HAS_FLOW 0, flow_Lmin while FLOW_PULSES_PER_L is 0.
void pumpRow(bool have_time, const DateTime &t, uint32_t uptime_ms) {
  const bool have_flow = HAS_FLOW && (flow.ok() || flow.begin()) && flow.read();
  if (!pump_ran && !(have_flow && flow.pulses)) return;
  pump_ran = pump.P.d > 0.0f;
  char pp_file[40] = "/PPnodate.csv";  // sized for the widest values the compiler can see
  String row;
  row.reserve(96);
  if (have_time) {
    char dt[40];
    snprintf(pp_file, sizeof(pp_file), "/PP%04u%02u%02u.csv", t.year(), t.month(), t.day());
    snprintf(dt, sizeof(dt), "%04u-%02u-%02u,%02u:%02u:%02u", t.year(), t.month(), t.day(),
             t.hour(), t.minute(), t.second());
    row += dt;
  } else {
    row += ',';
  }
  row += ',';
  row += uptime_ms;
  addField(row, ENABLE_PUMP ? pump.P.d : NAN, 4);
  addField(row, pump.busV, 4);
  addField(row, pump.currentA, 4);
  addField(row, pump.powerW, 4);
  row += ',';
  if (ENABLE_PUMP) row += pump_state_text(pump.P.state);
  row += ',';
  if (have_flow) row += flow.pulses;
  addField(row, have_flow ? flow.litresPerMin : NAN, 3);
  Serial.printf("# pump row: %s\n", row.c_str());
  protectPump();
  sideLine(pp_file, row.c_str(), PUMP_HEADER);
  protectPump();
}


// ---- ROMS: the T_ROM block to paste (follow-up 2026-11-21) ------------------------------------
// Type ROMS in the serial monitor: a fresh bus scan, one conversion, then the whole T_ROM
// statement printed ready to paste over the one above (pvlog_trom_block, pv_log_logic.c,
// tested on the PC). Rows already filled keep their place; new ROMs fill the empty rows in
// bus order, marked "position NOT checked". Each row shows its probe's temperature: warm
// one probe in the hand and type ROMS again to see which row it is. Takes about 1.5 s
// (scan + 750 ms conversion), between two rows. Bench use, before logging.
void emitLine(void *, const char *line) { Serial.println(line); }

void romsCommand() {
  if (ENABLE_PUMP && (pump.P.d > 0.0f || pump.P.d_req > 0.0f)) {
    Serial.println("# roms: refused while pump is running (PUMP OFF first)");
    return;
  }
  at(AT_DS18B20);
  probes.begin();  // 1-Wire search of the whole bus
  probes.convert();
  float temp[PvDs18b20::MAX_SENSORS];
  for (uint8_t i = 0; i < probes.count; i++) temp[i] = probes.readRom(probes.rom[i]);
  char when[24] = "", *w = nullptr;
  uint32_t unix_s;
  if (pvlog_time_at(&plog, millis(), &unix_s)) {
    pvlog_utc_text(unix_s, when, sizeof(when));
    w = when;
  }
  pvlog_trom_block(&plog.cfg, probes.rom, temp, probes.count, w, emitLine, nullptr);
  at(AT_IDLE);
}

// LOAD C | LOAD R: say where the module's MC4 plug now is; LOAD alone prints the mode.
void loadCommand(const char *c) {
  while (*c == ' ') c++;
  if (!*c) {
    Serial.printf("# load mode: %s (LOAD C = controller, the daily mode; LOAD R = resistor, unused)\n",
                  loadModeText(load_mode));
    return;
  }
  const char want = (!strcmp(c, "C")) ? 'C' : (!strcmp(c, "R")) ? 'R' : 0;
  if (!want) {
    Serial.println("# load: LOAD C (charge controller) | LOAD R (fixed resistor, unused) | LOAD");
    return;
  }
  char text[96];
  const bool saved = nvs.putChar("load_mode", want) == 1;
  snprintf(text, sizeof(text), "%s -> %s (command)%s", loadModeText(load_mode), loadModeText(want),
           saved ? "" : "; NOT saved in NVS: back to the saved mode after a reboot");
  load_mode = want;
  pvlog_event(&plog, "load_mode", text);
  Serial.printf("# load mode: %s\n", text);
}

// CTRL OFF | CTRL MANUAL | CTRL AUTO; CTRL alone prints the mode. A change stops the pump
// first (the new mode starts from a pump at rest), is saved in NVS and logged as an event.
void ctrlCommand(const char *c) {
  while (*c == ' ') c++;
  if (!*c) {
    Serial.printf("# ctrl mode: %s (CTRL OFF | CTRL MANUAL | CTRL AUTO)\n", ctrl_mode_text(ctrl_mode));
    return;
  }
  const int want = ctrl_mode_parse(c);
  if (want < 0) {
    Serial.println("# ctrl: CTRL OFF | CTRL MANUAL | CTRL AUTO | CTRL");
    return;
  }
  const char *why = ctrl_mode_refusal(want, ENABLE_PUMP, BUCKET_TEST);
  if (!why && want == CTRL_AUTO) why = ctrl_auto_refusal(&ctrl);
  if (why) {
    Serial.printf("# ctrl: %s refused: %s\n", ctrl_mode_text(want), why);
    return;
  }
  if (ENABLE_PUMP && want != ctrl_mode) {
    ctrlAbort(CTRL_END_MODE);
    selftest_abort(&selftest);
    pump.off();
    pumpLog("pump stopped: ctrl mode change");
  }
  char text[112];
  const bool saved = nvs.putUChar("ctrl_mode", (uint8_t)want) == 1;
  snprintf(text, sizeof(text), "%s -> %s (command)%s", ctrl_mode_text(ctrl_mode),
           ctrl_mode_text(want), saved ? "" : "; NOT saved in NVS: back to the saved mode after a reboot, so cut the pump supply");
  ctrl_mode = want;
  ctrl_mode_saved = saved || !ENABLE_PUMP;
  if (!saved) pumpNvsFailed();
  pvWifiSetCtrlMode(ctrl_mode, ENABLE_PUMP && pump.P.d > 0.0f ? 1 : 0);
  pvlog_event(&plog, "ctrl_mode", text);
  Serial.printf("# ctrl mode: %s\n", text);
}

// Poll the tank float switch (HAS_FLOAT 1). A debounced OK -> LOW transition logs TANK_LOW
// and stops a manual pump run (AUTO events are stopped by ctrlLoop() with end = tank_low).
void floatLoop() {
  if (!HAS_FLOAT) return;
  const int tr = float_update(&float_guard, digitalRead(pins::FLOAT_SWITCH), millis());
  if (tr > 0) {
    pvlog_event(&plog, "TANK_LOW", "float switch low on GPIO39 (debounced)");
    wifiFaultAlert("TANK_LOW", "float switch low on GPIO39 (debounced)");
  } else if (tr < 0) {
    pvlog_event(&plog, "tank_ok", "float switch recovered on GPIO39 (debounced)");
  }
  // On every pass, not only at the change: a run may be asked for just before it.
  if (ENABLE_PUMP && tankLow() && !ctrl.active && pump.P.d_req > 0.0f) {
    pump.off();
    pumpLog("pump stopped: TANK_LOW");
  }
}

// WATER: print today's integrated litres, cap status, and tank float-switch state.
void waterCommand() {
  uint32_t unix_s = 0;
  const int have_time = pvlog_time_at(&plog, millis(), &unix_s);
  const float l_day = ctrl_litres_day(&ctrl, unix_s, have_time);
  const uint32_t spray_ms = (have_time && (unix_s / 86400u) != ctrl.s.day) ? 0u : ctrl.s.spray_ms_day;
  const char *tank_str = HAS_FLOAT ? (float_guard.tank_low ? "LOW" : "OK") : "disabled (HAS_FLOAT 0)";
  if (ctrl_litre_cap_active(&ctrl)) {
    Serial.printf("# water: today %.3f / %.2f L (spray %.1f / %lu s); tank: %s\n",
                  (double)l_day, (double)ctrl.cfg.max_l_day, spray_ms / 1000.0,
                  (unsigned long)ctrl.cfg.max_spray_s_day, tank_str);
  } else {
    Serial.printf("# water: today %.3f L (litre cap OFF: %s; spray %.1f / %lu s); tank: %s\n",
                  (double)l_day,
                  ENABLE_WATER_GUARD ? "FLOW_PULSES_PER_L=0" : "ENABLE_WATER_GUARD=0",
                  spray_ms / 1000.0, (unsigned long)ctrl.cfg.max_spray_s_day, tank_str);
  }
}

// SCHED: print schedule status (and reload /schedule.csv when ENABLE_BLOCKS 1).
void schedCommand() {
  if (!ENABLE_BLOCKS) {
    Serial.println("# schedule: disabled (ENABLE_BLOCKS 0)");
    return;
  }
  loadSchedule();
}

// One typed line. ROMS, LOAD, CTRL, ARMS, WATER and SCHED in every build; PUMP only with ENABLE_PUMP 1.
void command(const char *c) {
  if (!strcmp(c, "ROMS")) romsCommand();
  else if (!strncmp(c, "LOAD", 4)) loadCommand(c + 4);
  else if (!strncmp(c, "CTRL", 4)) ctrlCommand(c + 4);
  else if (!strncmp(c, "ARMS", 4)) armsCommand(c + 4);
  else if (!strcmp(c, "WATER")) waterCommand();
  else if (!strcmp(c, "SCHED")) schedCommand();
  else if (ENABLE_PUMP && !strncmp(c, "PUMP", 4)) pumpCommand(c + 4);
  else Serial.printf("# commands: ROMS (the T_ROM block to paste, from a bus scan) | LOAD C | "
                     "LOAD R | LOAD | CTRL OFF | CTRL MANUAL | CTRL AUTO | CTRL | ARMS <p1> <p2> .. | ARMS | WATER | SCHED%s\n",
                     ENABLE_PUMP ? " | PUMP <percent> | PUMP OFF | PUMP RESET | PUMP" : "");
}

// Blanks around a command do not count: "PUMP OFF " has to stop the pump.
void readCommands() {
  static char buf[48];  // the longest: ARMS with 8 arms
  static uint8_t n = 0;
  while (Serial.available()) {
    const int c = Serial.read();
    if (c == '\n' || c == '\r') {
      while (n && buf[n - 1] == ' ') n--;
      buf[n] = 0;
      if (n) command(buf);
      n = 0;
    } else if (n < sizeof(buf) - 1 && (n || c > ' ')) {
      buf[n++] = c > ' ' ? (char)toupper(c) : ' ';  // a tab is a blank too
    }
  }
}


// ---- Arduino ---------------------------------------------------------------------------------
// FIRST ACTION of setup(): the pump gate (GPIO 32) LOW, then the two reserved Stage 2 outputs.
// The LOW level is written before each pin becomes an output (pvOutputsOff, PvDaq.h). Nothing
// may be placed above that call; tests/test_logger_robustness.py checks that it is the first
// statement.
const char *resetText(esp_reset_reason_t why) {
  switch (why) {
    case ESP_RST_POWERON: return "POWERON";
    case ESP_RST_EXT: return "EXT_PIN";
    case ESP_RST_SW: return "SOFTWARE";
    case ESP_RST_PANIC: return "PANIC";
    case ESP_RST_INT_WDT: return "INT_WDT";
    case ESP_RST_TASK_WDT: return "TASK_WDT";
    case ESP_RST_WDT: return "OTHER_WDT";
    case ESP_RST_DEEPSLEEP: return "DEEPSLEEP";
    case ESP_RST_BROWNOUT: return "BROWNOUT";
    default: return "OTHER";
  }
}

// The first event of every boot: why the chip started and, after a reset that leaves RTC
// memory alone (watchdog, panic, software), the last stage the loop had reached.
void bootEvent() {
  const esp_reset_reason_t why = esp_reset_reason();
  char text[120];
  const bool crumb = crumb_magic == CRUMB_MAGIC && crumb_stage < AT_COUNT &&
                     why != ESP_RST_POWERON && why != ESP_RST_BROWNOUT;
  if (crumb) {
    snprintf(text, sizeof(text), "reset=%s (%d); before it: %s at uptime %lu ms; heap %u B",
             resetText(why), (int)why, STAGE_NAME[crumb_stage], (unsigned long)crumb_ms,
             (unsigned)ESP.getFreeHeap());
  } else {
    snprintf(text, sizeof(text), "reset=%s (%d); heap %u B", resetText(why), (int)why,
             (unsigned)ESP.getFreeHeap());
  }
  pvlog_event(&plog, "boot", text);
  crumb_magic = CRUMB_MAGIC;
  at(AT_SETUP);
}

#if HAS_WIFI
// Override Arduino-ESP32's weak C symbol in esp32-hal-misc.c (extern "C" prevents C++ mangling)
// so initArduino() does not mark a new OTA image valid at boot before the 60 s rollback guard.
extern "C" bool verifyRollbackLater() { return true; }
#endif

void setup() {
  pvOutputsOff();
  uint32_t latch_record = 0;  // the pump's kept trip and no-flow stop, read with the other NVS keys
  Serial.begin(115200);
  delay(300);
  // The watchdog on this task (the Arduino loop task), from here on. setup() feeds it
  // between its slow steps; afterwards the Arduino core feeds it each time loop() returns.
  esp_task_wdt_config_t wdt = {LOOP_WDT_MS, 0, true};  // time-out, no idle task, reset
  if (esp_task_wdt_reconfigure(&wdt) != ESP_OK) esp_task_wdt_init(&wdt);
  enableLoopWDT();
  pinMode(pins::MARKER_BUTTON, INPUT_PULLUP);
  {
    const marker_cfg_t mcfg = {0, MARKER_MIN_PRESS_MS, MARKER_WINDOW_MS, MARKER_LONG_MS};
    const int pressed = digitalRead(pins::MARKER_BUTTON) == LOW;
    marker_init(&marker_dec, &mcfg, pressed, millis());
    marker_edges_init(&marker_edges, MARKER_DEBOUNCE_MS, pressed);
  }
  attachInterrupt(digitalPinToInterrupt(pins::MARKER_BUTTON),
                  ENABLE_MARKER_CODES ? onMarkerEdge : onMarker, ENABLE_MARKER_CODES ? CHANGE : FALLING);
  {
    const uint32_t fault_checks = (PROBE_CHECK_S > 0u) ? (PROBE_FAULT_MIN * 60u / PROBE_CHECK_S) : 3u;
    const probe_cfg_t pcfg = {ENABLE_PROBE_CHECK, PROBE_CHECK_S, fault_checks, PROBE_DEV_MAX_C,
                              PROBE_LSB_C, PROBE_MEDIAN_MOVE_C};
    probe_init(&probe_check, &pcfg);
  }
  sched_init(&sched);
  Wire.begin(pins::I2C_SDA, pins::I2C_SCL, I2C_CLOCK_HZ);
  Wire.setTimeOut(I2C_TIMEOUT_MS);  // no I2C transaction may take longer than this
  pvlog_cfg_t cfg = {};
  memcpy(cfg.t_rom, T_ROM, sizeof(cfg.t_rom));
  cfg.fail_report_after = FAIL_REPORT_AFTER;
  cfg.scan_every = ROM_SCAN_EVERY;
  cfg.event_budget_ms = EVENT_FLUSH_BUDGET_MS;
  pvlog_init(&plog, &cfg);
  bootEvent();
  // The load mode saved before the reset ('C' if none): one event per boot says which.
  {
    nvs_ready = nvs.begin("pvdaq", false);
    const bool nvs_ok = nvs_ready;
    const char m = nvs_ok ? nvs.getChar("load_mode", 'C') : 'C';
    load_mode = (m == 'R') ? 'R' : 'C';
    char text[80];
    snprintf(text, sizeof(text), "%s (%s)", loadModeText(load_mode),
             nvs_ok ? "saved mode, or the default" : "NVS not usable: default");
    pvlog_event(&plog, "load_mode", text);
    // The controller's design (arms, seed, block, position): the saved one, or a new design
    // with the default arms and a new seed. An event the reset cut short is reported once.
    const ctrl_cfg_t ccfg = {CTRL_SPRAY_S * 1000u,
                             PUMP_D_MIN,
                             HAS_FLOW,
                             CTRL_LOCKOUT_MIN * 60u,
                             CTRL_G_MIN,
                             CTRL_BAT_MIN_V,
                             CTRL_MAX_EVENTS_DAY,
                             CTRL_MAX_SPRAY_S_DAY,
                             ENABLE_WATER_GUARD ? CTRL_MAX_L_DAY : 0.0f,
                             FLOW_PULSES_PER_L,
                             CTRL_FLOW_CHECK_S * 1000u,
                             CTRL_MARK_VALID_MIN * 60000u,
                             ENABLE_WASHOUT,
                             WASHOUT_MIN_LOCKOUT_MIN * 60u,
                             WASHOUT_MAX_LOCKOUT_MIN * 60u,
                             WASHOUT_DT_C,
                             WASHOUT_U_EFF};
    ctrl_init(&ctrl, &ccfg);
    ctrl_saved_t blob;
    const bool loaded = nvs_ok && nvs.getBytes("ctrl_state", &blob, sizeof(blob)) == sizeof(blob) &&
                        ctrl_load(&ctrl, &blob, sizeof(blob));
    if (!loaded) ctrl_set_arms(&ctrl, CTRL_ARMS, sizeof(CTRL_ARMS), esp_random());
    if (nvs_ok) saveCtrl();
    ctrlDesignEvent(loaded ? "saved design" : "new design (default arms, new seed)");
    if (ctrl.interrupted) {
      char itext[64];
      snprintf(itext, sizeof(itext), "id %lu end: reboot (cut short by the reset)",
               (unsigned long)ctrl.interrupted);
      pvlog_event(&plog, "ctrl_event", itext);
    }
    const selftest_cfg_t stcfg = {ENABLE_PUMP_SELFTEST,
                                  SELFTEST_UTC_MIN,
                                  SELFTEST_WINDOW_MIN,
                                  SELFTEST_RUN_MS,
                                  SELFTEST_SETTLE_MS,
                                  SELFTEST_I_LOW_A,
                                  SELFTEST_I_HIGH_A,
                                  SELFTEST_FLOW_MIN_LMIN,
                                  SELFTEST_MIN_PULSES,
                                  FLOW_PULSES_PER_L,
                                  CTRL_BAT_MIN_V};
    selftest_init(&selftest, &stcfg);
    latch_record = pump_latch_boot(nvs_ok ? nvs.getUInt("pump_latch", 0) : 0);
    selftest_restore(&selftest, ENABLE_PUMP ? pump_latch_keep(latch_record) & PUMP_KEEP_SELFTEST : 0,
                     nvs_ok ? nvs.getUInt("st_day", 0) : 0);
    // The control mode saved before the reset: kept if this build may run it (and, for AUTO,
    // if the arms allow it), else OFF.
    const int saved = nvs_ok ? (int)nvs.getUChar("ctrl_mode", CTRL_OFF) : CTRL_OFF;
    ctrl_mode = ctrl_boot_mode(saved, ENABLE_PUMP, BUCKET_TEST);
    if (ctrl_mode == CTRL_AUTO && ctrl_auto_refusal(&ctrl)) ctrl_mode = CTRL_OFF;
    if (ctrl_mode == CTRL_AUTO && !loaded) ctrl_mode = CTRL_OFF;
    char ctext[160];
    if (ctrl_mode != saved) {
      const char *why = ctrl_mode_refusal(saved, ENABLE_PUMP, BUCKET_TEST);
      if (!why && saved == CTRL_AUTO) why = ctrl_auto_refusal(&ctrl);
      if (!why && saved == CTRL_AUTO && !loaded) why = "ctrl_state missing or corrupted in NVS";
      // Forgotten for good: once the reason is gone (another build, a repaired design), a later
      // boot must not bring the old mode back by itself. Somebody types CTRL again.
      const bool off_saved = nvs.putUChar("ctrl_mode", CTRL_OFF) == 1;
      ctrl_mode_saved = off_saved || !ENABLE_PUMP;
      snprintf(ctext, sizeof(ctext), "off (saved %s refused: %s)%s", ctrl_mode_text(saved),
               why ? why : "not a mode", off_saved ? "" : "; NOT saved in NVS");
    } else {
      snprintf(ctext, sizeof(ctext), "%s (%s)", ctrl_mode_text(ctrl_mode),
               nvs_ok ? "saved mode, or the default" : "NVS not usable: default");
    }
    pvlog_event(&plog, "ctrl_mode", ctext);
  }
  gbt_init(&det, nasim_score_nowind, /*use_wind=*/0, /*hybrid=*/1, NASIM_P_THRESHOLD,
           NASIM_PERSIST);
  thr_init(&det_thr, THR_RISE_C);
  cusum_inc_init(&det_cusum, CUSUM_KAPPA_C, CUSUM_H_C);
  {
    const det_gate_cfg_t gate_cfg = {NASIM_START_MIN, NASIM_END_MIN, MIN_GOOD_PROBES,
                                     DET_RESET_AFTER_FAILS, {0, 0, 0}};
    probe_det_gate_init(&det_gate, &gate_cfg);
  }
  Serial.println("# PV Phase 0 logger. NASIM-GBT (no wind, double) trained on SYNTHETIC data.");
  Serial.printf("# alarm = %d NASIM-GBT (p >= %.3f, %d rows) + %d threshold (rise >= %.2f C in "
                "10 min) + %d CUSUM (kappa %.3f C, h %.2f C); settings from SYNTHETIC data\n",
                NASIM_ALARM_NASIM, (double)NASIM_P_THRESHOLD, NASIM_PERSIST,
                NASIM_ALARM_THRESHOLD, (double)THR_RISE_C, NASIM_ALARM_CUSUM,
                (double)CUSUM_KAPPA_C, (double)CUSUM_H_C);
  Serial.println("# timestamps are UTC (DS3231)");
  // A first begin() of everything for the boot report. Whatever is missing now is started
  // again by the first row, and by every row after it, until it answers.
  for (PvDevice *d : DEVICES) {
    feedLoopWDT();
    if (d != &panel && d != &sd) d->begin();  // the flash ring too (formats itself once)
  }
  if (hub.ok()) panel.begin();  // the INA226 needs the PaHub
  feedLoopWDT();
  {
    const uint32_t nvs_utc = nvs_ready ? nvs.getUInt("last_utc", 0) : 0;
    const bool rtc_ok = rtc.ok() && rtc.read();
    pvlog_boot_rtc_check(&plog, nvs_utc, rtc_ok ? 1 : 0, (rtc_ok && rtc.timeValid) ? 1 : 0,
                         rtc_ok ? rtc.time().unixtime() : 0);
  }
  // The store finds what an earlier run left in the ring and mounts the card (no format).
  pvstore_init(&store, pvlog_file_head(), PVLOG_EVENTS_HEADER, MARKERS_HEADER);
  pvstore_set_header(&store, PVK_CTRL, ctrl_events_header());
  pvstore_begin(&store, &SIO);
  if (ENABLE_BLOCKS) loadSchedule();
  if (ctrl.interrupted) ctrlEventsLine(ctrl.cut);  // the event the reset cut short (end = reboot)
  feedLoopWDT();
  reportRomScan();
  feedLoopWDT();
  if (BUCKET_TEST) {
    Serial.printf("# BUCKET TEST BUILD (bench only, not for the field): PUMP_D_MIN %.2f, "
                  "PUMP_I_DRY_A %.2f A; other protections unchanged\n", (double)PUMP_D_MIN,
                  (double)PUMP_I_DRY_A);
  }
  if (hub.ok()) pump_ina.begin();  // battery V (bat_V) in every build
  if (ENABLE_PUMP) {
    if (!pump.begin()) Serial.println("# pump: LEDC attach FAILED: the pump is held off");
    Serial.printf("# pump: enabled, off. INA226 pump = %s. Commands: PUMP <percent> | PUMP OFF | "
                  "PUMP RESET | PUMP (PUMP <percent> only in CTRL MANUAL)\n", pump_ina.statusText());
    // A stop from before the reset still stands (pv_pump_logic.h).
    latch_record = pump_latch_begin(&pump_latch, latch_record, writePumpLatch(latch_record), millis());
    pump.restore(pump_latch_trip(latch_record));
    ctrl_restore_fault(&ctrl, pump_latch_keep(latch_record) & PUMP_KEEP_NO_FLOW);
    char stops[96];
    if (*pump_latch_text(latch_record, stops, sizeof(stops))) {
      char text[160];
      snprintf(text, sizeof(text), "still stopped after the reset: %s; off until PUMP RESET", stops);
      pvlog_event(&plog, "PUMP_FAULT", text);
      pumpLog(text);
      wifiFaultAlert("PUMP_FAULT", text);
    }
  }
  if (HAS_FLOW) {
    flow.begin();
    Serial.printf("# flow sensor on GPIO%d: %s%s%s; %s\n", pins::FLOW_PULSE, flow.statusText(),
                  flow.detail()[0] ? ", " : "", flow.detail(),
                  FLOW_PULSES_PER_L > 0 ? "calibrated" : "NOT calibrated: raw pulses only");
  }
  if (ENABLE_WATER_GUARD) {
    char wtext[128];
    if (ctrl_litre_cap_active(&ctrl)) {
      snprintf(wtext, sizeof(wtext), "litre cap %.2f L/day active (FLOW_PULSES_PER_L %.1f); "
               "spray-s cap %lu s/day", (double)CTRL_MAX_L_DAY, (double)FLOW_PULSES_PER_L,
               (unsigned long)CTRL_MAX_SPRAY_S_DAY);
    } else {
      snprintf(wtext, sizeof(wtext), "FLOW_PULSES_PER_L is 0 (uncalibrated): litre cap %.2f L "
               "DISABLED; falling back to spray-seconds cap (%lu s/day)",
               (double)CTRL_MAX_L_DAY, (unsigned long)CTRL_MAX_SPRAY_S_DAY);
    }
    pvlog_event(&plog, "water_guard", wtext);
    Serial.printf("# water guard: %s\n", wtext);
  }
  if (HAS_FLOAT) {
    pinMode(pins::FLOAT_SWITCH, INPUT);
    float_init(&float_guard, FLOAT_DEBOUNCE_MS, FLOAT_LOW_LEVEL,
               digitalRead(pins::FLOAT_SWITCH), millis());
    Serial.printf("# float switch on GPIO%d (external pull-up required): %s (debounce %lu ms)\n",
                  pins::FLOAT_SWITCH, float_guard.tank_low ? "LOW" : "OK",
                  (unsigned long)FLOAT_DEBOUNCE_MS);
    if (float_guard.tank_low) {
      pvlog_event(&plog, "TANK_LOW", "float switch low at boot (GPIO39)");
      wifiFaultAlert("TANK_LOW", "float switch low at boot (GPIO39)");
    }
  } else {
    float_init(&float_guard, FLOAT_DEBOUNCE_MS, FLOAT_LOW_LEVEL, !FLOAT_LOW_LEVEL, millis());
    Serial.println("# float switch: disabled (HAS_FLOAT 0)");
  }
#if HAS_WIFI
  {
    const PvWifiCreds creds = {PV_WIFI_SSID, PV_WIFI_PASS, PV_TG_BOT_TOKEN, PV_TG_CHAT_ID,
                               PV_OTA_HOSTNAME, PV_OTA_PASSWORD};
    pvWifiBegin(creds);
    Serial.printf("# wifi: background task started (core 0); OTA %s; SSID %s\n",
                  wifi_ota_password_ok(PV_OTA_PASSWORD) ? "in CTRL OFF only" : "disabled",
                  PV_WIFI_SSID[0] ? "set" : "EMPTY (copy pv_secrets.example.h -> pv_secrets.h)");
    if (!wifi_ota_password_ok(PV_OTA_PASSWORD)) {
      Serial.println("# wifi: OTA disabled (PV_OTA_PASSWORD is empty; set a non-empty password in pv_secrets.h)");
    }
  }
#endif
  Serial.printf("# ctrl mode: %s (CTRL OFF | CTRL MANUAL | CTRL AUTO; PROPOSAL, default OFF)\n",
                ctrl_mode_text(ctrl_mode));
  Serial.println("# type ROMS for the T_ROM block to paste (bus scan, temperatures)");
  Serial.printf("# watchdog on the loop task: %lu ms; LittleFS ring: %s, %lu lines waiting\n",
                (unsigned long)LOOP_WDT_MS, flash_ring.ok() ? "ready" : "NOT USABLE",
                (unsigned long)pvstore_waiting(&store));
  Serial.println(PVLOG_VERSION_LINE);
  Serial.println(pvlog_header());
  at(AT_IDLE);
}

void loop() {
  static uint32_t next = millis();
  static uint32_t n = 0;
  pollMarker();
  if (mark_ms && !selftest.active) logMarker();
  readCommands();
  pvWifiConfirmOtaIfReady(millis());
  if (HAS_FLOAT) floatLoop();
  if (ENABLE_PUMP) {
    at(AT_PUMP);
    pumpLoop();                             // soft start and protection, every pass
    at(AT_IDLE);
  }
  if (ENABLE_PUMP) {
    at(AT_PUMP);
    ctrlLoop();                             // the running AUTO event's clock
    if (ENABLE_PUMP_SELFTEST) selftestLoop();
    at(AT_IDLE);
  }
  if ((int32_t)(millis() - next) < 0 || selftest.active) return;
  next += SAMPLE_PERIOD_MS;                 // fixed grid: no drift from the sampling time
  if ((int32_t)(millis() - next) >= 0) {    // more than one period late: skip, don't burst
    Serial.println("# warning: sample period overrun, schedule resynchronised");
    next = millis() + SAMPLE_PERIOD_MS;
  }
  const uint32_t base_before = plog.base_ms;
  sample(n);
  bool anchor_off = false;
  if (anchor_s && plog.base_valid && plog.base_ms != base_before) {
    uint32_t au = 0, eu = 0;
    unsigned am = 0;
    if (utcOf(millis(), au, am) && pvlog_time_at(&plog, millis(), &eu)) {
      const int64_t d = (int64_t)au - (int64_t)eu;
      anchor_off = d > 3 || d < -3;
    }
  }
  if (n % RESYNC_EVERY == 0 || !anchor_s || anchor_off) syncRtcEdge();  // after the row: may block ~1 s
  if (ENABLE_PUMP && ENABLE_PUMP_SELFTEST) selftestStart();
  at(AT_IDLE);
  n++;
}
