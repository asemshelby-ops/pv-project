/* Daily pump self-test logic and fault classifier. Plain C99, no Arduino: compiled into the
 * logger and tested on the PC (tests/test_pump_selftest.py).
 *
 * Once per UTC day inside [utc_min, utc_min + window_min) (default 06:00 UTC = 09:00 Makkah),
 * ONLY when CTRL mode is AUTO, no event is running, tank is not low, battery gate is OK, pump
 * is not faulted (a trip or a no-flow stop that waits for PUMP RESET counts as a fault), and
 * flow sensor answers: the caller runs the pump at 100 % for run_ms (2 s)
 * through the existing pump driver (soft start + INA226 trips remain active).
 *
 * After settle_ms (soft start), INA226 current samples are recorded; at the end (or on trip),
 * median current and flow are classified into:
 *   PASS         normal current and flow above limit
 *   CLOG         normal current, low flow
 *   DRY_OR_OPEN  low current (or dry/sensor trip, or missing current reading)
 *   JAM          high current (or over-current trip)
 *
 * Any non-PASS outcome latches S->fault = 1 (blocking AUTO spraying) until selftest_clear_fault()
 * (serial command PUMP RESET).
 */
#ifndef PV_SELFTEST_LOGIC_H
#define PV_SELFTEST_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
  SELFTEST_NONE = 0,
  SELFTEST_PASS = 1,
  SELFTEST_CLOG = 2,
  SELFTEST_DRY_OR_OPEN = 3,
  SELFTEST_JAM = 4,
  SELFTEST_N = 5
};

#define SELFTEST_MAX_SAMPLES 64

typedef struct {
  uint32_t enabled;          /* ENABLE_PUMP_SELFTEST */
  uint32_t utc_min;          /* scheduled UTC minute of day (0..1439; 360 = 06:00 UTC) */
  uint32_t window_min;       /* trigger window length in minutes (>= 1) */
  uint32_t run_ms;           /* total test duration, ms (2000) */
  uint32_t settle_ms;        /* ignore current samples before this elapsed time, ms (1000) */
  float i_low_a;             /* < i_low_a -> DRY_OR_OPEN */
  float i_high_a;            /* > i_high_a -> JAM */
  float flow_min_lmin;       /* calibrated L/min threshold -> CLOG */
  uint32_t min_pulses;       /* uncalibrated raw pulse threshold -> CLOG */
  float pulses_per_l;        /* FLOW_PULSES_PER_L (<= 0 = uncalibrated) */
  float bat_min_v;           /* battery gate threshold, V */
} selftest_cfg_t;

typedef struct {
  uint32_t result;           /* SELFTEST_PASS / CLOG / DRY_OR_OPEN / JAM */
  float median_i_a;          /* median settled pump current, A (NaN if no sample) */
  float flow_lmin;           /* flow rate over the run, L/min (NaN if uncalibrated) */
  uint32_t pulses;           /* flow pulses counted during the run */
  uint32_t run_ms;           /* actual elapsed duration, ms */
  uint32_t samples;          /* current samples included in median */
  uint32_t trip_reason;      /* PUMP_TRIP_* if hardware protection tripped, else 0 */
  uint32_t unix_s;           /* UTC start timestamp */
} selftest_out_t;

typedef struct {
  selftest_cfg_t cfg;
  uint32_t active;           /* 1 = test currently running */
  uint32_t fault;            /* 1 = latched fail; cleared ONLY by selftest_clear_fault() */
  uint32_t last_day;         /* UTC day (unix_s / 86400) last started (0 = never) */
  uint32_t start_ms;
  uint32_t start_unix_s;
  uint32_t flow_start;
  uint32_t last_result;      /* most recent SELFTEST_* */
  uint32_t n_samples;
  float i_samples[SELFTEST_MAX_SAMPLES];
} selftest_t;

void selftest_init(selftest_t *S, const selftest_cfg_t *cfg);
/* Restore persisted fault latch and last run UTC day from NVS on boot. */
void selftest_restore(selftest_t *S, uint32_t fault, uint32_t last_day);

/* Pure median of n finite samples (up to SELFTEST_MAX_SAMPLES); NaN if n == 0. */
float selftest_median(const float *samples, uint32_t n);

/* Pure classifier: maps (median_i_a, flow_lmin, pulses, trip_reason) -> SELFTEST_*.
 * trip_reason uses PUMP_TRIP_* constants (pv_pump_logic.h). */
uint32_t selftest_classify(const selftest_cfg_t *cfg, float median_i_a, float flow_lmin,
                           uint32_t pulses, uint32_t trip_reason);

/* Check schedule & gates once per row or loop. Returns 1 if self-test started (caller must
 * call selftest_begin_run and request 100 % duty via the normal pump driver); 0 otherwise. */
int selftest_maybe_start(selftest_t *S, int ctrl_mode, int ctrl_active, int have_time,
                         uint32_t unix_s, int tank_low, float bat_v, int pump_fault, int flow_ok,
                         uint32_t flow_pulses, uint32_t now_ms);

/* Right before the pump is asked to run: run_ms, settle_ms and the pulses count from here. The
 * lines that report the start can take seconds on the card; they come before this. */
void selftest_begin_run(selftest_t *S, uint32_t flow_pulses, uint32_t now_ms);

/* Record one fresh INA226 current sample during an active self-test. */
void selftest_sample(selftest_t *S, uint32_t now_ms, float i_a, int ok);

/* Service an active self-test on every loop pass. Returns:
 *   1   finished (out filled; caller MUST stop pump; S->fault latched if result != PASS)
 *  -1   aborted due to tank_low (caller MUST stop pump; not a pump hardware fault)
 *   0   still running or idle */
int selftest_service(selftest_t *S, uint32_t now_ms, uint32_t flow_pulses, int pump_tripped,
                     uint32_t trip_reason, int tank_low, selftest_out_t *out);

void selftest_abort(selftest_t *S);
void selftest_clear_fault(selftest_t *S);

const char *selftest_result_text(uint32_t res);
uint32_t selftest_sizeof(void);
uint32_t selftest_cfg_sizeof(void);
uint32_t selftest_out_sizeof(void);

#ifdef __cplusplus
}
#endif
#endif
