#include "pv_pump_logic.h"

#include <math.h>
#include <stdio.h>

static void pump_off(pump_t *p) {
  p->d = 0.0f;
  p->over_n = p->fail_n = p->dry_active = 0;
}

static void pump_trip(pump_t *p, uint32_t reason) {
  pump_off(p);
  p->d_req = 0.0f;
  p->state = PUMP_TRIP;
  p->trip_reason = reason;
}

void pump_init(pump_t *p, const pump_cfg_t *cfg, uint32_t now_ms) {
  p->cfg = *cfg;
  p->state = PUMP_IDLE;
  p->trip_reason = PUMP_TRIP_NONE;
  p->d_req = 0.0f;
  p->i_last = 0.0f;
  p->t_last_ms = p->t_start_ms = p->dry_since_ms = now_ms;
  pump_off(p);
}

void pump_request(pump_t *p, float duty) {
  if (p->state == PUMP_TRIP) return;
  if (!(duty >= p->cfg.d_min)) duty = 0.0f;  // also catches NaN
  if (duty > 1.0f) duty = 1.0f;
  p->d_req = duty;
}

float pump_service(pump_t *p, uint32_t now_ms) {
  uint32_t dt = now_ms - p->t_last_ms;  // wrap-around safe
  p->t_last_ms = now_ms;
  if (p->state == PUMP_TRIP) return 0.0f;
  if (p->d_req <= 0.0f) {
    pump_off(p);
    p->state = PUMP_IDLE;
    return 0.0f;
  }
  if (p->d <= 0.0f) p->t_start_ms = now_ms;  // leaving 0: a new start
  if (p->d < p->d_req) {
    if (dt > p->cfg.max_step_ms) dt = p->cfg.max_step_ms;
    p->d += p->cfg.ramp_ms ? (float)dt / (float)p->cfg.ramp_ms : 1.0f;
  }
  if (p->d >= p->d_req) {  // reached, or the request was lowered
    p->d = p->d_req;
    p->state = PUMP_RUN;
  } else {
    p->state = PUMP_RAMP;
    p->dry_active = 0;  // the dry-run check needs the full requested duty
  }
  return p->d;
}

void pump_reading(pump_t *p, uint32_t now_ms, float i_a, int ok) {
  if (p->state != PUMP_RAMP && p->state != PUMP_RUN) return;
  if (!ok) {
    if (++p->fail_n >= p->cfg.ina_fail_limit) pump_trip(p, PUMP_TRIP_SENSOR);
    return;
  }
  p->fail_n = 0;
  p->i_last = i_a;
  if (fabsf(i_a) > p->cfg.i_trip_a) {  // minus: the sensor's two current wires are swapped
    if (++p->over_n >= p->cfg.i_trip_n) pump_trip(p, PUMP_TRIP_OVERCURRENT);
    return;
  }
  p->over_n = 0;
  const int primed = now_ms - p->t_start_ms >= p->cfg.prime_ms;
  if (p->state != PUMP_RUN || !primed || !(i_a < p->cfg.i_dry_a)) {
    p->dry_active = 0;
    return;
  }
  if (!p->dry_active) {
    p->dry_active = 1;
    p->dry_since_ms = now_ms;
  } else if (now_ms - p->dry_since_ms >= p->cfg.dry_ms) {
    pump_trip(p, PUMP_TRIP_DRY);
  }
}

void pump_clear(pump_t *p) {
  if (p->state != PUMP_TRIP) return;
  p->state = PUMP_IDLE;
  p->trip_reason = PUMP_TRIP_NONE;
  p->d_req = 0.0f;
}

void pump_restore(pump_t *p, uint32_t trip_reason) {
  if (trip_reason != PUMP_TRIP_NONE) pump_trip(p, trip_reason);
}

// bits 31..16 LATCH_MAGIC, 8 the write mark, 6..4 PUMP_KEEP_*, 3..0 the trip reason
#define LATCH_MAGIC 0x504Cu  // "PL"
#define LATCH_MARK 0x100u
#define LATCH_KEEP ((uint32_t)(PUMP_KEEP_NO_FLOW | PUMP_KEEP_SELFTEST | PUMP_KEEP_RUNNING))

static uint32_t latch_record(uint32_t mark, uint32_t trip_reason, uint32_t keep) {
  return (LATCH_MAGIC << 16) | (mark & LATCH_MARK) | (keep & LATCH_KEEP) | (trip_reason & 0xFu);
}

uint32_t pump_latch_record(const pump_latch_t *l, uint32_t trip_reason, uint32_t keep) {
  return latch_record(l->failed ? ~l->stored : l->stored, trip_reason, keep);
}

uint32_t pump_latch_trip(uint32_t record) { return record & 0xFu; }

uint32_t pump_latch_keep(uint32_t record) { return record & LATCH_KEEP; }

const char *pump_latch_text(uint32_t record, char *out, uint32_t size) {
  const uint32_t trip = pump_latch_trip(record);
  const char *const part[3] = {trip ? pump_trip_text(trip) : "",
                               record & PUMP_KEEP_NO_FLOW ? "no-flow stop" : "",
                               record & PUMP_KEEP_SELFTEST ? "self-test fault" : ""};
  uint32_t n = 0;
  if (size) out[0] = '\0';
  for (int k = 0; k < 3; k++) {
    if (!part[k][0] || n >= size) continue;
    n += (uint32_t)snprintf(out + n, size - n, "%s%s", n ? ", " : "", part[k]);
  }
  return out;
}

uint32_t pump_latch_boot(uint32_t in_flash) {
  const uint32_t mark = ~in_flash & LATCH_MARK;
  const uint32_t keep = pump_latch_keep(in_flash);
  uint32_t trip = pump_latch_trip(in_flash);
  if (in_flash != latch_record(in_flash, trip, keep) || trip > PUMP_TRIP_RESET)
    return latch_record(mark, PUMP_TRIP_NO_RECORD, 0);
  if (trip == PUMP_TRIP_NONE && (keep & PUMP_KEEP_RUNNING)) trip = PUMP_TRIP_RESET;
  return latch_record(mark, trip, keep & ~(uint32_t)PUMP_KEEP_RUNNING);
}

uint32_t pump_latch_begin(pump_latch_t *l, uint32_t record, int ok, uint32_t now_ms) {
  l->started = 1;
  pump_latch_written(l, record, ok, now_ms);
  if (ok) return record;
  l->stored = ~record & LATCH_MARK;  // not a record, with the mark that is in the flash
  const uint32_t trip = pump_latch_trip(record);
  return latch_record(record, trip ? trip : (uint32_t)PUMP_TRIP_NO_RECORD, pump_latch_keep(record));
}

int pump_latch_due(const pump_latch_t *l, uint32_t record, uint32_t now_ms) {
  if (!l->started || record == l->stored) return 0;
  return !l->failed || now_ms - l->t_failed_ms >= PUMP_LATCH_RETRY_MS;
}

void pump_latch_written(pump_latch_t *l, uint32_t record, int ok, uint32_t now_ms) {
  l->failed = ok ? 0 : 1;
  if (ok) l->stored = record;
  else l->t_failed_ms = now_ms;
}

const char *pump_state_text(uint32_t state) {
  switch (state) {
    case PUMP_IDLE: return "off";
    case PUMP_RAMP: return "ramp";
    case PUMP_RUN: return "run";
    case PUMP_TRIP: return "trip";
    default: return "?";
  }
}

const char *pump_trip_text(uint32_t reason) {
  switch (reason) {
    case PUMP_TRIP_NONE: return "none";
    case PUMP_TRIP_OVERCURRENT: return "over-current";
    case PUMP_TRIP_DRY: return "dry run";
    case PUMP_TRIP_SENSOR: return "current sensor not readable";
    case PUMP_TRIP_NO_RECORD: return "no record from before the reset";
    case PUMP_TRIP_RESET: return "reset while the pump ran";
    default: return "?";
  }
}

uint32_t pump_sizeof(void) { return (uint32_t)sizeof(pump_t); }
uint32_t pump_cfg_sizeof(void) { return (uint32_t)sizeof(pump_cfg_t); }
uint32_t pump_latch_sizeof(void) { return (uint32_t)sizeof(pump_latch_t); }
