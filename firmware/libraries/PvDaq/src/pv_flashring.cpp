#include "pv_flashring.h"

#include <dirent.h>
#include <errno.h>
#include <esp_attr.h>
#include <esp_littlefs.h>
#include <esp_partition.h>
#include <esp_system.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

static const char PARTITION[] = "spiffs";
static const char DIR_PATH[] = "/littlefs/ring";   // LittleFS is mounted at /littlefs
// The state file has a folder of its own. Each save writes its folder's list of files again: the
// one of the segments is long when the buffer is full, and the one of the top folder stands in
// the blocks without which nothing can be mounted.
static const char STATE_DIR[] = "/littlefs/state";
static const char STATE_PATH[] = "/littlefs/state/state.txt";
static const char STATE_TMP[] = "/littlefs/state/state.tmp";
static const char STATE_OLD[] = "/littlefs/ring/state.txt";  // where it was until Dec 2026

// LittleFS can stop the board itself: with an assert or, if the flash is damaged in the wrong
// place, with a division by zero at every mount. That is restart after restart, and no row stored,
// not even on the card. These words are kept over a restart (not over a power cut) and count the
// runs in a row that ended inside a call of LittleFS soon after their start. From STOPS_FORMAT
// of them on it is formatted before the mount; from STOPS_GIVE_UP on it is left alone.
struct Kept {
  uint32_t magic, inside, since_ms, stops;
};
RTC_NOINIT_ATTR static volatile Kept kept;
static const uint32_t KEPT_MAGIC = 0x4E4C4653;  // "NLFS": the words were written by us
static const uint32_t STOPS_FORMAT = 3, STOPS_GIVE_UP = 6, SOON_MS = 600000;

// While one of these lives, the program is inside LittleFS.
struct InLittleFS {
  InLittleFS() {
    kept.since_ms = millis();
    kept.inside = 1;
  }
  ~InLittleFS() { kept.inside = 0; }
};

// Once per start: did the run before it end inside LittleFS, soon after its own start?
static void countStops() {
  const esp_reset_reason_t why = esp_reset_reason();
  const bool crash = why == ESP_RST_PANIC || why == ESP_RST_INT_WDT || why == ESP_RST_TASK_WDT || why == ESP_RST_WDT;
  const bool again = crash && kept.magic == KEPT_MAGIC && kept.inside && kept.since_ms < SOON_MS;
  kept.stops = again ? kept.stops + 1 : 0;
  kept.magic = KEPT_MAGIC;
  kept.inside = 0;
}

void PvFlashRing::segPath(char *out, size_t size, uint32_t seq) {
  snprintf(out, size, "%s/%08lu.seg", DIR_PATH, (unsigned long)seq);
}

// Is there a LittleFS on the flash, or does the flash not answer? The name stands in the first two blocks.
static bool mayHoldRows() {
  const esp_partition_t *p = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_ANY, PARTITION);
  char name[8];
  for (size_t at = 8; p && at < 2 * 4096; at += 4096) {
    if (esp_partition_read(p, at, name, sizeof(name)) != ESP_OK || memcmp(name, "littlefs", sizeof(name)) == 0) return true;
  }
  return false;
}

bool PvFlashRing::begin() {
  static bool started = false;
  if (!started) {
    started = true;
    countStops();
    if (kept.stops >= STOPS_FORMAT && kept.stops < STOPS_GIVE_UP) {
      InLittleFS in;
      if (esp_littlefs_format(PARTITION) == ESP_OK) {
        formatted = "it stopped the board 3 times in a row: what waited in it is lost";
      }
    }
  }
  if (kept.stops >= STOPS_GIVE_UP) return setStatus(PvStatus::NotFound, "not used: it stops the board");
  InLittleFS in;
  if (!LittleFS.begin(false)) {
    // A format erases the waiting rows. So only if there is no LittleFS yet, or if it could
    // not be mounted MOUNT_TRIES times in a row (range() tries again at every row).
    const bool rows = mayHoldRows();
    if (rows && ++failed_mounts_ < MOUNT_TRIES) return setStatus(PvStatus::NotFound, "mount failed");
    if (!LittleFS.begin(true)) return setStatus(PvStatus::NotFound, "mount and format failed");
    formatted = rows ? "it could not be mounted 30 times in a row: what waited in it is lost"
                     : "it held no LittleFS (first use)";
  }
  failed_mounts_ = 0;
  static const char *const DIRS[] = {DIR_PATH, STATE_DIR};
  struct stat st;
  for (const char *dir : DIRS) {
    mkdir(dir, 0777);                // "already exists" is fine
    if (stat(dir, &st) != 0) return setStatus(PvStatus::ReadError, "cannot create its folders");
  }
  if (stat(STATE_PATH, &st) != 0) rename(STATE_OLD, STATE_PATH);  // nothing there: fine
  read();
  return setStatus(PvStatus::Ok, formatted ? "formatted" : "");
}

bool PvFlashRing::read() {
  InLittleFS in;
  totalBytes = LittleFS.totalBytes();
  usedBytes = LittleFS.usedBytes();
  return true;
}

int PvFlashRing::range(uint32_t *first, uint32_t *last) {
  if (!ok() && !begin()) return -1;
  InLittleFS in;
  DIR *d = opendir(DIR_PATH);
  if (!d) return -1;
  bool any = false;
  struct dirent *e;
  while (errno = 0, (e = readdir(d)) != nullptr) {  // errno alone tells a read error from the end of the list
    unsigned long seq;
    char ext[8];
    if (sscanf(e->d_name, "%8lu.%3s", &seq, ext) != 2 || strcmp(ext, "seg") != 0) continue;
    if (!any || seq < *first) *first = (uint32_t)seq;
    if (!any || seq > *last) *last = (uint32_t)seq;
    any = true;
  }
  const bool cut = errno != 0;
  closedir(d);
  return cut ? -1 : any ? 1 : 0;
}

int32_t PvFlashRing::size(uint32_t seq) {
  char path[48];
  struct stat st;
  segPath(path, sizeof(path), seq);
  if (!ok()) return -2;
  InLittleFS in;
  if (stat(path, &st) == 0) return (int32_t)st.st_size;
  return errno == ENOENT ? -1 : -2;
}

int PvFlashRing::append(uint32_t seq, const char *data, size_t n) {
  if (!ok()) return 0;
  InLittleFS in;
  char path[48];
  segPath(path, sizeof(path), seq);
  FILE *f = fopen(path, "a");
  bool good = f && fwrite(data, 1, n, f) == n;
  good = good && fflush(f) == 0;
  good = good && fsync(fileno(f)) == 0;  // LittleFS commits the file here
  int why = good ? 0 : errno;            // of the step that failed
  if (f && fclose(f) != 0 && good) {
    good = false;
    why = errno;
  }
  return good ? 1 : why == ENOSPC ? -1 : 0;
}

int PvFlashRing::readAt(uint32_t seq, uint32_t off, char *buf, size_t n) {
  if (!ok()) return -1;
  InLittleFS in;
  char path[48];
  segPath(path, sizeof(path), seq);
  FILE *f = fopen(path, "r");
  if (!f) return -1;
  size_t got = 0;
  bool good = fseek(f, (long)off, SEEK_SET) == 0;
  if (good) {
    got = fread(buf, 1, n, f);
    good = !ferror(f);
  }
  fclose(f);
  return good ? (int)got : -1;
}

int32_t PvFlashRing::countLines(uint32_t seq, uint32_t off) {
  if (!ok()) return -1;
  InLittleFS in;
  char path[48], buf[256];
  segPath(path, sizeof(path), seq);
  FILE *f = fopen(path, "r");
  if (!f) return -1;
  int32_t lines = 0;
  bool good = fseek(f, (long)off, SEEK_SET) == 0;
  for (size_t got = 1; good && got > 0;) {
    got = fread(buf, 1, sizeof(buf), f);
    for (size_t k = 0; k < got; k++) lines += buf[k] == '\n';
    good = !ferror(f);
  }
  fclose(f);
  return good ? lines : -1;
}

bool PvFlashRing::remove(uint32_t seq) {
  if (!ok()) return false;
  InLittleFS in;
  char path[48];
  segPath(path, sizeof(path), seq);
  return unlink(path) == 0;
}

bool PvFlashRing::save(const char *text) {
  if (!ok()) return false;
  InLittleFS in;
  FILE *f = fopen(STATE_TMP, "w");
  if (!f) return false;
  const size_t n = strlen(text);
  bool good = fwrite(text, 1, n, f) == n;
  good = good && fflush(f) == 0;
  good = good && fsync(fileno(f)) == 0;  // a write that fails in fclose() would leave the file open for good
  good = (fclose(f) == 0) && good;
  if (!good) {
    unlink(STATE_TMP);
    return false;
  }
  if (rename(STATE_TMP, STATE_PATH) != 0) {
    unlink(STATE_TMP);
    return false;
  }
  return true;
}

int PvFlashRing::load(char *buf, size_t n) {
  if (!ok()) return -1;
  InLittleFS in;
  FILE *f = fopen(STATE_PATH, "r");
  if (!f) return -1;
  const size_t got = fread(buf, 1, n, f);
  const bool good = !ferror(f);
  fclose(f);
  return good ? (int)got : -1;
}
