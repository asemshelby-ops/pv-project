/* Spray-block scheduler parser and matcher (/schedule.csv; Part 7, behind ENABLE_BLOCKS = 0).
 * Plain C99, no Arduino: compiled into the logger and tested on the PC (tests/test_batch_b.py).
 *
 * File format on SD card (/schedule.csv):
 *   date,start_utc,minutes,duty
 *   2026-12-15,07:00,2,50
 *   2026-12-15,08:00:00,1,0
 * Lines starting with '#' or blank lines are skipped; a header starting with "date," is skipped.
 * Bad lines are counted in T->bad_lines and ignored (never crash or run an invalid block).
 */
#ifndef PV_SCHED_LOGIC_H
#define PV_SCHED_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define SCHED_PATH "/schedule.csv"
#define SCHED_MAX_ENTRIES 64

typedef struct {
  uint32_t start_unix_s;     /* UTC start timestamp */
  uint32_t duration_s;       /* minutes * 60 */
  uint8_t duty_pct;          /* 0..100 */
  uint8_t fired;             /* 1 = already triggered once */
  uint8_t pad[2];
} sched_entry_t;

typedef struct {
  uint32_t count;
  uint32_t bad_lines;
  uint32_t overflow_lines;
  sched_entry_t entries[SCHED_MAX_ENTRIES];
} sched_table_t;

void sched_init(sched_table_t *T);

/* Parse one line of /schedule.csv.
 * Returns:
 *   1  valid entry written to *out
 *   0  blank, comment ('#'), or header ("date,...")
 *  -1  malformed or out-of-range (bad date/time, minutes outside 1..max_minutes, duty > 100) */
int sched_parse_line(const char *line, uint32_t max_minutes, sched_entry_t *out);

/* Parse a NUL-terminated buffer of lines into T (resets T first). Returns T->count. */
uint32_t sched_parse_text(sched_table_t *T, const char *text, uint32_t max_minutes);

/* Return 1 and fill *out if an unfired entry is due at `unix_s` (start <= unix_s < start + grace_s);
 * marks that entry fired = 1. Entries older than unix_s - grace_s are marked fired so stale past
 * entries never trigger later. Returns 0 if none due. */
int sched_due(sched_table_t *T, uint32_t unix_s, uint32_t grace_s, sched_entry_t *out);

uint32_t sched_sizeof(void);
uint32_t sched_entry_sizeof(void);

#ifdef __cplusplus
}
#endif
#endif
