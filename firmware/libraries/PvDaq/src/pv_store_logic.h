/* Where a line of the logger goes: to the microSD card, or, while the card is missing or
 * a write fails, into a ring buffer on the ESP32's own flash (LittleFS), from which it is
 * copied to the card, in order, when the card is back. Plain C99, no Arduino: compiled
 * into the logger and, on the PC, into tests/test_logger_robustness.py with a FAKE card
 * and a FAKE flash that can be removed or told to fail.
 *
 * The rules (task of 2026-11-21):
 *   - the card is tried again at every row (pvstore_service);
 *   - while anything waits in the ring, NEW lines go to the ring too, so the lines of a
 *     file reach the card in the order they were made;
 *   - a line is on the card exactly once: before a line whose earlier write failed (or
 *     the first one after a restart) is written again, the end of its file is read, and
 *     if the line is already there it is not written a second time;
 *   - a write that was cut off leaves a fragment without a line end: the next write
 *     starts on a fresh line, so the fragment cannot join a good row, and the fragment does
 *     not count as the row (tail_has);
 *   - ring full, or the flash says it is full: the OLDEST segment (32 records) is given up,
 *     and counted, but not while the card is up: the segment is on its way to it. A flash
 *     that refuses a line for another reason costs that line at most, never the waiting
 *     ones, and one that answers nothing for a while costs nothing that waits: a segment is
 *     given up only if the flash can remove it or save the place behind it, no second one
 *     is given up for room if the one before is still there, and a segment that cannot be
 *     read is given up only if the flash can read another file;
 *   - the first line after a restart starts a new segment, because the last one may end in a
 *     cut line. With more than 8 segments it goes on in the last one if that ends in a whole
 *     line, so that restarts do not use up the segments;
 *   - the count of the lines given up is on the flash before the segment goes, and stays
 *     there until a row on the card has said it;
 *   - a segment that is done with but cannot be removed is removed at a later row: it takes
 *     room, and after a restart it could be copied to the card once more;
 *   - a flash that gives no answer at the start is asked again at every row;
 *   - a line the ring does not take goes to the card at once if the card is up, ahead of
 *     the older lines: out of order, but kept;
 *   - an outage of the card ends with the first line that reaches it, not with a mount (a
 *     card can mount and still refuse every write): one sd_lost and one sd_back each;
 *   - one damaged file does not hold up the others: when the card refuses a line for
 *     /NAME.csv PVSTORE_FILE_TRIES times in a row, the line goes to /NAME_2.csv, and so do
 *     the next ones for that file (event file_bad). If that is refused too it is the card,
 *     not the file, and /NAME.csv is tried again. The PC programs read both files;
 *   - the card is never formatted. Only the internal flash is, by its driver: at the first
 *     start, and if it cannot be mounted for 5 minutes or stops the board again and again.
 *
 * The ring is a row of segment files, each written by appending only (LittleFS appends
 * cheaply but rewrites a file to change its middle). A small state file holds the place
 * of the oldest record not yet on the card and the number given up. Everything is on
 * flash, so records survive a watchdog reset or a power cut.
 */
#ifndef PV_STORE_LOGIC_H
#define PV_STORE_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PVSTORE_LINE_MAX 400       /* longest line, terminator included (= PVLOG_LINE_MAX) */
#define PVSTORE_PATH_MAX 20        /* "/YYYYMMDD.csv" */
#define PVSTORE_REC_MAX 440        /* one ring record: kind, key length, path, line */
#define PVSTORE_WORK_MAX 1024      /* header block + line, written in one append */
#define PVSTORE_SEG_RECORDS 32     /* records per segment file (5 min 20 s of rows) */
#define PVSTORE_MAX_SEGMENTS 128   /* 4096 records, 11.4 h of rows; above 255 bytes each the 1.4 MB flash is full first (10 h) */
/* The copy of the ring back to the card goes in CHUNKS, one per row (pvstore_service), so
 * a full ring never holds one loop pass near the watchdog (30 s, 15 s with
 * the load). A chunk is at most FLUSH_MAX records and FLUSH_BUDGET_MS of time (the mount
 * attempt of the row included): a record is started only if the time used so far PLUS
 * the slowest record of this chunk still fits in the budget; the first record of a chunk
 * may always start, so the copy never stops for good. A chunk therefore ends within the
 * budget unless one record is slower than every record before it (a card that stalls);
 * it then overshoots by less than that record's own time, which the card driver's
 * time-outs bound, and the stall, now the slowest record, ends the chunk. A card that is
 * slow on every write still gets budget / its write time records per row. The rest waits
 * for the next rows. */
#define PVSTORE_FLUSH_MAX 64       /* records copied to the card per row, at the most */
#define PVSTORE_FLUSH_BUDGET_MS 1000
#define PVSTORE_FILE_TRIES 6       /* refusals of a file in a row before /NAME_2.csv is tried (1 min) */
#define PVSTORE_NOTICES 6
#define PVSTORE_NOTICE_MAX 112

enum { PVK_ROW = 0, PVK_EVENT = 1, PVK_MARKER = 2, PVK_CTRL = 3, PVK_COUNT = 4 };   /* kinds of line;
                                  PVK_CTRL: /ctrl_events.csv of the control loop (PROPOSAL) */
enum { PVSTORE_LOST = 0, PVSTORE_SD = 1, PVSTORE_SD_RETRY = 2, PVSTORE_RING = 3 };

/* The driver table. Every function returns within its driver's own time-outs. */
typedef struct {
  void *ctx;
  uint32_t (*millis)(void *ctx);
  /* microSD card (FAT). path = "/name.csv". No function here may format the card. */
  int (*sd_mount)(void *ctx);                                  /* 1 = a card is mounted */
  int32_t (*sd_size)(void *ctx, const char *path);             /* bytes; -1 no such file; -2 error */
  int (*sd_append)(void *ctx, const char *path, const char *data, int n);  /* 1 = all n bytes are ON the card */
  int (*sd_tail)(void *ctx, const char *path, char *buf, int n);           /* last <= n bytes; count, -1 error */
  /* ring segments on the internal flash, named by their number */
  int (*fs_range)(void *ctx, uint32_t *first, uint32_t *last); /* 1 = segments exist, 0 = none, -1 = flash unusable */
  int32_t (*fs_size)(void *ctx, uint32_t seq);                 /* bytes; -1 no such segment; -2 no answer */
  int (*fs_append)(void *ctx, uint32_t seq, const char *data, int n);      /* 1 = written; 0 = refused; -1 = flash full */
  int (*fs_read)(void *ctx, uint32_t seq, uint32_t off, char *buf, int n); /* count, -1 error */
  int32_t (*fs_lines)(void *ctx, uint32_t seq, uint32_t off);  /* line feeds from byte off on; -1 error */
  int (*fs_remove)(void *ctx, uint32_t seq);
  int (*fs_save)(void *ctx, const char *text);                 /* the state file, replaced whole */
  int (*fs_load)(void *ctx, char *buf, int n);                 /* its text; length, -1 none */
  void (*log)(void *ctx, const char *text);                    /* a '#' line on Serial */
} pvstore_io_t;

typedef struct {
  const char *header[PVK_COUNT];   /* first line(s) of a file of each kind */
  uint8_t sd_up;                   /* the card answered at the last attempt */
  uint8_t sd_out;                  /* no line has reached it since the last failure */
  uint8_t mount_used;              /* the one mount attempt of this row is spent */
  uint8_t head_suspect;            /* the next card write may repeat a line already there */
  uint8_t ring_ok;                 /* the flash is usable */
  uint8_t last_torn;               /* the newest segment may end in a fragment: start another */
  uint8_t next_used;               /* a refused line may have left a file under the next number */
  uint8_t place_old;               /* the last save of the place failed: tried again at every row */
  uint8_t stale;                   /* files that are done with could not be removed: likewise */
  uint8_t full_noted, lost_noted;  /* "ring_full" / "ring_error" were reported this outage */
  uint8_t ring_noted;              /* "ring_error" for a flash that gave no answer, since boot */
  uint8_t read_errors;             /* flash reads of the oldest record that failed in a row */
  char seen[PVK_COUNT][PVSTORE_PATH_MAX];  /* file of each kind written since boot */
  char bad[PVK_COUNT][PVSTORE_PATH_MAX];   /* file of each kind that goes on in /NAME_2.csv */
  uint8_t refused[PVK_COUNT];              /* lines of each kind the card refused in a row */
  uint8_t cut[PVK_COUNT];                  /* the last one was refused: the file may end in a part of it */
  uint32_t told, noted;            /* `dropped` as the newest row on the card, and "ring_flushed", have it */
  uint32_t first_seq, last_seq, next_seq, segments;
  uint32_t first_off, first_done;  /* oldest waiting record: byte offset, records before it */
  int32_t last_size;               /* bytes in the newest segment */
  uint8_t seg_n[PVSTORE_MAX_SEGMENTS];     /* records in each live segment (seq % MAX) */
  uint32_t waiting;                /* records in the ring, not yet on the card */
  uint32_t dropped;                /* given up in this outage, until a row on the card says it (kept on flash) */
  uint32_t flushed_run;            /* copied to the card since the ring was last empty */
  uint32_t n_card, n_ring, n_flushed, n_dropped, n_dedup, n_mounts;   /* since boot */
  uint32_t chunk_ms, chunk_n;      /* the last chunk: its time (mount included), its records */
  uint32_t chunk_ms_max, chunks;   /* the longest chunk since boot; chunks with a record */
  char notice[PVSTORE_NOTICES][PVSTORE_NOTICE_MAX];
  uint32_t notice_head, notice_count;
  char rec[PVSTORE_REC_MAX + 8];
  char work[PVSTORE_WORK_MAX];
} pvstore_t;

/* header_row is written at the top of a row file and again before the first row each
 * boot writes to it; the other two only at the top of a new file. The strings must stay
 * valid (they are not copied). */
void pvstore_init(pvstore_t *S, const char *header_row, const char *header_event,
                  const char *header_marker);
/* The header of one more kind (PVK_CTRL), after pvstore_init; "" until it is set. */
void pvstore_set_header(pvstore_t *S, int kind, const char *header);

/* At boot: finds what an earlier run left in the ring, and mounts the card. */
void pvstore_begin(pvstore_t *S, const pvstore_io_t *io);

/* Once per row, before the row is stored: if the card is down, ONE attempt to mount it;
 * if it is up, copies ONE CHUNK of waiting records to it, oldest first (see FLUSH_*). */
void pvstore_service(pvstore_t *S, const pvstore_io_t *io);

/* Stores one line (no line end). key_len: how many leading characters identify the
 * record when the end of the file is checked for it; 0 = the whole line.
 * Returns PVSTORE_SD, PVSTORE_SD_RETRY (after one re-mount), PVSTORE_RING or PVSTORE_LOST. */
int pvstore_put(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                const char *line, int key_len);

/* The steps of pvstore_put, for a caller whose line text depends on the outcome (the
 * row's status bits): */
int pvstore_direct(const pvstore_t *S);          /* card up and nothing waiting */
int pvstore_try_card(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                     const char *line, int key_len);       /* 1 = on the card */
int pvstore_remount(pvstore_t *S, const pvstore_io_t *io); /* 1 = card up again */
int pvstore_buffer(pvstore_t *S, const pvstore_io_t *io, int kind, const char *path,
                   const char *line, int key_len);         /* 1 = in the ring */
void pvstore_lost(pvstore_t *S, const pvstore_io_t *io);   /* neither took it: counts the line */

/* What happened, for /events.csv: "event", "detail". 1, or 0 if there is nothing. */
int pvstore_next_notice(pvstore_t *S, char *event, int event_size, char *detail, int detail_size);

uint32_t pvstore_waiting(const pvstore_t *S);
uint32_t pvstore_dropped(const pvstore_t *S);

/* For the PC tests. */
uint32_t pvstore_sizeof(void);
uint32_t pvstore_io_sizeof(void);
uint32_t pvstore_get(const pvstore_t *S, const char *what);

#ifdef __cplusplus
}
#endif
#endif
