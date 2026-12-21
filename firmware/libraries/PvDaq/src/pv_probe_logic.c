/* See pv_probe_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_probe_logic.h"

#include <math.h>
#include <string.h>

void probe_init(probe_check_t *P, const probe_cfg_t *cfg) {
  memset(P, 0, sizeof(*P));
  P->cfg = *cfg;
  if (P->cfg.fault_checks == 0u) P->cfg.fault_checks = 3u;
  P->last_median = NAN;
}

static int panel_median(const float t[PROBE_N_PANEL], float *out) {
  float v[PROBE_N_PANEL];
  int n = 0;
  for (int k = 0; k < PROBE_N_PANEL; k++) {
    if (!isnan(t[k]) && !isinf(t[k])) v[n++] = t[k];
  }
  if (n < 3) return 0; /* need at least 3 valid probes for a robust median */
  for (int i = 1; i < n; i++) {
    const float x = v[i];
    int j = i;
    while (j > 0 && v[j - 1] > x) {
      v[j] = v[j - 1];
      j--;
    }
    v[j] = x;
  }
  *out = (n & 1) ? v[n / 2] : 0.5f * (v[n / 2 - 1] + v[n / 2]);
  return 1;
}

uint32_t probe_update(probe_check_t *P, uint32_t now_s, const float t[PROBE_N_PANEL]) {
  if (!P->cfg.enabled) return 0u;
  if (P->has_last_check && (uint32_t)(now_s - P->last_check_s) < P->cfg.check_s) return 0u;

  float med = NAN;
  if (!panel_median(t, &med)) return 0u;

  P->has_last_check = 1u;
  P->last_check_s = now_s;
  P->last_median = med;

  const uint32_t prev_flags = P->flags;
  uint32_t next_flags = 0u;
  const float lsb_eps = P->cfg.lsb_c * 0.5f; /* half-LSB tolerance against float rounding */

  for (int k = 0; k < PROBE_N_PANEL; k++) {
    if (isnan(t[k]) || isinf(t[k])) {
      /* Missing reads are already tracked by pv_log_logic.c (sens_fail); don't double-flag. */
      P->dev_run[k] = 0u;
      P->stuck_run[k] = 0u;
      P->stuck_has_ref[k] = 0u;
      continue;
    }

    /* 1. Deviation from panel median. */
    if (fabsf(t[k] - med) > P->cfg.dev_max_c) {
      if (P->dev_run[k] < P->cfg.fault_checks) P->dev_run[k]++;
    } else {
      P->dev_run[k] = 0u;
    }
    if (P->dev_run[k] >= P->cfg.fault_checks) next_flags |= PROBE_DEV_BIT(k);

    /* 2. Stuck probe: unchanged by 1 LSB over fault_checks intervals while median moved. */
    if (!P->stuck_has_ref[k]) {
      P->stuck_has_ref[k] = 1u;
      P->stuck_ref_t[k] = t[k];
      P->stuck_ref_med[k] = med;
      P->stuck_run[k] = 0u;
    } else if (fabsf(t[k] - P->stuck_ref_t[k]) < (P->cfg.lsb_c - lsb_eps)) {
      if (P->stuck_run[k] < P->cfg.fault_checks) P->stuck_run[k]++;
      if (P->stuck_run[k] >= P->cfg.fault_checks &&
          fabsf(med - P->stuck_ref_med[k]) >= (P->cfg.median_move_c - 1e-5f)) {
        next_flags |= PROBE_STUCK_BIT(k);
      }
    } else {
      /* Probe moved by at least 1 LSB: healthy, reset reference. */
      P->stuck_ref_t[k] = t[k];
      P->stuck_ref_med[k] = med;
      P->stuck_run[k] = 0u;
    }
  }

  P->flags = next_flags;
  return prev_flags ^ next_flags;
}

int probe_is_sentinel(float t) {
  /* DS18B20 values are multiples of 1/16 degC, so 85.0 and -127.0 are exact; the tolerance
   * matches the PC readers (1e-4 degC). */
  return fabsf(t - 85.0f) <= 1e-4f || fabsf(t + 127.0f) <= 1e-4f;
}

int probe_detector_inputs(const float t[PROBE_N_PANEL], uint32_t flags,
                          double out[PROBE_N_PANEL]) {
  int n = 0;
  for (int k = 0; k < PROBE_N_PANEL; k++) {
    const uint32_t bad_bits = PROBE_DEV_BIT(k) | PROBE_STUCK_BIT(k);
    const int good = !isnan(t[k]) && !isinf(t[k]) && !probe_is_sentinel(t[k]) &&
                     (flags & bad_bits) == 0u;
    out[k] = good ? (double)t[k] : (double)NAN;
    n += good;
  }
  return n;
}

uint32_t probe_sizeof(void) { return (uint32_t)sizeof(probe_check_t); }
uint32_t probe_cfg_sizeof(void) { return (uint32_t)sizeof(probe_cfg_t); }

void probe_det_gate_init(det_gate_t *G, const det_gate_cfg_t *cfg) {
  memset(G, 0, sizeof(*G));
  G->cfg = *cfg;
  G->det_doy = -1;
  G->det_fails = 0u;
  G->det_good_mask = 0u;
}

uint32_t probe_det_gate_step(det_gate_t *G, int have_time, int doy, int minute,
                             const float t[PROBE_N_PANEL], uint32_t probe_flag,
                             double ta, double g, double out_t[PROBE_N_PANEL],
                             int *out_n_good, uint8_t *out_good_mask) {
  const int n_good = probe_detector_inputs(t, probe_flag, out_t);
  uint8_t mask = 0u;
  for (int k = 0; k < PROBE_N_PANEL; k++) {
    if (!isnan(out_t[k])) mask |= (uint8_t)(1u << k);
  }
  if (out_n_good) *out_n_good = n_good;
  if (out_good_mask) *out_good_mask = mask;

  const int complete = have_time && !isnan(ta) && !isinf(ta) && !isnan(g) && !isinf(g) &&
                       n_good >= G->cfg.min_good_probes;
  const int in_window = have_time && minute >= G->cfg.start_min && minute < G->cfg.end_min;
  uint32_t act = 0u;

  if (complete && in_window) {
    G->det_fails = 0u;
    if (doy != G->det_doy) {
      act |= PROBE_GATE_RESET;
      G->det_doy = doy;
      G->det_good_mask = mask;
    } else if (mask != G->det_good_mask) {
      act |= PROBE_GATE_RESET | PROBE_GATE_RESET_PROBES;
      G->det_good_mask = mask;
    }
    act |= PROBE_GATE_RUN;
  } else if (have_time && !in_window) {
    if (G->det_doy != -1) act |= PROBE_GATE_RESET;
    G->det_doy = -1;
    G->det_fails = 0u;
    G->det_good_mask = 0u;
  } else {
    act |= PROBE_GATE_SKIPPED;
    if (G->det_fails < 255u) G->det_fails++;
    if (G->det_fails == G->cfg.reset_after_fails && G->det_doy != -1) {
      act |= PROBE_GATE_RESET | PROBE_GATE_RESET_FAILS;
      G->det_doy = -1;
      G->det_good_mask = 0u;
    }
  }
  return act;
}

uint32_t probe_det_gate_sizeof(void) { return (uint32_t)sizeof(det_gate_t); }
uint32_t probe_det_gate_cfg_sizeof(void) { return (uint32_t)sizeof(det_gate_cfg_t); }
