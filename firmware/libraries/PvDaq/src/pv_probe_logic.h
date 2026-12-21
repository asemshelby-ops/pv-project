/* DS18B20 panel probe cross-check (T1..T5 vs panel median). Plain C99, no Arduino:
 * compiled into the logger and tested on the PC (tests/test_batch_b.py).
 *
 * Every check_s (default 600 s = 10 min), computes the median of the valid T1..T5 readings
 * (needs >= 3 valid probes so a single bad probe cannot pull the median).
 * Flags probe k (k = 0..4 for T1..T5) in `flags` bitmask without dropping any raw data:
 *   - Bit k       (1u << k):     deviation |T_k - median| > dev_max_c for fault_checks in a row
 *                                (default 3 checks = 30 min)
 *   - Bit (k + 5) (1u << (k+5)): stuck: |T_k - ref_T_k| < lsb_c (has not changed by 1 LSB) for
 *                                fault_checks in a row while |median - ref_median| >= median_move_c
 */
#ifndef PV_PROBE_LOGIC_H
#define PV_PROBE_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PROBE_N_PANEL 5
#define PROBE_DEV_BIT(k)   (1u << (k))
#define PROBE_STUCK_BIT(k) (1u << ((k) + PROBE_N_PANEL))

typedef struct {
  uint32_t enabled;          /* ENABLE_PROBE_CHECK */
  uint32_t check_s;          /* interval between checks, s (600 = 10 min) */
  uint32_t fault_checks;     /* consecutive bad checks to flag (3 = 30 min at 10 min step) */
  float dev_max_c;           /* max allowed |T_k - median|, degC */
  float lsb_c;               /* 1 LSB of DS18B20 = 0.0625 degC */
  float median_move_c;       /* minimum median movement to judge a probe stuck */
} probe_cfg_t;

typedef struct {
  probe_cfg_t cfg;
  uint32_t has_last_check;
  uint32_t last_check_s;     /* elapsed seconds (or unix_s) of the last 10-min check */
  uint32_t flags;            /* current bitmask: bits 0..4 dev, bits 5..9 stuck */
  float last_median;         /* median at last check (NaN if < 3 valid probes) */
  uint32_t dev_run[PROBE_N_PANEL];     /* consecutive checks with |T_k - med| > dev_max_c */
  uint32_t stuck_run[PROBE_N_PANEL];   /* consecutive checks with T_k unchanged (< lsb_c) */
  float stuck_ref_t[PROBE_N_PANEL];    /* T_k when the unchanged streak began */
  float stuck_ref_med[PROBE_N_PANEL];  /* median when the unchanged streak began */
  uint8_t stuck_has_ref[PROBE_N_PANEL];
  uint8_t pad[3];
} probe_check_t;

void probe_init(probe_check_t *P, const probe_cfg_t *cfg);

/* Feed T1..T5 at time `now_s` (monotonic seconds, e.g. unix_s or uptime_ms / 1000).
 * Runs a cross-check only when at least check_s have elapsed since the previous check
 * (or on the very first call with >= 3 valid probes to anchor references).
 * Returns bitmask of flags that CHANGED (old_flags ^ new_flags); 0 if no transition. */
uint32_t probe_update(probe_check_t *P, uint32_t now_s, const float t[PROBE_N_PANEL]);

uint32_t probe_sizeof(void);
uint32_t probe_cfg_sizeof(void);

/* ---- Detector input: the good back-sheet probes (decision 2026-12-21) ------------------------
 * A probe is bad on a row when it has no value (NaN/inf: a failed read), when it reads a
 * DS18B20 sentinel (85.0 degC power-on reset, -127.0 degC no answer), or when `flags` (the
 * row's probe_flag) has its DEV or STUCK bit set. The same rule as the PC
 * (analysis/ingest.py good_probes, config.MIN_GOOD_PROBES).
 * Writes T_k to out[k] for a good probe and NAN for a bad one, and returns the number of good
 * probes. The detectors (export/c/nasim.c) average the non-NaN values; the logger runs them
 * only when the count is >= MIN_GOOD_PROBES (pv_config.h). */
int probe_is_sentinel(float t);
int probe_detector_inputs(const float t[PROBE_N_PANEL], uint32_t flags,
                          double out[PROBE_N_PANEL]);

#ifdef __cplusplus
}
#endif
#endif
