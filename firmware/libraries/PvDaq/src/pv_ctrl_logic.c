/* See pv_ctrl_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_ctrl_logic.h"
#include "pv_washout_logic.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static const char *const MODE_TEXT[CTRL_N_MODES] = {"off", "manual", "auto"};
static const char *const MODE_WORD[CTRL_N_MODES] = {"OFF", "MANUAL", "AUTO"};

const char *ctrl_mode_text(int mode) {
  return mode >= 0 && mode < CTRL_N_MODES ? MODE_TEXT[mode] : "?";
}

int ctrl_mode_parse(const char *s) {
  while (*s == ' ') s++;
  size_t n = strlen(s);
  while (n && s[n - 1] == ' ') n--;
  for (int m = 0; m < CTRL_N_MODES; m++)
    if (n == strlen(MODE_WORD[m]) && !strncmp(s, MODE_WORD[m], n)) return m;
  return -1;
}

const char *ctrl_mode_refusal(int mode, int enable_pump, int bucket_test) {
  if (mode == CTRL_OFF) return 0;
  if (mode != CTRL_MANUAL && mode != CTRL_AUTO) return "no such mode";
  if (!enable_pump) return "this build has no pump (ENABLE_PUMP 0)";
  if (mode == CTRL_AUTO && bucket_test)
    return "the bucket-test build has lowered pump protections: AUTO only in logger_pump";
  return 0;
}

int ctrl_boot_mode(int saved, int enable_pump, int bucket_test) {
  if (saved < 0 || saved >= CTRL_N_MODES) return CTRL_OFF;
  return ctrl_mode_refusal(saved, enable_pump, bucket_test) ? CTRL_OFF : saved;
}

int ctrl_manual_pump_allowed(int mode) { return mode == CTRL_MANUAL; }

/* ---- step 2: arms, block randomization, events ------------------------------------------- */

/* A 32-bit integer hash with good mixing ("lowbias32", C. Wellons, 2018). Not a random
 * source by itself: the seed is. control/design.py repeats it bit for bit on the PC. */
static uint32_t mix32(uint32_t x) {
  x ^= x >> 16;
  x *= 0x7feb352dU;
  x ^= x >> 15;
  x *= 0x846ca68bU;
  x ^= x >> 16;
  return x;
}

void ctrl_block_order(uint32_t seed, uint32_t block, int n, uint8_t *order) {
  uint32_t state = mix32(seed ^ mix32(block + 0x9E3779B9U));
  for (int k = 0; k < n; k++) order[k] = (uint8_t)k;
  for (int i = n - 1; i > 0; i--) {  /* Fisher-Yates. The modulo bias is below 8 / 2^32. */
    state = mix32(state + 0x9E3779B9U);
    const int j = (int)(state % (uint32_t)(i + 1));
    const uint8_t t = order[i];
    order[i] = order[j];
    order[j] = t;
  }
}

void ctrl_init(ctrl_t *C, const ctrl_cfg_t *cfg) {
  memset(C, 0, sizeof(*C));
  C->cfg = *cfg;
  C->s.magic = CTRL_SAVED_MAGIC;
  C->s.next_event_id = 1;
  C->ev.arm = -1;
}

int ctrl_set_arms(ctrl_t *C, const uint8_t *pct, int n, uint32_t seed) {
  if (C->active) return CTRL_ARMS_BUSY;
  if (n < 2 || n > CTRL_MAX_ARMS) return CTRL_ARMS_COUNT;
  for (int k = 0; k < n; k++) {
    if (pct[k] > 100) return CTRL_ARMS_RANGE;
    for (int j = 0; j < k; j++)
      if (pct[j] == pct[k]) return CTRL_ARMS_TWICE;
  }
  memset(C->s.arm_pct, 0, sizeof(C->s.arm_pct));
  memcpy(C->s.arm_pct, pct, (size_t)n);
  C->s.n_arms = (uint8_t)n;
  C->s.seed = seed;
  C->s.block = C->s.pos = 0;
  C->dirty = 1;
  return CTRL_ARMS_OK;
}

const char *ctrl_arms_error_text(int err) {
  switch (err) {
    case CTRL_ARMS_OK: return "ok";
    case CTRL_ARMS_COUNT: return "2 to 8 arms";
    case CTRL_ARMS_RANGE: return "each arm 0..100 %";
    case CTRL_ARMS_TWICE: return "an arm is listed twice";
    case CTRL_ARMS_BUSY: return "an event is running";
    default: return "?";
  }
}

int ctrl_load(ctrl_t *C, const void *blob, uint32_t n) {
  ctrl_saved_t s;
  if (n != sizeof(s)) return 0;
  memcpy(&s, blob, sizeof(s));
  if (s.magic != CTRL_SAVED_MAGIC || s.n_arms < 2 || s.n_arms > CTRL_MAX_ARMS ||
      s.pos >= s.n_arms || s.next_event_id == 0 || !(s.litres_day >= 0.0f) || isinf(s.litres_day))
    return 0;
  for (int k = 0; k < s.n_arms; k++) {
    if (s.arm_pct[k] > 100) return 0;
    for (int j = 0; j < k; j++)
      if (s.arm_pct[j] == s.arm_pct[k]) return 0;
  }
  C->s = s;
  if (s.open_event) {  /* the board restarted during this event */
    C->interrupted = s.open_event;
    C->cut = s.open;
    C->cut.end = CTRL_END_REBOOT;
    C->s.open_event = 0;
    memset(&C->s.open, 0, sizeof(C->s.open));
    C->dirty = 1;
  }
  return 1;
}

const char *ctrl_auto_refusal(const ctrl_t *C) {
  if (C->s.n_arms < 2) return "no arms set (ARMS)";
  if (!C->cfg.has_flow) return "AUTO needs the flow sensor (HAS_FLOW 1): litres and the no-flow stop";
  for (int k = 0; k < C->s.n_arms; k++)
    if (C->s.arm_pct[k] > 0 && C->s.arm_pct[k] < C->cfg.d_min * 100.0f - 1e-3f)
      return "an arm is below the pump's lowest running duty PUMP_D_MIN: change ARMS, or set "
             "PUMP_D_MIN from the bucket test";
  return 0;
}

int ctrl_next_arm(const ctrl_t *C) {
  uint8_t order[CTRL_MAX_ARMS];
  if (C->s.n_arms < 2) return -1;
  ctrl_block_order(C->s.seed, C->s.block, C->s.n_arms, order);
  return order[C->s.pos];
}

/* The record of an alarm as it arrived (no arm yet). */
static void record(ctrl_event_t *ev, const ctrl_in_t *in, uint32_t controlled) {
  memset(ev, 0, sizeof(*ev));
  ev->arm = -1;
  ev->start_ms = in->now_ms;
  ev->unix_s = in->have_time ? in->unix_s : 0;
  ev->score = in->score;
  ev->g = in->g;
  ev->bat_v = in->bat_v;
  ev->controlled = controlled;
}

static uint32_t spray_s_of(uint32_t spray_ms) { return (spray_ms + 999u) / 1000u; }

void ctrl_sync_day(ctrl_t *C, uint32_t unix_s) {
  const uint32_t day = unix_s / 86400u;
  if (day != C->s.day) {  /* a new UTC day: the caps start again */
    C->s.day = day;
    C->s.events_day = C->s.spray_ms_day = 0;
    C->s.litres_day = 0.0f;
    C->dirty = 1;
  }
}

float ctrl_litres_day(const ctrl_t *C, uint32_t unix_s, int have_time) {
  if (have_time && (unix_s / 86400u) != C->s.day) return 0.0f;
  return C->s.litres_day;
}

int ctrl_litre_cap_active(const ctrl_t *C) {
  return (C->cfg.pulses_per_l > 0.0f && C->cfg.max_l_day > 0.0f) ? 1 : 0;
}

void ctrl_reset_litres_day(ctrl_t *C) {
  C->s.litres_day = 0.0f;
  C->dirty = 1;
}

/* The first gate that fails, CTRL_SKIP_NONE if all hold. None of them looks at the arm. */
static uint32_t gate(ctrl_t *C, const ctrl_in_t *in, uint32_t planned_spray_ms) {
  if (C->active) return CTRL_SKIP_BUSY;
  if (!in->have_time) return CTRL_SKIP_NO_TIME;
  ctrl_sync_day(C, in->unix_s);
  if (C->cfg.enable_washout) {
    const washout_cfg_t wcfg = {C->cfg.washout_min_s, C->cfg.washout_max_s, C->cfg.lockout_s,
                                C->cfg.washout_dt_c, C->cfg.washout_u_eff};
    if (washout_is_locked(&wcfg, in->unix_s, C->s.last_spray_end_s, in->t_mod, in->ta, in->g))
      return CTRL_SKIP_LOCKOUT;
  } else {
    if (in->unix_s < C->s.lock_until_s) return CTRL_SKIP_LOCKOUT;
  }
  if (C->s.events_day >= C->cfg.max_events_day) return CTRL_SKIP_CAP_EVENTS;
  if ((uint64_t)C->s.spray_ms_day + planned_spray_ms > (uint64_t)C->cfg.max_spray_s_day * 1000u)
    return CTRL_SKIP_CAP_SPRAY;
  if (ctrl_litre_cap_active(C) && !(C->s.litres_day < C->cfg.max_l_day))
    return CTRL_SKIP_CAP_LITRES;
  if (!(in->g >= C->cfg.g_min)) return CTRL_SKIP_G_LOW;          /* NaN fails too */
  if (!(in->bat_v >= C->cfg.bat_min_v)) return CTRL_SKIP_BAT_LOW;
  if (in->pump_fault) return CTRL_SKIP_PUMP_FAULT;
  if (C->cfg.has_flow && (!in->flow_ok || C->flow_fault)) return CTRL_SKIP_FLOW;
  if (in->tank_low) return CTRL_SKIP_TANK_LOW;
  return CTRL_SKIP_NONE;
}

static void start_running(ctrl_t *C, const ctrl_in_t *in, uint32_t duration_ms, ctrl_event_t *ev) {
  ctrl_event_t *e = &C->ev;
  C->s.open_event = e->id;
  C->s.open = *e;
  const uint32_t end_s = in->unix_s + spray_s_of(duration_ms);
  C->s.last_spray_end_s = end_s;
  C->s.lock_until_s = end_s + C->cfg.lockout_s;
  C->s.events_day++;
  if (e->pct > 0) C->s.spray_ms_day += duration_ms;
  C->dirty = 1;
  C->active = 1;
  C->active_spray_ms = duration_ms;
  C->last_ms = in->now_ms;
  C->flow_start = C->flow_last = in->flow_pulses;
  C->still_ms = 0;
  C->energy_j = 0.0;
  C->curr_as = 0.0;
  C->energy_n = 0;
  C->curr_ms = 0;
  C->curr_n = 0;
  C->duty = (float)e->pct / 100.0f;
  *ev = *e;
}

int ctrl_alarm(ctrl_t *C, int mode, const ctrl_in_t *in, ctrl_event_t *ev) {
  if (mode != CTRL_AUTO || ctrl_auto_refusal(C)) return CTRL_IGNORED;
  /* the marker tag belongs to this alarm, started or skipped, if it is recent enough */
  const uint32_t controlled = C->mark_pending && in->now_ms - C->mark_ms <= C->cfg.mark_valid_ms;
  C->mark_pending = 0;
  const uint32_t why = gate(C, in, C->cfg.spray_ms);
  if (why != CTRL_SKIP_NONE) {
    record(ev, in, controlled);
    ev->skip = why;
    return CTRL_SKIPPED;
  }
  ctrl_event_t *e = &C->ev;
  record(e, in, controlled);
  e->arm = ctrl_next_arm(C);
  e->pct = C->s.arm_pct[e->arm];
  e->block = C->s.block;
  e->pos = C->s.pos;
  e->seed = C->s.seed;
  e->id = C->s.next_event_id++;
  /* the arm is used up now, before the pump runs: saved by the caller (dirty). The lockout
   * and the caps are booked now too, so a reboot during the event cannot lift them. */
  if (++C->s.pos >= C->s.n_arms) {
    C->s.pos = 0;
    C->s.block++;
  }
  start_running(C, in, C->cfg.spray_ms, ev);
  return CTRL_STARTED;
}

int ctrl_scheduled(ctrl_t *C, int mode, const ctrl_in_t *in, uint8_t duty_pct,
                   uint32_t duration_ms, ctrl_event_t *ev) {
  if (mode != CTRL_AUTO || ctrl_auto_refusal(C)) return CTRL_IGNORED;
  if (duration_ms == 0u || duty_pct > 100u) return CTRL_IGNORED;
  if (duty_pct > 0u && (float)duty_pct < C->cfg.d_min * 100.0f - 1e-3f) return CTRL_IGNORED;
  const uint32_t why = gate(C, in, duration_ms);
  if (why != CTRL_SKIP_NONE) {
    record(ev, in, CTRL_ORIGIN_SCHEDULED);
    ev->skip = why;
    return CTRL_SKIPPED;
  }
  ctrl_event_t *e = &C->ev;
  record(e, in, CTRL_ORIGIN_SCHEDULED);
  e->arm = -1;
  for (int k = 0; k < C->s.n_arms; k++) {
    if (C->s.arm_pct[k] == duty_pct) {
      e->arm = k;
      break;
    }
  }
  e->pct = duty_pct;
  e->block = C->s.block;
  e->pos = C->s.pos;
  e->seed = C->s.seed;
  e->id = C->s.next_event_id++;
  start_running(C, in, duration_ms, ev);
  return CTRL_STARTED;
}

static void finish(ctrl_t *C, uint32_t why, ctrl_event_t *done) {
  C->ev.end = why;
  C->ev.pump_j = C->energy_n ? (float)C->energy_j : (C->ev.pct ? NAN : 0.0f);
  C->ev.pump_wh = C->energy_n ? (float)(C->energy_j / 3600.0) : (C->ev.pct ? NAN : 0.0f);
  C->ev.mean_pump_i =
      C->curr_ms > 0u ? (float)(C->curr_as / ((double)C->curr_ms / 1000.0))
                      : (C->ev.pct ? NAN : 0.0f);
  C->active = 0;
  C->duty = 0.0f;
  C->s.open_event = 0;
  memset(&C->s.open, 0, sizeof(C->s.open));
  if (C->ev.pct > 0 && C->s.spray_ms_day >= C->active_spray_ms)  /* planned -> what ran */
    C->s.spray_ms_day = C->s.spray_ms_day - C->active_spray_ms + C->ev.sprayed_ms;
  if (C->cfg.pulses_per_l > 0.0f && C->ev.flow_pulses > 0u)
    C->s.litres_day += (float)((double)C->ev.flow_pulses / (double)C->cfg.pulses_per_l);
  C->dirty = 1;
  *done = C->ev;
}

int ctrl_service(ctrl_t *C, const ctrl_tick_t *t, ctrl_event_t *done) {
  if (!C->active) return 0;
  const uint32_t dt = t->now_ms - C->last_ms;  /* wrap-around safe */
  if (t->pump_on) {
    C->ev.sprayed_ms += dt;
    /* Prefer integrating INA226 bus_V * current_A directly; fall back to pump_w if V/I absent. */
    const int have_vi = !isnan(t->pump_v) && !isnan(t->pump_i) &&
                        (t->pump_v != 0.0f || t->pump_i != 0.0f || isnan(t->pump_w) ||
                         t->pump_w == 0.0f);
    double p_w = NAN;
    if (have_vi) {
      p_w = (double)t->pump_v * (double)t->pump_i;
    } else if (!isnan(t->pump_w)) {
      p_w = (double)t->pump_w;
    }
    if (!isnan(p_w)) {
      C->energy_j += p_w * dt / 1000.0;
      C->energy_n++;
    }
    if (!isnan(t->pump_i) && (have_vi || t->pump_i != 0.0f)) {
      C->curr_as += (double)t->pump_i * dt / 1000.0;
      C->curr_ms += dt;
      C->curr_n++;
    }
  }
  C->ev.flow_pulses = t->flow_pulses - C->flow_start;  /* wrap-around safe */
  if (t->flow_pulses != C->flow_last) C->still_ms = 0;
  else if (t->pump_on) C->still_ms += dt;
  C->flow_last = t->flow_pulses;
  C->last_ms = t->now_ms;
  if (C->ev.pct > 0 && t->pump_fault) {
    finish(C, CTRL_END_PUMP_FAULT, done);
    return 1;
  }
  if (C->ev.pct > 0 && t->tank_low) {
    finish(C, CTRL_END_TANK_LOW, done);
    return 1;
  }
  if (C->ev.pct > 0 && C->cfg.has_flow &&
      (C->still_ms >= C->cfg.flow_check_ms ||   /* from the start, or the water ran out */
       (t->now_ms - C->ev.start_ms >= C->cfg.flow_check_ms && C->ev.sprayed_ms == 0 &&
        t->flow_pulses == C->flow_start))) {
    C->flow_fault = 1;  /* latched: no new event until PUMP RESET */
    finish(C, CTRL_END_NO_FLOW, done);
    return 1;
  }
  if (t->now_ms - C->ev.start_ms < C->active_spray_ms) return 0;
  finish(C, CTRL_END_DONE, done);
  return 1;
}

void ctrl_mark(ctrl_t *C, uint32_t now_ms) {
  C->mark_pending = 1;
  C->mark_ms = now_ms;
}

void ctrl_clear_fault(ctrl_t *C) { C->flow_fault = 0; }

void ctrl_restore_fault(ctrl_t *C, int no_flow) { C->flow_fault = no_flow ? 1 : 0; }

int ctrl_abort(ctrl_t *C, uint32_t now_ms, uint32_t why, ctrl_event_t *done) {
  if (!C->active) return 0;
  (void)now_ms;
  finish(C, why, done);
  return 1;
}

const char *ctrl_end_text(uint32_t why) {
  static const char *const T[CTRL_END_N] = {"", "done", "mode_change", "operator_stop",
                                            "reboot", "pump_fault", "no_flow", "tank_low"};
  return why < CTRL_END_N ? T[why] : "?";
}

const char *ctrl_skip_text(uint32_t why) {
  static const char *const T[CTRL_SKIP_N] = {"", "busy", "no_time", "lockout", "cap_events",
                                             "cap_spray", "g_low", "bat_low", "pump_fault",
                                             "flow", "cap_litres", "tank_low"};
  return why < CTRL_SKIP_N ? T[why] : "?";
}

/* ---- step 4: the events file -------------------------------------------------------------- */

static const char EVENTS_HEADER[] =
    "event_id,date,time,uptime_ms,origin,arm,duty_pct,block,pos,seed,score,G,bat_V,load_mode,"
    "sprayed_s,flow_pulses,litres,pump_Wh,end,skip,pump_J,mean_pump_I";

const char *ctrl_events_header(void) { return EVENTS_HEADER; }

typedef struct {
  char *out;
  int size, n, overflow;
} line_t;

static void add(line_t *L, const char *text) {
  const int len = (int)strlen(text);
  if (L->n + len >= L->size) {
    L->overflow = 1;
    return;
  }
  memcpy(L->out + L->n, text, (size_t)len + 1);
  L->n += len;
}

static void add_u(line_t *L, int show, uint32_t v) {
  char b[16] = ",";
  if (show) snprintf(b, sizeof(b), ",%lu", (unsigned long)v);
  add(L, b);
}

static void add_f(line_t *L, double v, int decimals) {
  char b[40] = ",";
  if (!isnan(v)) snprintf(b, sizeof(b), ",%.*f", decimals, v);
  add(L, b);
}

int ctrl_event_line(const ctrl_event_t *e, const char *utc, const char *load_mode,
                    float pulses_per_l, char *out, int size) {
  line_t L = {out, size, 0, 0};
  char b[24];
  if (size < 2) return 0;
  out[0] = 0;
  const int ev = e->id != 0;                        /* an event, not a skipped alarm */
  const int known = ev && e->end != CTRL_END_REBOOT; /* its spray figures are known */
  if (ev) {
    snprintf(b, sizeof(b), "%lu", (unsigned long)e->id);
    add(&L, b);
  }
  add(&L, ",");
  add(&L, utc && utc[0] ? utc : ",");
  add_u(&L, 1, e->start_ms);
  add(&L, e->controlled == CTRL_ORIGIN_SCHEDULED ? ",scheduled"
          : e->controlled == CTRL_ORIGIN_CONTROLLED ? ",controlled"
          : ",natural");
  add_u(&L, ev && e->arm >= 0, (uint32_t)e->arm);
  add_u(&L, ev, e->pct);
  add_u(&L, ev, e->block);
  add_u(&L, ev, e->pos);
  add_u(&L, ev, e->seed);
  add_f(&L, e->score, 4);
  add_f(&L, e->g, 0);
  add_f(&L, e->bat_v, 3);
  add(&L, ",");
  add(&L, load_mode ? load_mode : "");
  add_f(&L, known ? e->sprayed_ms / 1000.0 : NAN, 1);
  add_u(&L, known, e->flow_pulses);
  add_f(&L, known && pulses_per_l > 0.0f ? e->flow_pulses / (double)pulses_per_l : NAN, 3);
  add_f(&L, known ? e->pump_wh : NAN, 4);
  add(&L, ",");
  add(&L, ev ? ctrl_end_text(e->end) : "");
  add(&L, ",");
  add(&L, ev ? "" : ctrl_skip_text(e->skip));
  add_f(&L, known ? e->pump_j : NAN, 1);
  add_f(&L, known ? e->mean_pump_i : NAN, 3);
  return L.overflow ? 0 : L.n;
}

uint32_t ctrl_sizeof(void) { return (uint32_t)sizeof(ctrl_t); }
uint32_t ctrl_saved_sizeof(void) { return (uint32_t)sizeof(ctrl_saved_t); }
uint32_t ctrl_event_sizeof(void) { return (uint32_t)sizeof(ctrl_event_t); }
