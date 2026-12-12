/* See pv_wifi_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_wifi_logic.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static void fmt_utc_s(uint32_t unix_s, char *out, size_t size) {
  /* Civil date from Unix days (Howard Hinnant), UTC HH:MM:SS. */
  const uint32_t tod = unix_s % 86400u;
  int64_t z = (int64_t)(unix_s / 86400u) + 719468;
  const int64_t era = (z >= 0 ? z : z - 146096) / 146097;
  const unsigned doe = (unsigned)(z - era * 146097);
  const unsigned yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
  const int y = (int)yoe + (int)(era * 400);
  const unsigned doy = doe - (365u * yoe + yoe / 4u - yoe / 100u);
  const unsigned mp = (5u * doy + 2u) / 153u;
  const unsigned d = doy - (153u * mp + 2u) / 5u + 1u;
  const unsigned m = mp < 10u ? mp + 3u : mp - 9u;
  const int yr = y + (m <= 2u ? 1 : 0);
  snprintf(out, size, "%04d-%02u-%02u %02u:%02u:%02u", yr, m, d,
           (unsigned)(tod / 3600u), (unsigned)((tod % 3600u) / 60u), (unsigned)(tod % 60u));
}

int wifi_ota_password_ok(const char *ota_pass) {
  return (ota_pass && ota_pass[0]) ? 1 : 0;
}

int wifi_ota_allowed(int ctrl_mode, int pump_active, const char *ota_pass) {
  return (ctrl_mode == CTRL_OFF && !pump_active && wifi_ota_password_ok(ota_pass)) ? 1 : 0;
}

void tg_queue_init(tg_queue_t *Q) { memset(Q, 0, sizeof(*Q)); }

int tg_queue_push(tg_queue_t *Q, const char *msg) {
  if (!msg || !msg[0]) return 0;
  uint32_t slot;
  if (Q->count == TG_QUEUE_CAP) {
    slot = Q->head;
    Q->head = (Q->head + 1u) % TG_QUEUE_CAP;
    Q->dropped++;
  } else {
    slot = (Q->head + Q->count) % TG_QUEUE_CAP;
    Q->count++;
  }
  snprintf(Q->msgs[slot], TG_MSG_MAX, "%s", msg);
  return 1;
}

int tg_queue_pop(tg_queue_t *Q, char *out, int size) {
  if (Q->count == 0u || !out || size < 2) return 0;
  snprintf(out, (size_t)size, "%s", Q->msgs[Q->head]);
  Q->head = (Q->head + 1u) % TG_QUEUE_CAP;
  Q->count--;
  return 1;
}

static const char *origin_text(uint32_t controlled) {
  if (controlled == CTRL_ORIGIN_SCHEDULED) return "scheduled";
  if (controlled == CTRL_ORIGIN_CONTROLLED) return "controlled";
  return "natural";
}

int tg_fmt_event(const ctrl_event_t *e, const char *utc, float pulses_per_l, char *out, int size) {
  if (!e || !out || size < 16) return 0;
  char lbuf[24], jbuf[24], pbuf[24];
  if (pulses_per_l > 0.0f) {
    snprintf(lbuf, sizeof(lbuf), "%.3f L", (double)e->flow_pulses / (double)pulses_per_l);
  } else {
    snprintf(lbuf, sizeof(lbuf), "%lu pulses", (unsigned long)e->flow_pulses);
  }
  if (!isnan(e->pump_j)) snprintf(jbuf, sizeof(jbuf), "%.1f J", (double)e->pump_j);
  else snprintf(jbuf, sizeof(jbuf), "n/a");
  if (!isnan(e->score)) snprintf(pbuf, sizeof(pbuf), "%.3f", (double)e->score);
  else snprintf(pbuf, sizeof(pbuf), "n/a");

  const int n = snprintf(
      out, (size_t)size,
      "PV Event #%lu (%s) %s UTC | p=%s | arm=%u%% | %.1fs | %s | %s | end=%s",
      (unsigned long)e->id, origin_text(e->controlled), (utc && utc[0]) ? utc : "no-time",
      pbuf, (unsigned)e->pct, e->sprayed_ms / 1000.0, lbuf, jbuf, ctrl_end_text(e->end));
  return (n > 0 && n < size) ? n : 0;
}

int tg_fmt_skip(const ctrl_event_t *e, const char *utc, char *out, int size) {
  if (!e || !out || size < 16) return 0;
  char pbuf[24];
  if (!isnan(e->score)) snprintf(pbuf, sizeof(pbuf), "%.3f", (double)e->score);
  else snprintf(pbuf, sizeof(pbuf), "n/a");
  const int n = snprintf(
      out, (size_t)size,
      "PV Alarm skipped (%s) %s UTC | reason=%s | p=%s | G=%.0f | bat=%.2fV",
      origin_text(e->controlled), (utc && utc[0]) ? utc : "no-time",
      ctrl_skip_text(e->skip), pbuf, isnan(e->g) ? -1.0 : (double)e->g,
      isnan(e->bat_v) ? -1.0 : (double)e->bat_v);
  return (n > 0 && n < size) ? n : 0;
}

int tg_fmt_fault(const char *kind, const char *detail, const char *utc, char *out, int size) {
  if (!kind || !out || size < 16) return 0;
  const int n = snprintf(out, (size_t)size, "PV ALERT %s (%s UTC): %s",
                         kind, (utc && utc[0]) ? utc : "no-time", detail ? detail : "");
  return (n > 0 && n < size) ? n : 0;
}

int tg_fmt_summary(const char *date_utc, uint32_t events_day, uint32_t spray_s_day,
                   float litres_day, float energy_j_day, uint32_t skips_day,
                   int tank_low, int has_float, char *out, int size) {
  if (!out || size < 16) return 0;
  const char *tank = !has_float ? "n/a" : (tank_low ? "LOW" : "OK");
  const int n = snprintf(
      out, (size_t)size,
      "PV Daily Summary %s UTC | events=%lu | skips=%lu | spray=%lus | water=%.2fL | pump=%.0fJ | tank=%s",
      (date_utc && date_utc[0]) ? date_utc : "unknown", (unsigned long)events_day,
      (unsigned long)skips_day, (unsigned long)spray_s_day, (double)litres_day,
      (double)energy_j_day, tank);
  return (n > 0 && n < size) ? n : 0;
}

int wifi_sunset_due(uint32_t *last_day, int have_time, uint32_t unix_s, uint32_t sunset_utc_min) {
  if (!last_day || !have_time || unix_s == 0u) return 0;
  const uint32_t day = unix_s / 86400u;
  if (day == *last_day) return 0;
  const uint32_t min_of_day = (unix_s % 86400u) / 60u;
  if (min_of_day < sunset_utc_min) return 0;
  *last_day = day;
  return 1;
}

int wifi_json_escape(const char *in, char *out, int size) {
  if (!in || !out || size < 2) return 0;
  int n = 0;
  for (const unsigned char *p = (const unsigned char *)in; *p; p++) {
    const char *esc = NULL;
    if (*p == '"') esc = "\\\"";
    else if (*p == '\\') esc = "\\\\";
    else if (*p == '\n') esc = "\\n";
    else if (*p == '\r') esc = "\\r";
    else if (*p == '\t') esc = "\\t";
    else if (*p < 0x20) continue;
    if (esc) {
      if (n + 2 >= size) return 0;
      out[n++] = esc[0];
      out[n++] = esc[1];
    } else {
      if (n + 1 >= size) return 0;
      out[n++] = (char)*p;
    }
  }
  out[n] = '\0';
  return n;
}

int wifi_render_status_html(const wifi_status_t *st, char *out, int size) {
  if (!st || !out || size < 64) return 0;
  char tbuf[24], gbuf[24], bbuf[24], abuf[80];
  if (!isnan(st->t_mod_c)) snprintf(tbuf, sizeof(tbuf), "%.2f &deg;C", (double)st->t_mod_c);
  else snprintf(tbuf, sizeof(tbuf), "n/a");
  if (!isnan(st->irradiance_wm2)) snprintf(gbuf, sizeof(gbuf), "%.0f W/m&sup2;", (double)st->irradiance_wm2);
  else snprintf(gbuf, sizeof(gbuf), "n/a");
  if (!isnan(st->bat_v)) snprintf(bbuf, sizeof(bbuf), "%.2f V", (double)st->bat_v);
  else snprintf(bbuf, sizeof(bbuf), "n/a");
  if (st->last_alarm_unix_s) {
    char utc[40] = "";
    fmt_utc_s(st->last_alarm_unix_s, utc, sizeof(utc));
    snprintf(abuf, sizeof(abuf), "%s UTC (bits=%ld)", utc, (long)st->last_alarm_bits);
  } else {
    snprintf(abuf, sizeof(abuf), "none");
  }
  const char *tank = st->tank_low < 0 ? "disabled" : (st->tank_low ? "LOW" : "OK");
  const int n = snprintf(
      out, (size_t)size,
      "<!doctype html><html><head><meta charset='utf-8'>"
      "<meta http-equiv='refresh' content='10'>"
      "<title>NASIM PV Logger Status</title>"
      "<style>body{font-family:sans-serif;max-width:480px;margin:24px auto;padding:0 12px}"
      "table{width:100%%;border-collapse:collapse}td{padding:6px 4px;border-bottom:1px solid #ddd}"
      "td:first-child{color:#555}</style></head><body>"
      "<h2>NASIM PV Logger (Read-Only)</h2><table>"
      "<tr><td>Module temp</td><td>%s</td></tr>"
      "<tr><td>Irradiance</td><td>%s</td></tr>"
      "<tr><td>Battery</td><td>%s</td></tr>"
      "<tr><td>Last alarm</td><td>%s</td></tr>"
      "<tr><td>Tank state</td><td>%s</td></tr>"
      "<tr><td>Today's sprays</td><td>%lu events (%lu s, %.2f L)</td></tr>"
      "<tr><td>Control mode</td><td>%s</td></tr>"
      "<tr><td>Probe flags</td><td>%lu</td></tr>"
      "<tr><td>OTA</td><td>%s</td></tr>"
      "<tr><td>Uptime</td><td>%lu s</td></tr>"
      "</table><p><small>Read-only telemetry. No pump control over HTTP.</small></p></body></html>",
      tbuf, gbuf, bbuf, abuf, tank, (unsigned long)st->events_day,
      (unsigned long)st->spray_s_day, (double)st->litres_day,
      ctrl_mode_text(st->ctrl_mode), (unsigned long)st->probe_flag,
      st->ota_enabled ? "ready (CTRL OFF)" : "disabled", (unsigned long)st->uptime_s);
  return (n > 0 && n < size) ? n : 0;
}

uint32_t tg_queue_sizeof(void) { return (uint32_t)sizeof(tg_queue_t); }
uint32_t wifi_status_sizeof(void) { return (uint32_t)sizeof(wifi_status_t); }
