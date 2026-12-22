/* The control loop's "decide" step: NASIM alarm -> spray decision. PROPOSAL, pending the
 * supervisor's OK (docs/STATUS.md): everything is OFF by default. Plain C99, no Arduino:
 * the same file is compiled into the logger and, on the PC, into tests/test_ctrl_logic.py
 * and the twin simulation (control/sim.py).
 *
 * MODES (serial command CTRL <mode>, kept in NVS, an event per change and per boot, the
 * mode in the ctrl_mode column of every row):
 *   OFF     (default) the pump never runs: PUMP <percent> is refused, nothing decides
 *   MANUAL  only the typed PUMP commands drive the pump (the bucket test)
 *   AUTO    the controller decides (later steps); typed PUMP <percent> is refused
 * Which modes a build can run (ctrl_mode_refusal):
 *   ENABLE_PUMP 0 (the normal logger as flashed): OFF only; the pump stays off
 *   ENABLE_PUMP 1:                                OFF, MANUAL, AUTO
 *   BUCKET_TEST 1 (bench only, lowered pump protections): OFF, MANUAL; never AUTO
 * Every change of mode stops the pump: the new mode starts from a pump at rest.
 *
 * ARMS (the experiment design, step 2): a list of pump duties in percent, default
 * {0, 30, 50, 70, 100} (pv_config.h CTRL_ARMS); arm 0 = no spray, an event all the same
 * (logged, the pump never runs). BLOCK RANDOMIZATION: block b holds every arm once, in the
 * order ctrl_block_order(seed, b) - a pure function of the seed and the block number, so the
 * whole sequence can be recomputed from the logged seed (control/design.py does it on the
 * PC). After n_arms events every arm has been used exactly once more: the arms stay
 * balanced at the end of every block, and differ by at most one inside a block.
 * Saved in NVS (ctrl_saved_t, one blob): arms, seed, block, position, next event id and
 * the event in progress. An arm is USED UP when its event starts (the position is saved
 * before the pump runs): a reboot neither repeats nor skips an arm, and the event it cut
 * short is reported once at the next boot (ctrl_load: `interrupted`).
 *
 * AN EVENT (mode AUTO only): a NASIM alarm -> ctrl_alarm() takes the next arm and asks for
 * its duty for spray_ms (pv_config.h CTRL_SPRAY_S, 60 s [ASSUMPTION]); the pump driver's
 * own soft start does the ramp. ctrl_service() ends it after spray_ms; ctrl_abort() ends
 * it early (mode change, an operator's PUMP OFF). The caller writes the duty it is told
 * (C->duty) to the pump and saves C->s to NVS whenever C->dirty is set.
 *
 * GATES AND SAFETY (step 3). An alarm starts an event only if ALL of these hold; else it is
 * skipped with the first reason that failed, logged, and uses no arm:
 *   busy        no event is running
 *   time        the RTC time is valid (lockout and daily caps need it)
 *   lockout     lockout_s have passed since the end of the last event's planned spray. The
 *               module re-heats after its own cooling: that is not a new spike.
 *   caps        fewer than max_events_day events today, and today's spray seconds plus one
 *               more event's spray_ms stay within max_spray_s_day (UTC day: Makkah's
 *               daylight, 06-18 local = 03-15 UTC, lies inside one UTC date)
 *   irradiance  g >= g_min
 *   battery     bat_v >= bat_min_v (NaN = not known = no)
 *   pump        not tripped (the pump protection's latch, pv_pump_logic.c)
 *   flow        flow sensor readable and no no-flow stop since the last PUMP RESET (a reset of
 *               the board does not count: the stop is kept in flash)
 * The gates are checked BEFORE the arm is drawn and never look at it: arm 0 events pass the
 * same gates, count in the caps and start a lockout like every other arm, so skipping can
 * not favour one arm. During an event: a pump trip ends it (pump fault); no flow pulse during
 * flow_check_ms of spraying, at the start or later (the water ran out), ends it (no flow, latched until PUMP RESET). The pump's own
 * protections always win: the controller never clears a trip, and the pump driver ignores
 * a request while tripped and clamps every duty.
 * MARKER: a button press in AUTO tags the next alarm (started or skipped) as a CONTROLLED
 * spike (shade cloth), if it comes within mark_valid_ms; otherwise the event is NATURAL.
 */
#ifndef PV_CTRL_LOGIC_H
#define PV_CTRL_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { CTRL_OFF = 0, CTRL_MANUAL = 1, CTRL_AUTO = 2, CTRL_N_MODES = 3 };

/* "off" / "manual" / "auto" (the ctrl_mode column), "?" for anything else. */
const char *ctrl_mode_text(int mode);
/* "OFF" / "MANUAL" / "AUTO" (upper case, as the command reader passes it) -> mode;
 * -1 for anything else. Leading and trailing spaces are ignored. */
int ctrl_mode_parse(const char *s);
/* NULL if this build may run `mode`, else the reason, for the Serial reply and the event. */
const char *ctrl_mode_refusal(int mode, int enable_pump, int bucket_test);
/* The mode a boot starts in: the saved one if this build may run it, else OFF. A saved
 * value that is no mode at all (NVS empty or damaged) is OFF too. */
int ctrl_boot_mode(int saved, int enable_pump, int bucket_test);
/* May a typed PUMP <percent> (a duty above 0) run the pump in this mode? Only in MANUAL.
 * PUMP OFF, PUMP RESET and PUMP (print) are accepted in every mode. */
int ctrl_manual_pump_allowed(int mode);

#define CTRL_MAX_ARMS 8
#define CTRL_SAVED_MAGIC 0x43544C37u   /* "CTL7": layout of ctrl_saved_t (last_spray_end_s added); another value = reset */

/* Origin of a control event (stored in ctrl_event_t.controlled). */
enum { CTRL_ORIGIN_NATURAL = 0, CTRL_ORIGIN_CONTROLLED = 1, CTRL_ORIGIN_SCHEDULED = 2 };

/* One event: filled at the start, completed at the end. */
typedef struct {
  uint32_t id;                 /* 0 = no event (a skipped alarm) */
  int32_t arm;                 /* index into arm_pct; -1 = none */
  uint32_t pct;                /* duty, percent */
  uint32_t block, pos;         /* where in the randomization: block, position in it */
  uint32_t seed;
  uint32_t start_ms;
  uint32_t unix_s;             /* UTC of the trigger (0 = no time) */
  float score;                 /* NASIM probability at the trigger */
  float g, bat_v;              /* irradiance and battery voltage at the trigger */
  uint32_t controlled;         /* 1 = tagged by the marker: a controlled spike (shade cloth) */
  uint32_t sprayed_ms;         /* time the pump ran (duty > 0) during the event */
  uint32_t flow_pulses;        /* flow pulses counted during the event */
  float pump_wh;               /* pump energy during the event, Wh (its INA226; NaN = none) */
  float pump_j;                /* pump energy during the event, J (bus V x I; NaN = none) */
  float mean_pump_i;           /* time-weighted mean pump current during the event, A (NaN = none) */
  uint32_t end;                /* CTRL_END_* */
  uint32_t skip;               /* CTRL_SKIP_* (a skipped alarm) */
} ctrl_event_t;

/* Kept in NVS (one blob). Changed only through the functions below; C->dirty says when. */
typedef struct {
  uint32_t magic;
  uint32_t seed;               /* the randomization's seed (logged at every event) */
  uint32_t block, pos;         /* the next arm: ctrl_block_order(seed, block)[pos] */
  uint32_t next_event_id;      /* 1, 2, ... */
  uint32_t open_event;         /* event started and not yet ended (0 = none) */
  uint32_t lock_until_s;       /* UTC: no new event before this (fixed lockout) */
  uint32_t last_spray_end_s;   /* UTC: planned end of last event's spray (for washout lockout) */
  uint32_t day;                /* UTC day number (unix_s / 86400) of the daily counters */
  uint32_t events_day;         /* events started that day (every arm) */
  uint32_t spray_ms_day;       /* spray time that day: planned at the start, corrected at the end */
  float litres_day;            /* litres sprayed that UTC day (0 while uncalibrated) */
  uint8_t n_arms;
  uint8_t arm_pct[CTRL_MAX_ARMS];   /* duty of each arm, percent; 0 = no spray */
  uint8_t pad[3];
  ctrl_event_t open;           /* the open event as it started: its line after a reboot */
} ctrl_saved_t;

typedef struct {
  uint32_t spray_ms;           /* length of an event (pv_config.h CTRL_SPRAY_S) */
  float d_min;                 /* the pump's lowest running duty (PUMP_D_MIN), 0..1 */
  uint32_t has_flow;           /* the flow sensor is fitted (HAS_FLOW): AUTO needs it */
  uint32_t lockout_s;          /* CTRL_LOCKOUT_MIN * 60 */
  float g_min;                 /* W/m2 */
  float bat_min_v;             /* V */
  uint32_t max_events_day;
  uint32_t max_spray_s_day;
  float max_l_day;             /* daily litre cap (L); <= 0 disables litre cap */
  float pulses_per_l;          /* FLOW_PULSES_PER_L; <= 0 = uncalibrated (litre cap inactive) */
  uint32_t flow_check_ms;      /* spraying this long without a new flow pulse = no flow */
  uint32_t mark_valid_ms;      /* a marker press tags an alarm this long after it */
  uint32_t enable_washout;     /* 1 = return-to-trend lockout (Part 6); 0 = fixed lockout_s */
  uint32_t washout_min_s;      /* hard floor before next spray (s) */
  uint32_t washout_max_s;      /* hard ceiling if module never recovers (s) */
  float washout_dt_c;          /* degC tolerance to expected T_exp */
  float washout_u_eff;         /* Faiman U_eff, W/(m2 K) */
} ctrl_cfg_t;

/* What the controller is told at an alarm (one 10 s row). */
typedef struct {
  uint32_t now_ms;
  uint32_t unix_s;             /* UTC, valid only if have_time */
  int32_t have_time;
  float score;                 /* NASIM probability */
  float g;                     /* irradiance, W/m2 */
  float bat_v;                 /* battery voltage, V; NaN = no reading */
  float t_mod;                 /* mean(T1..T5), degC; NaN = missing (used when enable_washout) */
  float ta;                    /* ambient T, degC; NaN = missing (used when enable_washout) */
  int32_t pump_fault;          /* the pump is tripped, or its PWM could not start */
  int32_t flow_ok;             /* the flow sensor answers */
  uint32_t flow_pulses;        /* flow pulses since boot (a running count) */
  int32_t tank_low;            /* 1 = float switch says tank is low (HAS_FLOAT 1) */
} ctrl_in_t;

/* What the controller is told on every loop pass. */
typedef struct {
  uint32_t now_ms;
  int32_t pump_on;             /* the pump's duty is above 0 now */
  int32_t pump_fault;          /* the pump is tripped */
  uint32_t flow_pulses;        /* flow pulses since boot (a running count) */
  float pump_w;                /* fallback W if pump_v or pump_i is NaN */
  float pump_v;                /* INA226 bus voltage, V; NaN = none yet */
  float pump_i;                /* INA226 current, A; NaN = none yet */
  int32_t tank_low;            /* 1 = float switch says tank is low (HAS_FLOAT 1) */
} ctrl_tick_t;

/* Why an event ended. */
enum { CTRL_END_NONE = 0, CTRL_END_DONE = 1, CTRL_END_MODE = 2, CTRL_END_OPERATOR = 3,
       CTRL_END_REBOOT = 4, CTRL_END_PUMP_FAULT = 5, CTRL_END_NO_FLOW = 6,
       CTRL_END_TANK_LOW = 7, CTRL_END_N = 8 };
/* What ctrl_alarm() did with an alarm. */
enum { CTRL_IGNORED = 0, CTRL_STARTED = 1, CTRL_SKIPPED = 2 };
/* Why an alarm was skipped (CTRL_SKIPPED). */
enum { CTRL_SKIP_NONE = 0, CTRL_SKIP_BUSY = 1, CTRL_SKIP_NO_TIME = 2, CTRL_SKIP_LOCKOUT = 3,
       CTRL_SKIP_CAP_EVENTS = 4, CTRL_SKIP_CAP_SPRAY = 5, CTRL_SKIP_G_LOW = 6,
       CTRL_SKIP_BAT_LOW = 7, CTRL_SKIP_PUMP_FAULT = 8, CTRL_SKIP_FLOW = 9,
       CTRL_SKIP_CAP_LITRES = 10, CTRL_SKIP_TANK_LOW = 11, CTRL_SKIP_N = 12 };


typedef struct {
  ctrl_cfg_t cfg;
  ctrl_saved_t s;
  uint32_t dirty;              /* s changed: save it */
  uint32_t interrupted;        /* event id cut short by a reboot (from ctrl_load), 0 = none */
  ctrl_event_t cut;            /* that event as it started, end = CTRL_END_REBOOT */
  uint32_t active;             /* an event is running */
  uint32_t active_spray_ms;    /* planned duration of the running event */
  float duty;                  /* the duty the pump is asked for now, 0..1 */
  uint32_t last_ms;            /* last ctrl_service() */
  uint32_t flow_fault;         /* a no-flow stop happened; cleared by ctrl_clear_fault */
  uint32_t flow_start;         /* flow pulses (running count) at the event start */
  uint32_t flow_last;          /* ... at the last tick */
  uint32_t still_ms;           /* the pump has run this long without a new pulse */
  uint32_t mark_pending;       /* a marker press waits for the next alarm */
  uint32_t mark_ms;
  double energy_j;             /* pump energy of the running event, J (integral of V*I dt) */
  double curr_as;              /* pump charge of the running event, A*s (integral of I dt) */
  uint32_t energy_n;           /* power readings that went into energy_j */
  uint32_t curr_ms;            /* milliseconds with valid current readings (pump_on) */
  uint32_t curr_n;             /* current readings that went into curr_as */
  ctrl_event_t ev;             /* the running event */
} ctrl_t;

void ctrl_init(ctrl_t *C, const ctrl_cfg_t *cfg);
/* A new design: these arms, this seed, block 0, position 0. The event ids go on. Returns 0,
 * or an error (CTRL_ARMS_*; ctrl_arms_error_text) and changes nothing. Refused while an
 * event runs. */
enum { CTRL_ARMS_OK = 0, CTRL_ARMS_COUNT = 1, CTRL_ARMS_RANGE = 2, CTRL_ARMS_TWICE = 3,
       CTRL_ARMS_BUSY = 4 };
int ctrl_set_arms(ctrl_t *C, const uint8_t *pct, int n, uint32_t seed);
const char *ctrl_arms_error_text(int err);
/* The saved blob from NVS: 1 = taken. 0 = wrong size or layout (keep the design set by
 * ctrl_set_arms). An event that was open when it was saved becomes C->interrupted. */
int ctrl_load(ctrl_t *C, const void *blob, uint32_t n);
/* NULL if AUTO may run with these arms, else why not: every arm above 0 must reach the
 * pump's lowest running duty (below it the pump driver would not run it at all), and the
 * flow sensor must be fitted (litres and the no-flow stop). */
const char *ctrl_auto_refusal(const ctrl_t *C);
/* The order of block `block`: a permutation of 0..n-1 written to order[]. */
void ctrl_block_order(uint32_t seed, uint32_t block, int n, uint8_t *order);
/* Index of the arm the next event gets. */
int ctrl_next_arm(const ctrl_t *C);
/* A NASIM alarm in AUTO: CTRL_STARTED (the next arm, *ev filled, C->duty set),
 * CTRL_SKIPPED (*ev->skip says why, no arm used) or CTRL_IGNORED (not AUTO). */
int ctrl_alarm(ctrl_t *C, int mode, const ctrl_in_t *in, ctrl_event_t *ev);
/* A scheduled spray block (/schedule.csv, ENABLE_BLOCKS 1) in AUTO: passes the exact same
 * gates and protections, logs with origin = "scheduled", and does not advance block/pos. */
int ctrl_scheduled(ctrl_t *C, int mode, const ctrl_in_t *in, uint8_t duty_pct,
                   uint32_t duration_ms, ctrl_event_t *ev);
/* Every loop pass. Returns 1 when the running event ended (done = the finished record:
 * time up, pump fault, no flow); C->duty is then 0. */
int ctrl_service(ctrl_t *C, const ctrl_tick_t *t, ctrl_event_t *done);
/* A marker press in AUTO: the next alarm is a controlled spike. */
void ctrl_mark(ctrl_t *C, uint32_t now_ms);
/* PUMP RESET: a person looked at the pump; the no-flow latch is cleared too. */
void ctrl_clear_fault(ctrl_t *C);
/* At boot, after ctrl_init: the no-flow latch as it was before the reset (kept with the pump's
 * trip, pv_pump_logic.h pump_latch_*). */
void ctrl_restore_fault(ctrl_t *C, int no_flow);
/* Water guard helpers: UTC day rollover check, today's litres (0 on a new UTC day),
 * litre-cap active flag (1 iff pulses_per_l > 0 and max_l_day > 0), and tank refill reset. */
void ctrl_sync_day(ctrl_t *C, uint32_t unix_s);
float ctrl_litres_day(const ctrl_t *C, uint32_t unix_s, int have_time);
int ctrl_litre_cap_active(const ctrl_t *C);
void ctrl_reset_litres_day(ctrl_t *C);
/* Ends the running event now with `why` (CTRL_END_*): 1 and the record, 0 if none ran. */
int ctrl_abort(ctrl_t *C, uint32_t now_ms, uint32_t why, ctrl_event_t *done);
/* Codes, as written in the events file: done, mode_change, operator_stop, reboot,
 * pump_fault, no_flow / busy, no_time, lockout, cap_events, cap_spray, g_low, bat_low,
 * pump_fault, flow. */
const char *ctrl_end_text(uint32_t why);
const char *ctrl_skip_text(uint32_t why);

/* THE EVENTS FILE (/ctrl_events.csv, step 4): one line per event at its end, one per skipped
 * alarm, one at boot for an event a reboot cut short (end = reboot; sprayed_s, flow_pulses,
 * litres and pump_Wh empty: not known). Empty field = not applicable or not known. */
#define CTRL_EVENTS_PATH "/ctrl_events.csv"
const char *ctrl_events_header(void);
/* utc: "YYYY-MM-DD,HH:MM:SS" of e->unix_s (pvlog_utc_text), or NULL / "" = no time.
 * load_mode: the row's load_mode text. pulses_per_l: FLOW_PULSES_PER_L (0 = litres empty).
 * Returns the length, 0 if out is too small (no line end is written). */
int ctrl_event_line(const ctrl_event_t *e, const char *utc, const char *load_mode,
                    float pulses_per_l, char *out, int size);
uint32_t ctrl_sizeof(void);          /* for the PC mirrors */
uint32_t ctrl_saved_sizeof(void);
uint32_t ctrl_event_sizeof(void);

#ifdef __cplusplus
}
#endif
#endif
