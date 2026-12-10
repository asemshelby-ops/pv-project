/* See pv_sched_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_sched_logic.h"

#include <ctype.h>
#include <stdlib.h>
#include <string.h>

void sched_init(sched_table_t *T) { memset(T, 0, sizeof(*T)); }

static int is_leap(int y) { return (y % 4 == 0 && y % 100 != 0) || (y % 400 == 0); }

/* Days from 1970-01-01 to YYYY-MM-DD (Howard Hinnant's civil-to-days algorithm). */
static int civil_to_unix_day(int y, int m, int d, uint32_t *out_days) {
  static const int MDAY[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
  if (y < 2020 || y > 2099 || m < 1 || m > 12) return 0;
  const int dim = MDAY[m - 1] + (m == 2 && is_leap(y) ? 1 : 0);
  if (d < 1 || d > dim) return 0;
  int yr = y - (m <= 2 ? 1 : 0);
  const int era = (yr >= 0 ? yr : yr - 399) / 400;
  const unsigned yoe = (unsigned)(yr - era * 400);
  const unsigned doy = (153u * (unsigned)(m + (m > 2 ? -3 : 9)) + 2u) / 5u + (unsigned)d - 1u;
  const unsigned doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
  const int64_t days = (int64_t)era * 146097 + (int64_t)doe - 719468;
  if (days < 0) return 0;
  *out_days = (uint32_t)days;
  return 1;
}

static int parse_uint(const char **p, int digits_min, int digits_max, uint32_t *out) {
  const char *s = *p;
  uint32_t v = 0u;
  int n = 0;
  while (isdigit((unsigned char)*s)) {
    if (n >= digits_max) return 0;
    v = v * 10u + (uint32_t)(*s - '0');
    s++;
    n++;
  }
  if (n < digits_min) return 0;
  *p = s;
  *out = v;
  return 1;
}

int sched_parse_line(const char *line, uint32_t max_minutes, sched_entry_t *out) {
  if (!line) return 0;
  while (*line == ' ' || *line == '\t') line++;
  if (*line == '\0' || *line == '\r' || *line == '\n' || *line == '#') return 0;
  if (!strncmp(line, "date,", 5)) return 0;

  const char *p = line;
  uint32_t y = 0, mo = 0, d = 0, hh = 0, mm = 0, ss = 0, mins = 0, duty = 0;
  if (!parse_uint(&p, 4, 4, &y) || *p++ != '-') return -1;
  if (!parse_uint(&p, 2, 2, &mo) || *p++ != '-') return -1;
  if (!parse_uint(&p, 2, 2, &d) || *p++ != ',') return -1;

  if (!parse_uint(&p, 2, 2, &hh) || *p++ != ':') return -1;
  if (!parse_uint(&p, 2, 2, &mm)) return -1;
  if (*p == ':') {
    p++;
    if (!parse_uint(&p, 2, 2, &ss)) return -1;
  }
  if (*p++ != ',') return -1;

  if (!parse_uint(&p, 1, 4, &mins) || *p++ != ',') return -1;
  if (!parse_uint(&p, 1, 3, &duty)) return -1;
  while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
  if (*p != '\0') return -1;

  uint32_t days = 0;
  if (!civil_to_unix_day((int)y, (int)mo, (int)d, &days)) return -1;
  if (hh > 23u || mm > 59u || ss > 59u) return -1;
  if (mins == 0u || (max_minutes > 0u && mins > max_minutes)) return -1;
  if (duty > 100u) return -1;

  if (out) {
    out->start_unix_s = days * 86400u + hh * 3600u + mm * 60u + ss;
    out->duration_s = mins * 60u;
    out->duty_pct = (uint8_t)duty;
    out->fired = 0u;
    out->pad[0] = out->pad[1] = 0u;
  }
  return 1;
}

uint32_t sched_parse_text(sched_table_t *T, const char *text, uint32_t max_minutes) {
  sched_init(T);
  if (!text) return 0u;
  char buf[96];
  const char *p = text;
  while (*p) {
    size_t len = 0;
    while (p[len] && p[len] != '\n') len++;
    if (len >= sizeof(buf)) {
      T->bad_lines++;
    } else {
      memcpy(buf, p, len);
      buf[len] = '\0';
      sched_entry_t e;
      const int r = sched_parse_line(buf, max_minutes, &e);
      if (r == 1) {
        if (T->count < SCHED_MAX_ENTRIES) {
          T->entries[T->count++] = e;
        } else {
          T->overflow_lines++;
        }
      } else if (r < 0) {
        T->bad_lines++;
      }
    }
    p += len;
    if (*p == '\n') p++;
  }
  return T->count;
}

int sched_due(sched_table_t *T, uint32_t unix_s, uint32_t grace_s, sched_entry_t *out) {
  for (uint32_t k = 0u; k < T->count; k++) {
    sched_entry_t *e = &T->entries[k];
    if (e->fired) continue;
    if (unix_s < e->start_unix_s) continue;
    if (unix_s - e->start_unix_s < grace_s) {
      e->fired = 1u;
      if (out) *out = *e;
      return 1;
    }
    /* Past the grace window: retire so an old schedule entry never fires late. */
    e->fired = 1u;
  }
  return 0;
}

uint32_t sched_sizeof(void) { return (uint32_t)sizeof(sched_table_t); }
uint32_t sched_entry_sizeof(void) { return (uint32_t)sizeof(sched_entry_t); }
