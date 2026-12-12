/* Pure-C logic for Part 8 (Wi-Fi, OTA safety gate, Telegram message queue/formatters, and
 * read-only status web page). Plain C99, no Arduino, no heap: compiled into the logger and
 * tested on the PC (tests/test_wifi_logic.py).
 */
#ifndef PV_WIFI_LOGIC_H
#define PV_WIFI_LOGIC_H

#include <stdint.h>
#include "pv_ctrl_logic.h"

#ifdef __cplusplus
extern "C" {
#endif

#define TG_QUEUE_CAP 12
#define TG_MSG_MAX 256

typedef struct {
  uint32_t head;
  uint32_t count;
  uint32_t dropped;
  char msgs[TG_QUEUE_CAP][TG_MSG_MAX];
} tg_queue_t;

typedef struct {
  float t_mod_c;             /* mean(T1..T5), NaN = missing */
  float irradiance_wm2;      /* PYR20, NaN = missing */
  float bat_v;               /* battery V, NaN = missing */
  uint32_t last_alarm_unix_s;/* UTC of last alarm (0 = none) */
  int32_t last_alarm_bits;   /* alarm bitmask of last alarm */
  int32_t tank_low;          /* -1 = disabled/unknown, 0 = OK, 1 = LOW */
  int32_t ctrl_mode;         /* CTRL_OFF / CTRL_MANUAL / CTRL_AUTO */
  uint32_t events_day;       /* today's control events */
  uint32_t spray_s_day;      /* today's spray seconds */
  float litres_day;          /* today's integrated litres */
  uint32_t probe_flag;       /* Part 5 probe cross-check bitmask */
  uint32_t uptime_s;         /* millis() / 1000 */
  int32_t ota_enabled;       /* 1 iff OTA currently active (CTRL OFF only) */
} wifi_status_t;

/* OTA safety gate: 1 ONLY when ctrl_mode == CTRL_OFF, pump is OFF, and ota_pass is non-empty;
 * 0 otherwise (empty/NULL password disables OTA to prevent unauthenticated LAN flashing). */
int wifi_ota_password_ok(const char *ota_pass);
int wifi_ota_allowed(int ctrl_mode, int pump_active, const char *ota_pass);

/* Fixed-size Telegram outbound message ring queue (drops oldest if full, never blocks). */
void tg_queue_init(tg_queue_t *Q);
int tg_queue_push(tg_queue_t *Q, const char *msg);
int tg_queue_pop(tg_queue_t *Q, char *out, int size);

/* Telegram message formatters (return length written, 0 on error/truncation). */
int tg_fmt_event(const ctrl_event_t *e, const char *utc, float pulses_per_l, char *out, int size);
int tg_fmt_skip(const ctrl_event_t *e, const char *utc, char *out, int size);
int tg_fmt_fault(const char *kind, const char *detail, const char *utc, char *out, int size);
int tg_fmt_summary(const char *date_utc, uint32_t events_day, uint32_t spray_s_day,
                   float litres_day, float energy_j_day, uint32_t skips_day,
                   int tank_low, int has_float, char *out, int size);

/* Sunset daily summary trigger: returns 1 once per UTC day at/after sunset_utc_min. */
int wifi_sunset_due(uint32_t *last_day, int have_time, uint32_t unix_s, uint32_t sunset_utc_min);

/* JSON string escaper for Telegram API body (never writes unescaped quotes/backslashes/newlines). */
int wifi_json_escape(const char *in, char *out, int size);

/* Read-only HTML status page (no forms, no buttons, no pump controls). */
int wifi_render_status_html(const wifi_status_t *st, char *out, int size);

uint32_t tg_queue_sizeof(void);
uint32_t wifi_status_sizeof(void);

#ifdef __cplusplus
}
#endif
#endif
