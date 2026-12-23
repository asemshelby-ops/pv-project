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

/* "first segment, byte offset in it, lines given up": 1 = on the flash */
static int save_place(const pvstore_io_t *io, uint32_t seq, uint32_t off, uint32_t dropped) {
  char text[48];
  snprintf(text, sizeof(text), "%lu %lu %lu\n", (unsigned long)seq, (unsigned long)off, (unsigned long)dropped);
  return io->fs_save(io->ctx, text);
}

static void save_state(pvstore_t *S, const pvstore_io_t *io) {
  if (S->ring_ok) S->place_old = !save_place(io, S->first_seq, S->first_off, S->dropped);  /* it is still right in RAM */
}

/* ---- the card --------------------------------------------------------------------------------- */

static void card_down(pvstore_t *S) {
  if (!S->sd_out) notice(S, "sd_lost", "card not answering or write failed: lines go to the LittleFS buffer");
  S->sd_out = 1;
  S->sd_up = 0;
}

static int commas(const char *s, int n) {
  int k = 0;
  while (n > 0) k += s[--n] == ',';
  return k;
}

/* Does the file end with this record? tail = the last n bytes of the file. The last line is
 * compared over key_len characters. The rest of a row may differ (it says how the row was
 * stored), but not the number of its fields and the last one: a part of a row, closed by the
 * line end of the next try, is not the row. A line that lacks only its line end is there. */
static int tail_has(const char *tail, int n, const char *line, int key_len) {
  const int line_len = (int)strlen(line);
  const char *const last = strrchr(line, ',');
  const int last_len = last ? (int)strlen(last) : 0;
  int end = n, start;
  if (end > 0 && tail[end - 1] == '\n') end--;
  if (end > 0 && tail[end - 1] == '\r') end--;
  start = end;
  while (start > 0 && tail[start - 1] != '\n') start--;
  if (end <= 0) return 0;
  tail += start;
  n = end - start;
  if (key_len <= 0 || key_len > line_len) {  /* the whole line must be the same */
    return n == line_len && memcmp(tail, line, (size_t)n) == 0;
  }
  return n >= key_len && n >= last_len && memcmp(tail, line, (size_t)key_len) == 0 &&
         memcmp(tail + n - last_len, line + line_len - last_len, (size_t)last_len) == 0 &&
         commas(tail, n) == commas(line, line_len);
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
  /* a file shorter than its header: new, or the header was cut off */
  const int with_header = S->header[kind][0] && (size < (int32_t)strlen(S->header[kind]) || (first && kind == PVK_ROW));
  n = snprintf(S->work, sizeof(S->work), "%s%s%s%s" EOL, lead_eol ? EOL : "",
               with_header ? S->header[kind] : "", with_header ? EOL : "", line);
  if (n <= 0 || n >= (int)sizeof(S->work)) return 0;
  if (!io->sd_append(io->ctx, path, S->work, n)) return 0;
  snprintf(S->seen[kind], PVSTORE_PATH_MAX, "%s", path);
  S->head_suspect = S->cut[kind] = 0;
  S->n_card++;
  if (kind == PVK_ROW) S->told = S->dropped;  /* the row's own ring_dropped */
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

/* Records of the oldest segment that are not on the card yet. One that the start could not
 * count has seg_n 0: it is counted now, or, if that fails again, taken for a full one. */
static uint32_t left_in_first(pvstore_t *S, const pvstore_io_t *io) {
  uint8_t *const n = seg(S, S->first_seq);
  if (*n == 0) {
    const int32_t lines = io->fs_lines(io->ctx, S->first_seq, S->first_off);
    *n = lines < 0 ? PVSTORE_SEG_RECORDS : lines > 255 ? 255 : (uint8_t)lines;
    S->waiting += *n;
  }
  return *n - S->first_done;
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

/* Finds what an earlier run left in the ring. While the flash gives no answer there is no
 * buffer, and it is asked again at every row. */
static void find_ring(pvstore_t *S, const pvstore_io_t *io) {
  uint32_t lo = 0, hi = 0;
  unsigned long st_first = 0, st_off = 0, st_dropped = 0;
  const int have = io->fs_range(io->ctx, &lo, &hi);
  int n;
  if (have < 0) {
    if (!S->ring_noted) notice(S, "ring_error", "LittleFS not usable: no buffer until it answers");
    S->ring_noted = 1;
    return;
  }
  S->ring_ok = 1;
  /* the saved place: "first segment, byte offset in it, lines given up" */
  n = io->fs_load(io->ctx, S->rec, 47);
  if (n < 0) n = io->fs_load(io->ctx, S->rec, 47);  /* once more: without it the oldest file is copied again */
  if (n > 0) {
    S->rec[n] = 0;
    sscanf(S->rec, "%lu %lu %lu", &st_first, &st_off, &st_dropped);
  }
  /* Segment numbers grow, also over restarts, so a saved place does not point into
   * segments of a later outage. The one exception is below, and saves its own place. */
  if (st_first > S->next_seq) S->next_seq = (uint32_t)st_first;
  if (have && st_first > hi + 1) st_first = st_off = st_dropped = 0;  /* not about these segments */
  S->dropped += (uint32_t)st_dropped;  /* no row on the card has said it yet */
  if (!have) return;
  /* segments before the saved place are already on the card: their removal was cut short */
  for (; lo <= hi && (lo < st_first || hi - lo + 1 > PVSTORE_MAX_SEGMENTS); lo++)
    if (!io->fs_remove(io->ctx, lo)) S->stale = 1;
  if (lo <= hi) {
    char text[96], c = 0;
    int uncounted = 0;
    S->first_seq = lo;
    S->last_seq = hi;
    S->segments = hi - lo + 1;
    S->first_off = lo == st_first ? (uint32_t)st_off : 0;
    for (uint32_t s = lo; s <= hi; s++) {  /* complete lines in each segment: one pass each */
      const int32_t lines = io->fs_lines(io->ctx, s, s == lo ? S->first_off : 0);
      *seg(S, s) = lines < 0 ? 0 : lines > 255 ? 255 : (uint8_t)lines;
      S->waiting += *seg(S, s);
      uncounted |= lines < 0;
    }
    /* New lines go to a new file: the last line of this one may be cut off. But each restart
     * would cost a file, so from a few files on the last one goes on if it ends in a whole line. */
    S->last_size = io->fs_size(io->ctx, hi);
    S->last_torn = S->segments <= 8 || *seg(S, hi) == 0 || S->last_size <= 0 ||
                   io->fs_read(io->ctx, hi, (uint32_t)S->last_size - 1, &c, 1) != 1 || c != '\n';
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

/* Why the oldest segment leaves the ring: all of it is on the card (or cannot be read), or
 * the ring has no number left for a new one, or the flash has no room. */
enum { DONE_WITH, RING_FULL, FLASH_FULL };

/* The oldest segment leaves the ring. What still waits in it is given up and counted. The
 * place behind it and the count are saved before the file goes: a restart can come in
 * between. 0 = not done, nothing given up: the flash takes no change now, not even the
 * place; or it is full and could not remove the file before this one either, so that no
 * room would come of it. */
static int leave_first(pvstore_t *S, const pvstore_io_t *io, int why) {
  const uint32_t left = left_in_first(S, io);
  const int saved = save_place(io, S->first_seq + 1, 0, S->dropped + left);
  const int gone = io->fs_remove(io->ctx, S->first_seq);
  if (!gone && why != DONE_WITH && (!saved || (why == FLASH_FULL && S->stale))) {
    if (saved) save_state(S, io);  /* it stays */
    return 0;
  }
  if (!gone) S->stale = 1;
  S->dropped += left;
  S->n_dropped += left;
  S->waiting -= left;
  *seg(S, S->first_seq) = 0;
  S->first_seq++;
  S->first_off = S->first_done = 0;
  S->segments--;
  S->head_suspect = 0;  /* the record that was suspect is gone */
  S->read_errors = 0;
  S->place_old = !saved;
  if (!saved) save_state(S, io);  /* there may be room for it now */
  if (why != DONE_WITH && !S->full_noted) {
    notice(S, "ring_full", "LittleFS buffer full: the oldest lines are given up (count in ring_dropped)");
    S->full_noted = 1;
  }
  return 1;
}

/* The record in S->rec goes to the end of the ring. 1 = it is on the flash, 0 = refused,
 * -1 = refused because the flash is full. */
static int ring_append(pvstore_t *S, const pvstore_io_t *io, int n) {
  int r;
  if (S->segments == 0 || *seg(S, S->last_seq) >= PVSTORE_SEG_RECORDS || S->last_torn) {  /* a new file */
    /* what a refused line left under its number must go first */
    if (S->next_used && !io->fs_remove(io->ctx, S->next_seq) && io->fs_size(io->ctx, S->next_seq) != -1) return 0;
    S->next_used = 0;
    if (S->segments >= PVSTORE_MAX_SEGMENTS && (S->sd_up || !leave_first(S, io, RING_FULL))) return 0;
    S->last_seq = S->next_seq++;
    S->last_torn = 0;
    S->last_size = 0;
    *seg(S, S->last_seq) = 0;
    if (S->segments++ == 0) {
      S->first_seq = S->last_seq;
      S->first_off = S->first_done = 0;
      save_state(S, io);
    }
  }
  r = io->fs_append(io->ctx, S->last_seq, S->rec, n);
  if (r > 0) {
    (*seg(S, S->last_seq))++;
    S->last_size += n;
    S->waiting++;
    S->n_ring++;
  } else if (*seg(S, S->last_seq)) {
    S->last_torn = io->fs_size(io->ctx, S->last_seq) != S->last_size;  /* a part of the line may be in it */
  } else {  /* nothing in the new file: later lines must not wait for it */
    S->next_used = !io->fs_remove(io->ctx, S->last_seq);
    S->next_seq = S->last_seq--;
    S->segments--;
    S->last_torn = 1;  /* the one before it was full, or torn */
  }
  return r;
}

int pvstore_buffer(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                   const char *line, int key_len) {
  const int n = snprintf(S->rec, sizeof(S->rec), "%c\t%d\t%s\t%s\n", KIND_CHAR[kind], key_len, path, line);
  int r;
  if (!S->ring_ok || n <= 0 || n > PVSTORE_REC_MAX) return 0;
  r = ring_append(S, io, n);
  /* The flash is full before the ring is: make room, with the next file if one cannot be
   * removed. Not while the card is up: the oldest lines are on their way to it, and this one can
   * go there at once. */
  for (int k = 0; k < 2 && r < 0 && !S->sd_up && S->segments > 1 && leave_first(S, io, FLASH_FULL); k++) {
    r = ring_append(S, io, n);
  }
  return r > 0;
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

/* Copies the oldest waiting record to the card. 1 = done (or skipped as unreadable),
 * 0 = the card refused it: stop for this row. */
static int flush_one(pvstore_t *S, const pvstore_io_t *io) {
  char *rec = S->rec, *eol, *p1, *p2, *p3;
  int kind = -1, key_len, len, n;
  if (!left_in_first(S, io)) return leave_first(S, io, DONE_WITH);
  n = io->fs_read(io->ctx, S->first_seq, S->first_off, rec, PVSTORE_REC_MAX);
  /* again at the next row; the file is to blame only if the flash can read another one */
  if (n < 0 && (io->fs_load(io->ctx, S->work, 47) < 0 || ++S->read_errors < 3)) return 0;
  S->read_errors = 0;
  eol = n > 0 ? memchr(rec, '\n', (size_t)n) : NULL;
  if (!eol) return leave_first(S, io, DONE_WITH);  /* shorter than it was, or unreadable three times */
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
    const uint32_t told = S->told;
    *p2 = *p3 = 0;
    key_len = 0;
    sscanf(p1 + 1, "%d", &key_len);
    if (!pvstore_try_card(S, io, kind, p2 + 1, p3 + 1, key_len)) return 0;
    S->told = told;  /* a waiting row has the count of its own time */
    S->n_flushed++;
    S->flushed_run++;
  }
  S->waiting--;
  S->first_off += (uint32_t)len;
  S->first_done++;
  if (!left_in_first(S, io)) return leave_first(S, io, DONE_WITH);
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
  const uint32_t files = S->segments;
  S->mount_used = 0;
  S->chunk_n = S->chunk_ms = 0;
  if (!S->ring_ok) find_ring(S, io);
  if (S->place_old) save_state(S, io);
  remove_stale(S, io);
  if (!S->sd_up) mount(S, io);  /* the card is tried again at every row */
  if (!S->sd_up) return;
  if (S->segments) {
    flush_chunk(S, io, start);
    S->chunk_ms = io->millis(io->ctx) - start;
    if (S->chunk_n) S->chunks++;
    if (S->chunk_ms > S->chunk_ms_max) S->chunk_ms_max = S->chunk_ms;
  }
  if (S->segments) return;
  if (files || S->dropped != S->noted) {  /* the ring is empty again, or lines were lost without it */
    char text[96];
    snprintf(text, sizeof(text), "%lu lines copied from the buffer to the card in order; %lu given up",
             (unsigned long)S->flushed_run, (unsigned long)S->dropped);
    notice(S, "ring_flushed", text);
    S->noted = S->dropped;
    S->waiting = S->flushed_run = 0;
    S->full_noted = S->lost_noted = 0;
  }
  if (S->dropped && S->told == S->dropped) {  /* a row on the card has the count: from 0 again */
    S->dropped = S->told = S->noted = 0;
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
  find_ring(S, io);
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
