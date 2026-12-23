/* See pv_selftest_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_selftest_logic.h"
#include "pv_ctrl_logic.h"
#include "pv_pump_logic.h"

#include <math.h>
#include <string.h>

void selftest_init(selftest_t *S, const selftest_cfg_t *cfg) {
  memset(S, 0, sizeof(*S));
  S->cfg = *cfg;
}

void selftest_restore(selftest_t *S, uint32_t fault, uint32_t last_day) {
  S->fault = fault ? 1u : 0u;
  S->last_day = last_day;
}

float selftest_median(const float *samples, uint32_t n) {
  if (n == 0u) return NAN;
  if (n > SELFTEST_MAX_SAMPLES) n = SELFTEST_MAX_SAMPLES;
  float buf[SELFTEST_MAX_SAMPLES];
  uint32_t m = 0u;
  for (uint32_t k = 0u; k < n; k++) {
    if (!isnan(samples[k]) && !isinf(samples[k])) buf[m++] = samples[k];
  }
  if (m == 0u) return NAN;
  for (uint32_t i = 1u; i < m; i++) {
    const float v = buf[i];
    uint32_t j = i;
    while (j > 0u && buf[j - 1u] > v) {
      buf[j] = buf[j - 1u];
      j--;
    }
    buf[j] = v;
  }
  if (m & 1u) return buf[m / 2u];
  return 0.5f * (buf[m / 2u - 1u] + buf[m / 2u]);
}

uint32_t selftest_classify(const selftest_cfg_t *cfg, float median_i_a, float flow_lmin,
                           uint32_t pulses, uint32_t trip_reason) {
  if (trip_reason == PUMP_TRIP_OVERCURRENT) return SELFTEST_JAM;
  if (trip_reason == PUMP_TRIP_DRY || trip_reason == PUMP_TRIP_SENSOR) return SELFTEST_DRY_OR_OPEN;
  if (isnan(median_i_a) || isinf(median_i_a)) return SELFTEST_DRY_OR_OPEN;
  if (median_i_a > cfg->i_high_a) return SELFTEST_JAM;
  if (median_i_a < cfg->i_low_a) return SELFTEST_DRY_OR_OPEN;
  if (cfg->pulses_per_l > 0.0f) {
    if (!(flow_lmin >= cfg->flow_min_lmin)) return SELFTEST_CLOG;
  } else {
    if (pulses < cfg->min_pulses) return SELFTEST_CLOG;
  }
  return SELFTEST_PASS;
}

static int in_schedule_window(uint32_t utc_min_now, uint32_t start_min, uint32_t window_min) {
  if (window_min == 0u) return 0;
  if (window_min >= 1440u) return 1;
  const uint32_t start = start_min % 1440u;
  const uint32_t end = start + window_min;
  if (end <= 1440u) return utc_min_now >= start && utc_min_now < end;
  return utc_min_now >= start || utc_min_now < (end - 1440u);
}

int selftest_maybe_start(selftest_t *S, int ctrl_mode, int ctrl_active, int have_time,
                         uint32_t unix_s, int tank_low, float bat_v, int pump_fault, int flow_ok,
                         uint32_t flow_pulses, uint32_t now_ms) {
  if (!S->cfg.enabled || S->active || S->fault) return 0;
  if (ctrl_mode != CTRL_AUTO || ctrl_active) return 0;
  if (!have_time || unix_s == 0u) return 0;
  if (tank_low || !(bat_v >= S->cfg.bat_min_v) || pump_fault || !flow_ok) return 0;
  const uint32_t day = unix_s / 86400u;
  if (day == S->last_day) return 0;
  const uint32_t min_of_day = (unix_s % 86400u) / 60u;
  if (!in_schedule_window(min_of_day, S->cfg.utc_min, S->cfg.window_min)) return 0;
  S->active = 1u;
  S->last_day = day;
  S->start_ms = now_ms;
  S->start_unix_s = unix_s;
  S->flow_start = flow_pulses;
  S->n_samples = 0u;
  return 1;
}

void selftest_begin_run(selftest_t *S, uint32_t flow_pulses, uint32_t now_ms) {
  S->start_ms = now_ms;
  S->flow_start = flow_pulses;
}

void selftest_sample(selftest_t *S, uint32_t now_ms, float i_a, int ok) {
  if (!S->active || !ok || isnan(i_a) || isinf(i_a)) return;
  if ((uint32_t)(now_ms - S->start_ms) < S->cfg.settle_ms) return;
  if (S->n_samples < SELFTEST_MAX_SAMPLES) S->i_samples[S->n_samples++] = i_a;
}

int selftest_service(selftest_t *S, uint32_t now_ms, uint32_t flow_pulses, int pump_tripped,
                     uint32_t trip_reason, int tank_low, selftest_out_t *out) {
  if (!S->active) return 0;
  if (tank_low) {
    S->active = 0u;
    return -1;
  }
  const uint32_t elapsed = now_ms - S->start_ms;
  if (!pump_tripped && elapsed < S->cfg.run_ms) return 0;

  const uint32_t pulses = flow_pulses - S->flow_start;
  const float med_i = selftest_median(S->i_samples, S->n_samples);
  const float flow_lmin =
      (S->cfg.pulses_per_l > 0.0f && elapsed > 0u)
          ? (float)((double)pulses / (double)S->cfg.pulses_per_l * 60000.0 / (double)elapsed)
          : NAN;
  const uint32_t res =
      selftest_classify(&S->cfg, med_i, flow_lmin, pulses, pump_tripped ? trip_reason : 0u);
  S->active = 0u;
  S->last_result = res;
  if (res != SELFTEST_PASS) S->fault = 1u;
  if (out) {
    out->result = res;
    out->median_i_a = med_i;
    out->flow_lmin = flow_lmin;
    out->pulses = pulses;
    out->run_ms = elapsed;
    out->samples = S->n_samples;
    out->trip_reason = pump_tripped ? trip_reason : 0u;
    out->unix_s = S->start_unix_s;
  }
  return 1;
}

void selftest_abort(selftest_t *S) { S->active = 0u; }

void selftest_clear_fault(selftest_t *S) { S->fault = 0u; }

const char *selftest_result_text(uint32_t res) {
  static const char *const T[SELFTEST_N] = {"", "PASS", "CLOG", "DRY_OR_OPEN", "JAM"};
  return res < SELFTEST_N ? T[res] : "?";
}

uint32_t selftest_sizeof(void) { return (uint32_t)sizeof(selftest_t); }
uint32_t selftest_cfg_sizeof(void) { return (uint32_t)sizeof(selftest_cfg_t); }
uint32_t selftest_out_sizeof(void) { return (uint32_t)sizeof(selftest_out_t); }
