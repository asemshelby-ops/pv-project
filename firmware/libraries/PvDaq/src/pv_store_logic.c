/* See pv_store_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_store_logic.h"

#include <stdio.h>
#include <string.h>

#define EOL "\r\n" /* what the logger has always written (println) */
static const char KIND_CHAR[PVK_COUNT] = {'R', 'E', 'M', 'C'};

/* ---- notices -------------------------------------------------------------------------------- */

static void notice(pvstore_t *S, const char *event, const char *detail) {
  if (S->notice_count == PVSTORE_NOTICES) return;  /* full: this one is not kept */
  char *slot = S->notice[(S->notice_head + S->notice_count) % PVSTORE_NOTICES];
  snprintf(slot, PVSTORE_NOTICE_MAX, "%s\t%s", event, detail);
  S->notice_count++;
}

int pvstore_next_notice(pvstore_t *S, char *event, int event_size, char *detail, int detail_size) {
  if (S->notice_count == 0) return 0;
  const char *slot = S->notice[S->notice_head];
  const char *tab = strchr(slot, '\t');
  const int n = tab ? (int)(tab - slot) : 0;
  snprintf(event, (size_t)event_size, "%.*s", n, slot);
  snprintf(detail, (size_t)detail_size, "%s", tab ? tab + 1 : "");
  S->notice_head = (S->notice_head + 1) % PVSTORE_NOTICES;
  S->notice_count--;
  return 1;
}

/* ---- state file ------------------------------------------------------------------------------- */

static void save_state(pvstore_t *S, const pvstore_io_t *io) {
  char text[48];
  if (!S->ring_ok) return;
  snprintf(text, sizeof(text), "%lu %lu %lu\n", (unsigned long)S->first_seq,
           (unsigned long)S->first_off, (unsigned long)S->dropped);
  S->place_old = io->fs_save(io->ctx, text) ? 0 : 1;  /* the place is still right in RAM */
}

/* ---- the card --------------------------------------------------------------------------------- */

static void card_down(pvstore_t *S) {
  if (!S->sd_out) notice(S, "sd_lost", "card not answering or write failed: lines go to the LittleFS buffer");
  S->sd_out = 1;
  S->sd_up = 0;
}

/* Does the file end with this record? tail = the last n bytes of the file. The last
 * COMPLETE line (one that ends in a line feed) is compared over key_len characters. */
static int tail_has(const char *tail, int n, const char *line, int key_len) {
  const int line_len = (int)strlen(line);
  int end = n, start;
  if (n <= 0 || tail[n - 1] != '\n') return 0;  /* ends in a fragment: not a whole record */
  end--;
  if (end > 0 && tail[end - 1] == '\r') end--;
  start = end;
  while (start > 0 && tail[start - 1] != '\n') start--;
  if (key_len <= 0 || key_len > line_len) {  /* the whole line must be the same */
    return end - start == line_len && memcmp(tail + start, line, (size_t)line_len) == 0;
  }
  return end - start >= key_len && memcmp(tail + start, line, (size_t)key_len) == 0;
}

/* One line to one file on the card. 1 = it is there (written now, or found there). */
static int sd_write(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                    const char *line, int key_len) {
  const int first = strcmp(S->seen[kind], path) != 0;  /* first write of this boot to it */
  const int suspect = S->head_suspect;
  const int32_t size = io->sd_size(io->ctx, path);
  int lead_eol = 0, n;
  if (size == -2) return 0;
  if (size > 0 && (suspect || first || S->cut[kind])) {
    n = io->sd_tail(io->ctx, path, S->work, PVSTORE_LINE_MAX + 4);
    if (n < 0) return 0;
    if (suspect && tail_has(S->work, n, line, key_len)) {  /* already there: not again */
      S->n_dedup++;
      S->head_suspect = 0;
      return 1;
    }
    if (n > 0 && S->work[n - 1] != '\n') lead_eol = 1;  /* a cut-off line: leave it alone */
  }
  const int with_header = S->header[kind][0] && (size <= 0 || (first && kind == PVK_ROW));
  n = snprintf(S->work, sizeof(S->work), "%s%s%s%s" EOL, lead_eol ? EOL : "",
               with_header ? S->header[kind] : "", with_header ? EOL : "", line);
  if (n <= 0 || n >= (int)sizeof(S->work)) return 0;
  if (!io->sd_append(io->ctx, path, S->work, n)) return 0;
  snprintf(S->seen[kind], PVSTORE_PATH_MAX, "%s", path);
  S->head_suspect = S->cut[kind] = 0;
  S->n_card++;
  if (kind == PVK_ROW) S->told = S->dropped;  /* the row's own ring_dropped says it */
  if (S->sd_out) {
    char text[64];
    snprintf(text, sizeof(text), "card works again; %lu lines wait in the buffer", (unsigned long)S->waiting);
    notice(S, "sd_back", text);
    S->sd_out = 0;
  }
  return 1;
}

int pvstore_direct(const pvstore_t *S) { return S->sd_up && S->segments == 0; }

int pvstore_try_card(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                     const char *line, int key_len) {
  char second[PVSTORE_PATH_MAX];
  const int moved = !strcmp(S->bad[kind], path);  /* the card takes nothing more for this file */
  snprintf(second, sizeof(second), "%.*s_2.csv", (int)strlen(path) - 4, path);
  /* The last try can have been at the other file: is the line there? (That one unreadable: no.) */
  if (S->head_suspect && moved == (S->refused[kind] != 0)) {
    const char *const other = moved ? path : second;
    if (io->sd_size(io->ctx, other) > 0 &&
        tail_has(S->work, io->sd_tail(io->ctx, other, S->work, PVSTORE_LINE_MAX + 4), line, key_len)) {
      S->n_dedup++;
      S->head_suspect = 0;
      return 1;
    }
  }
  if (sd_write(S, io, kind, moved ? second : path, line, key_len)) {
    if (moved && S->refused[kind]) {
      char text[80];
      snprintf(text, sizeof(text), "%s refused every line: they go to %s now", path, second);
      notice(S, "file_bad", text);
    }
    S->refused[kind] = 0;
    return 1;
  }
  card_down(S);
  S->head_suspect = 1;  /* the bytes may have reached the card all the same */
  S->cut[kind] = 1;     /* or some of them */
  if (moved) {  /* the second file is refused too: it is the card */
    S->bad[kind][0] = 0;
    S->refused[kind] = 0;
  } else if (++S->refused[kind] >= PVSTORE_FILE_TRIES) {
    snprintf(S->bad[kind], PVSTORE_PATH_MAX, "%s", path);
  }
  return 0;
}

static int mount(pvstore_t *S, const pvstore_io_t *io) {
  S->mount_used = 1;
  S->n_mounts++;
  S->sd_up = io->sd_mount(io->ctx) ? 1 : 0;
  return S->sd_up;
}

int pvstore_remount(pvstore_t *S, const pvstore_io_t *io) {
  if (S->mount_used) return 0;  /* one mount attempt per row */
  return mount(S, io);
}

/* ---- the ring ------------------------------------------------------------------------------------ */

static uint8_t *seg(pvstore_t *S, uint32_t seq) { return &S->seg_n[seq % PVSTORE_MAX_SEGMENTS]; }

/* Counted records of the oldest segment that are not on the card yet. */
static uint32_t left_in_first(pvstore_t *S) {
  const uint32_t n = *seg(S, S->first_seq);
  return n > S->first_done ? n - S->first_done : 0;  /* a file nobody could count has n = 0 */
}

/* Removes the files that are done with but could not be removed then, a few per row. They take
 * room, and after a restart they could be copied to the card again. */
static void remove_stale(pvstore_t *S, const pvstore_io_t *io) {
  uint32_t lo, hi;
  for (int k = 0; k < 4 && S->stale; k++) {
    const int have = io->fs_range(io->ctx, &lo, &hi);
    if (have == 0 || (have > 0 && S->segments && lo >= S->first_seq)) S->stale = 0;
    else if (have < 0 || !io->fs_remove(io->ctx, lo)) return;
  }
}

static void remove_seg(pvstore_t *S, const pvstore_io_t *io, uint32_t seq) {
  if (!io->fs_remove(io->ctx, seq)) S->stale = 1;
}

/* Gives up the oldest segment: what was still waiting in it is counted as dropped. 0 = not
 * done: the flash takes no change now, not even the place, so this would make no room. */
static int drop_oldest(pvstore_t *S, const pvstore_io_t *io) {
  const uint32_t left = left_in_first(S);
  if (!io->fs_remove(io->ctx, S->first_seq)) {
    save_state(S, io);
    if (S->place_old) return 0;
    S->stale = 1;
  }
  S->dropped += left;
  S->n_dropped += left;
  S->waiting -= left;
  *seg(S, S->first_seq) = 0;
  S->first_seq++;
  S->first_off = S->first_done = 0;
  S->segments--;
  S->head_suspect = 0;  /* the record that was suspect is gone */
  if (!S->full_noted) {
    notice(S, "ring_full", "LittleFS buffer full: the oldest lines are given up (count in ring_dropped)");
    S->full_noted = 1;
  }
  save_state(S, io);
  return 1;
}

/* The record in S->rec goes to the end of the ring: 1 = it is on the flash. */
static int ring_append(pvstore_t *S, const pvstore_io_t *io, int n) {
  if (S->segments == 0) {  /* an empty ring starts a new segment */
    S->first_seq = S->last_seq = S->next_seq++;
    S->first_off = S->first_done = 0;
    S->segments = 1;
    S->last_torn = 0;
    *seg(S, S->last_seq) = 0;
    save_state(S, io);
  } else if (*seg(S, S->last_seq) >= PVSTORE_SEG_RECORDS || S->last_torn) {
    if (S->segments >= PVSTORE_MAX_SEGMENTS && !drop_oldest(S, io)) return 0;  /* ring full */
    S->last_seq = S->next_seq++;
    S->segments++;
    S->last_torn = 0;
    *seg(S, S->last_seq) = 0;
  }
  if (io->fs_append(io->ctx, S->last_seq, S->rec, n)) {
    (*seg(S, S->last_seq))++;
    S->waiting++;
    S->n_ring++;
    return 1;
  }
  S->last_torn = 1;  /* the failed append may have left a fragment */
  if (*seg(S, S->last_seq) == 0) {  /* a new segment with nothing in it: later lines must not wait for it */
    io->fs_remove(io->ctx, S->last_seq);
    if (io->fs_size(io->ctx, S->last_seq) <= 0) {
      S->next_seq = S->last_seq--;
      S->segments--;
    }
  }
  return 0;
}

int pvstore_buffer(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                   const char *line, int key_len) {
  const int n = snprintf(S->rec, sizeof(S->rec), "%c\t%d\t%s\t%s\n", KIND_CHAR[kind], key_len, path, line);
  int32_t left;
  if (!S->ring_ok || n <= 0 || n > PVSTORE_REC_MAX) return 0;
  if (ring_append(S, io, n)) return 1;
  left = io->fs_free(io->ctx);
  if (S->segments < 2 || left < 0 || left >= PVSTORE_FULL_BYTES) return 0;
  /* the flash is full before the ring is: make room, once */
  return drop_oldest(S, io) && ring_append(S, io, n);
}

void pvstore_lost(pvstore_t *S, const pvstore_io_t *io) {
  S->dropped++;
  S->n_dropped++;
  if (!S->lost_noted) {
    notice(S, "ring_error", "a line reached neither the card nor the LittleFS buffer (count in ring_dropped)");
    S->lost_noted = 1;
  }
  save_state(S, io);
}

/* Removes the oldest segment once everything in it is on the card (or unreadable). */
static void finish_first(pvstore_t *S, const pvstore_io_t *io) {
  const uint32_t left = left_in_first(S);
  if (left) {  /* records that could not be read back */
    S->dropped += left;
    S->n_dropped += left;
    S->waiting -= left;
  }
  remove_seg(S, io, S->first_seq);
  *seg(S, S->first_seq) = 0;
  S->first_seq++;
  S->first_off = S->first_done = 0;
  S->segments--;
}

/* Copies the oldest waiting record to the card. 1 = done (or skipped as unreadable),
 * 0 = the card refused it: stop for this row. */
static int flush_one(pvstore_t *S, const pvstore_io_t *io) {
  char *rec = S->rec, *eol, *p1, *p2, *p3;
  int kind = -1, key_len, len;
  const int n = io->fs_read(io->ctx, S->first_seq, S->first_off, rec, PVSTORE_REC_MAX);
  /* again at the next row; the file is to blame only if the flash can read another one */
  if (n < 0 && (++S->read_errors < 3 || io->fs_load(io->ctx, S->work, 47) < 0)) return 0;
  S->read_errors = 0;
  eol = n > 0 ? memchr(rec, '\n', (size_t)n) : NULL;
  if (!eol) {  /* end of the segment, a fragment, or unreadable three times: it is done */
    if (n < 0 && *seg(S, S->first_seq) == 0) {  /* nobody could count it: given up as a full one */
      *seg(S, S->first_seq) = PVSTORE_SEG_RECORDS;
      S->waiting += left_in_first(S);
    }
    finish_first(S, io);
    save_state(S, io);
    return 1;
  }
  *eol = 0;
  len = (int)(eol - rec) + 1;
  /* "K <tab> key_len <tab> path <tab> line" */
  p1 = strchr(rec, '\t');
  p2 = p1 ? strchr(p1 + 1, '\t') : NULL;
  p3 = p2 ? strchr(p2 + 1, '\t') : NULL;
  for (int k = 0; k < PVK_COUNT; k++)
    if (rec[0] == KIND_CHAR[k] && p1 == rec + 1) kind = k;
  if (kind < 0 || !p3 || p3 - p2 - 1 >= PVSTORE_PATH_MAX || p2[1] != '/') {
    S->dropped++;  /* not a record we wrote: skip it, count it */
    S->n_dropped++;
  } else {
    *p2 = *p3 = 0;
    key_len = 0;
    sscanf(p1 + 1, "%d", &key_len);
    if (!pvstore_try_card(S, io, kind, p2 + 1, p3 + 1, key_len)) return 0;
    S->n_flushed++;
    S->flushed_run++;
  }
  if (left_in_first(S)) S->waiting--;
  S->first_off += (uint32_t)len;
  S->first_done++;
  if (S->first_done == *seg(S, S->first_seq)) finish_first(S, io);  /* not counted: at its real end */
  save_state(S, io);
  return 1;
}

/* One chunk of the copy back: see PVSTORE_FLUSH_* in the header. */
static void flush_chunk(pvstore_t *S, const pvstore_io_t *io, uint32_t start) {
  uint32_t slowest = 0, n = 0;
  while (n < PVSTORE_FLUSH_MAX && S->segments > 0) {
    const uint32_t t0 = io->millis(io->ctx);
    const uint32_t used = t0 - start;
    if (used >= PVSTORE_FLUSH_BUDGET_MS) break;
    if (n > 0 && used + slowest > PVSTORE_FLUSH_BUDGET_MS) break;  /* the next might not fit */
    if (!flush_one(S, io)) break;
    n++;
    const uint32_t took = io->millis(io->ctx) - t0;
    if (took > slowest) slowest = took;
  }
  S->chunk_n = n;
}

void pvstore_service(pvstore_t *S, const pvstore_io_t *io) {
  const uint32_t start = io->millis(io->ctx);
  int over = S->dropped && S->told == S->dropped;  /* lines were lost, and a row on the card says so */
  S->mount_used = 0;
  S->chunk_n = S->chunk_ms = 0;
  if (S->place_old) save_state(S, io);
  remove_stale(S, io);
  if (!S->sd_up) mount(S, io);  /* the card is tried again at every row */
  if (!S->sd_up) return;
  if (S->segments) {
    flush_chunk(S, io, start);
    S->chunk_ms = io->millis(io->ctx) - start;
    if (S->chunk_n) S->chunks++;
    if (S->chunk_ms > S->chunk_ms_max) S->chunk_ms_max = S->chunk_ms;
    over = 1;
  }
  if (S->segments == 0 && over) {  /* the ring is empty again */
    char text[96];
    snprintf(text, sizeof(text), "%lu lines copied from the buffer to the card in order; %lu given up",
             (unsigned long)S->flushed_run, (unsigned long)S->dropped);
    notice(S, "ring_flushed", text);
    S->waiting = S->dropped = S->flushed_run = 0;
    S->full_noted = S->lost_noted = 0;
    save_state(S, io);
  }
}

int pvstore_put(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                const char *line, int key_len) {
  if (pvstore_direct(S)) {
    if (pvstore_try_card(S, io, kind, path, line, key_len)) return PVSTORE_SD;
    if (pvstore_remount(S, io) && pvstore_try_card(S, io, kind, path, line, key_len)) {
      return PVSTORE_SD_RETRY;
    }
  }
  if (pvstore_buffer(S, io, kind, path, line, key_len)) return PVSTORE_RING;
  if (kind == PVK_MARKER) S->mount_used = 0;  /* nobody presses twice: the card can be back since the row */
  if ((S->sd_up || pvstore_remount(S, io)) && pvstore_try_card(S, io, kind, path, line, key_len)) return PVSTORE_SD_RETRY;
  pvstore_lost(S, io);
  return PVSTORE_LOST;
}

/* ---- start ----------------------------------------------------------------------------------------- */

void pvstore_init(pvstore_t *S, const char *header_row, const char *header_event,
                  const char *header_marker) {
  memset(S, 0, sizeof(*S));
  for (int k = 0; k < PVK_COUNT; k++) S->header[k] = "";
  S->header[PVK_ROW] = header_row ? header_row : "";
  S->header[PVK_EVENT] = header_event ? header_event : "";
  S->header[PVK_MARKER] = header_marker ? header_marker : "";
  S->next_seq = 1;
}

void pvstore_set_header(pvstore_t *S, int kind, const char *header) {
  if (kind >= 0 && kind < PVK_COUNT) S->header[kind] = header ? header : "";
}

void pvstore_begin(pvstore_t *S, const pvstore_io_t *io) {
  uint32_t lo = 0, hi = 0;
  unsigned long st_first = 0, st_off = 0, st_dropped = 0;
  int have = io->fs_range(io->ctx, &lo, &hi);
  if (have < 0) have = io->fs_range(io->ctx, &lo, &hi);  /* once more: without it no buffer until the next start */
  S->ring_ok = have >= 0;
  if (!S->ring_ok) notice(S, "ring_error", "LittleFS not usable: no buffer while the card is away");
  if (S->ring_ok) {  /* the saved place: "first segment, byte offset in it, lines given up" */
    int n = io->fs_load(io->ctx, S->rec, 47);
    if (n < 0) n = io->fs_load(io->ctx, S->rec, 47);  /* once more: without it the oldest file is copied again */
    if (n > 0) {
      S->rec[n] = 0;
      sscanf(S->rec, "%lu %lu %lu", &st_first, &st_off, &st_dropped);
    }
    /* Segment numbers grow, also over restarts, so a saved place does not point into
     * segments of a later outage. The one exception is below, and saves its own place. */
    if (st_first > S->next_seq) S->next_seq = (uint32_t)st_first;
  }
  if (have > 0) {
    char text[96];
    if (st_first > hi + 1) st_first = st_off = st_dropped = 0;  /* not about these segments */
    S->dropped = (uint32_t)st_dropped;
    /* segments before the saved place are already on the card: their removal was cut short */
    while (lo < st_first && lo <= hi) remove_seg(S, io, lo++);
    while (lo <= hi && hi - lo + 1 > PVSTORE_MAX_SEGMENTS) remove_seg(S, io, lo++);
    if (lo <= hi) {
      S->first_seq = lo;
      S->last_seq = hi;
      S->segments = hi - lo + 1;
      S->first_off = lo == st_first ? (uint32_t)st_off : 0;
      int uncounted = 0;
      for (uint32_t s = lo; s <= hi; s++) {  /* complete lines in each segment: one pass each */
        int32_t c = io->fs_lines(io->ctx, s, s == lo ? S->first_off : 0);
        if (c < 0) {
          c = 0;
          uncounted = 1;
        }
        if (c > 255) c = 255;
        *seg(S, s) = (uint8_t)c;
        S->waiting += (uint32_t)c;
      }
      S->last_torn = 1;      /* never append to a segment an earlier run left open */
      S->head_suspect = 1;   /* its oldest record may have reached the card before the stop */
      snprintf(text, sizeof(text), "%lu lines from before the restart wait in the LittleFS buffer",
               (unsigned long)S->waiting);
      notice(S, "ring_found", text);
      if (uncounted) notice(S, "ring_error", "a buffer file could not be counted: copied as far as it can be read");
      S->next_seq = hi + 1;  /* no gap, whatever place was saved: a line after a gap would not be found */
      save_state(S, io);     /* a place past these numbers would have the next start remove them unread */
    }
    if (hi + 1 > S->next_seq) S->next_seq = hi + 1;
  }
  if (!mount(S, io)) {
    notice(S, "sd_lost", "no card at boot: lines go to the LittleFS buffer");
    S->sd_out = 1;
  }
  S->mount_used = 0;
}

uint32_t pvstore_waiting(const pvstore_t *S) { return S->waiting; }
uint32_t pvstore_dropped(const pvstore_t *S) { return S->dropped; }

/* ---- for the PC tests -------------------------------------------------------------------------------- */

uint32_t pvstore_sizeof(void) { return (uint32_t)sizeof(pvstore_t); }
uint32_t pvstore_io_sizeof(void) { return (uint32_t)sizeof(pvstore_io_t); }

uint32_t pvstore_get(const pvstore_t *S, const char *what) {
  if (!strcmp(what, "sd_up")) return S->sd_up;
  if (!strcmp(what, "waiting")) return S->waiting;
  if (!strcmp(what, "dropped")) return S->dropped;
  if (!strcmp(what, "segments")) return S->segments;
  if (!strcmp(what, "first_seq")) return S->first_seq;
  if (!strcmp(what, "last_seq")) return S->last_seq;
  if (!strcmp(what, "n_card")) return S->n_card;
  if (!strcmp(what, "n_ring")) return S->n_ring;
  if (!strcmp(what, "n_flushed")) return S->n_flushed;
  if (!strcmp(what, "n_dropped")) return S->n_dropped;
  if (!strcmp(what, "n_dedup")) return S->n_dedup;
  if (!strcmp(what, "n_mounts")) return S->n_mounts;
  if (!strcmp(what, "ring_ok")) return S->ring_ok;
  if (!strcmp(what, "chunk_ms")) return S->chunk_ms;
  if (!strcmp(what, "chunk_n")) return S->chunk_n;
  if (!strcmp(what, "chunk_ms_max")) return S->chunk_ms_max;
  if (!strcmp(what, "chunks")) return S->chunks;
  return 0xFFFFFFFFu;
}
