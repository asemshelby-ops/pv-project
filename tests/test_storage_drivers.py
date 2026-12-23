"""The two drivers under the logger's store, pv_flashring.cpp and pv_sdcard.cpp: the real files, compiled with
small fakes of the ESP32's file functions, partition functions and SD library, each of which can fail. The store's
own rules are in tests/test_logger_field_faults.py. The fakes answer as the sources of core 3.3.8 do."""
import errno
import subprocess
import sys

import pytest

from firmware.tools import pc_board

pytestmark = [pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++"),
              pytest.mark.skipif(sys.platform == "win32", reason="the drivers use the POSIX functions of the ESP32")]

FAKES = {
    "Arduino.h": """
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
inline void delay(int) {}
inline uint32_t now_ms;
inline uint32_t millis() { return now_ms; }
""",
    # -- the internal flash. Every file function works in the folder `root`; the one called `fails` sets errno to `why`,
    # and in the one called `stops` the board stops.
    "files.h": """
#pragma once
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
inline std::string root;
inline const char *fails = "", *stops = "";
inline int why, after;                       // it works `after` times first
inline void (*stop)();
inline bool bad(const char *what) {
  if (!strcmp(what, stops)) stop();
  if (strcmp(what, fails) || after-- > 0) return false;
  errno = why;
  return true;
}
inline std::string pc(const char *p) { return root + p; }
inline FILE *fopen_(const char *p, const char *m) { return bad("fopen") ? nullptr : fopen(pc(p).c_str(), m); }
inline int fsync_(int fd) { return bad("fsync") ? -1 : fsync(fd); }
inline int stat_(const char *p, struct stat *s) { return bad("stat") ? -1 : stat(pc(p).c_str(), s); }
inline struct dirent *readdir_(DIR *d) { return bad("readdir") ? nullptr : readdir(d); }
inline int unlink_(const char *p) { return bad("unlink") ? -1 : unlink(pc(p).c_str()); }
#define fopen(p, m) fopen_(p, m)
#define fsync(f) fsync_(f)
#define stat(p, s) stat_(p, s)
#define readdir(d) readdir_(d)
#define opendir(p) opendir(pc(p).c_str())
#define mkdir(p, m) mkdir(pc(p).c_str(), m)
#define unlink(p) unlink_(p)
#define rename(a, b) rename(pc(a).c_str(), pc(b).c_str())
""",
    "LittleFS.h": """
#pragma once
#include <cstddef>
struct FakeLittleFS {
  int mounts_fail = 0, formats = 0;
  bool begin(bool format) { return bad("mount"), format ? (formats++, true) : mounts_fail-- <= 0; }
  size_t totalBytes() { return bad("info"); }
  size_t usedBytes() { return 0; }
};
inline FakeLittleFS LittleFS;
""",
    "esp_littlefs.h": """
#pragma once
inline int (*format_unmounted)(const char *);
inline int esp_littlefs_format(const char *name) { return format_unmounted(name); }
""",
    "esp_attr.h": '#pragma once\n#define RTC_NOINIT_ATTR __attribute__((section("kept_words")))\n',
    "esp_system.h": """
#pragma once
typedef enum { ESP_RST_UNKNOWN, ESP_RST_POWERON, ESP_RST_EXT, ESP_RST_SW, ESP_RST_PANIC, ESP_RST_INT_WDT, ESP_RST_TASK_WDT,
               ESP_RST_WDT, ESP_RST_DEEPSLEEP, ESP_RST_BROWNOUT } esp_reset_reason_t;
inline esp_reset_reason_t reset_reason = ESP_RST_POWERON;
inline esp_reset_reason_t esp_reset_reason() { return reset_reason; }
""",
    "esp_partition.h": """
#pragma once
#include <cstring>
enum { ESP_OK, ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_ANY };
struct esp_partition_t {};
inline char flash_[2][16];                   // the first bytes of the first two blocks
inline bool flash_silent;
inline const esp_partition_t *esp_partition_find_first(int, int, const char *name) {
  static esp_partition_t p;
  return strcmp(name, "spiffs") ? nullptr : &p;
}
inline int esp_partition_read(const esp_partition_t *, size_t at, void *to, size_t n) {
  memcpy(to, flash_[at / 4096] + at % 4096, n);
  return flash_silent ? -1 : ESP_OK;
}
""",
    # -- the card: 8 blocks. A refused write is reported as done, as by the SD library of core 3.3.8.
    "SPI.h": "#pragma once\nstruct FakeSpi { void begin(int, int, int, int) {} };\ninline FakeSpi SPI;\n",
    "ff.h": "#pragma once\n#include <stdint.h>\ntypedef uint8_t BYTE, DSTATUS;\ntypedef uint32_t DWORD;\ntypedef unsigned UINT;\n",
    "diskio_impl.h": """
#pragma once
typedef enum { RES_OK, RES_ERROR } DRESULT;
typedef struct {
  DSTATUS (*init)(BYTE);
  DSTATUS (*status)(BYTE);
  DRESULT (*read)(BYTE, BYTE *, uint32_t, UINT);
  DRESULT (*write)(BYTE, const BYTE *, uint32_t, UINT);
  DRESULT (*ioctl)(BYTE, BYTE, void *);
} ff_diskio_impl_t;
int ff_diskio_get_drive(BYTE *drive);
void ff_diskio_register(BYTE drive, const ff_diskio_impl_t *functions);
""",
    "SD.h": """
#pragma once
#include <stdint.h>
enum { CARD_NONE, CARD_MMC, CARD_SD, CARD_SDHC };
struct FakeSd {
  int mounts_fail = 0;
  template <class S> bool begin(int, S &, uint32_t, const char *, int, bool) { return mounts_fail-- <= 0; }
  void end() {}
  int cardType() { return CARD_SDHC; }
  uint64_t cardSize() { return 4ull << 30; }
};
inline FakeSd SD;
""",
}


def answers(folder, driver, program):
    """Compiles the driver with this program and returns what it prints, line by line."""
    for name, text in FAKES.items():
        (folder / name).write_text(text)
    (folder / "main.cpp").write_text(program)
    pc_board.run([pc_board.find_gxx(), "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{folder}", f"-I{pc_board.SRC}",
                  *(["-include", "files.h"] if driver == "pv_flashring.cpp" else []),
                  str(folder / "main.cpp"), str(pc_board.SRC / driver), "-o", str(folder / "a.out")])
    done = subprocess.run([str(folder / "a.out"), str(folder)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def test_what_the_flash_driver_answers_when_a_file_function_fails(tmp_path):
    """The store gives up waiting rows only for "the flash is full", so this must not be mixed up with an error; and an
    error in the middle of the list of files is not its end."""
    got = answers(tmp_path, "pv_flashring.cpp", r"""
#include "pv_flashring.h"
static PvFlashRing ring;
template <class F> void with(const char *name, int error, F call, int works = 0) {
  fails = name, why = error, after = works;
  errno = EIO;                                             // left over from something else
  const long answer = (long)call();
  fails = "";
  printf("%ld\n", answer);
}
int main(int, char **v) {
  root = v[1];
  uint32_t a = 0, b = 0;
  char text[48] = "";
  printf("%d ", ring.begin());                             // its folders cannot be made
  mkdir("/littlefs", 0777);
  mkdir("/littlefs/ring", 0777);
  FILE *f = fopen("/littlefs/ring/state.txt", "w");       // where an older logger left it
  fputs("7 8 9", f);
  fclose(f);
  printf("%d ", ring.range(&a, &b));                       // tried again
  printf("%d ", ring.load(text, 47));
  printf("%s\n", text);
  with("", 0, [&] { return ring.range(&a, &b); });
  with("", 0, [&] { return ring.append(3, "one\n", 4); });
  with("fsync", ENOSPC, [&] { return ring.append(3, "two\n", 4); });
  with("fopen", ENOSPC, [&] { return ring.append(4, "two\n", 4); });
  with("fsync", EIO, [&] { return ring.append(3, "two\n", 4); });
  with("fopen", EIO, [&] { return ring.append(4, "two\n", 4); });
  with("", 0, [&] { return ring.append(5, "three\n", 6); });
  with("", 0, [&] { return ring.range(&a, &b) * 100 + a * 10 + b; });
  with("readdir", EIO, [&] { return ring.range(&a, &b); });
  with("readdir", EIO, [&] { return ring.range(&a, &b); }, 3);
  with("", 0, [&] { return ring.size(5); });
  with("", 0, [&] { return ring.size(6); });
  with("stat", EIO, [&] { return ring.size(5); });
  with("", 0, [&] { return ring.save("1 2 3"); });
  with("fsync", EIO, [&] { return ring.save("4 5 6"); });
  printf("%d ", ring.load(text, 47));
  printf("%s\n", text);
}
""")
    full, refused, error = "-1", "0", "-1"
    assert got == ["0 0 5 7 8 9", "0", "1", full, full, refused, refused, "1", "135", error, error,
                   "6", "-1", "-2", "1", "0", "5 1 2 3"]
    assert {errno.ENOSPC, errno.EIO} == {28, 5}              # as on the ESP32


def test_when_the_flash_is_formatted(tmp_path):
    """Formatting erases the rows that wait. A flash that is blank is formatted at once (the first start); one that has a
    LittleFS, or that does not answer, only when 30 mounts in a row have failed."""
    got = answers(tmp_path, "pv_flashring.cpp", r"""
#include <esp_partition.h>
#include "pv_flashring.h"
static void starts(const char *first, const char *second, bool silent, int failures) {
  root = "/nowhere";
  memset(flash_, 0xFF, sizeof(flash_));
  memcpy(flash_[0] + 8, first, strlen(first));
  memcpy(flash_[1] + 8, second, strlen(second));
  flash_silent = silent;
  LittleFS = FakeLittleFS();
  LittleFS.mounts_fail = failures;
  PvFlashRing ring;
  uint32_t a, b;
  int rows = 0;
  ring.begin();
  while (!LittleFS.formats && rows < 100) ring.range(&a, &b), rows++;
  printf("%d %d %s\n", LittleFS.formats, rows, !ring.formatted ? "" : strstr(ring.formatted, "lost") ? "lost" : "first use");
}
int main() {
  starts("", "", false, 1000);
  starts("littlefs", "", false, 1000);
  starts("", "littlefs", false, 1000);
  starts("", "", true, 1000);
  starts("littlefs", "littlefs", false, 29);
}
""")
    assert got == ["1 0 first use", "1 29 lost", "1 29 lost", "1 29 lost", "0 100 "]


def test_a_flash_that_stops_the_board_again_and_again_is_formatted(tmp_path):
    """LittleFS divides by zero when it mounts a flash that is damaged in a certain way: the logger would start again and
    again, and store nothing, not even on the card. After three such stops in a row it formats without a mount, and after
    six it leaves the flash alone. X = the board stopped, F = formatted, . = the flash is used, - = it is not used."""
    got = answers(tmp_path, "pv_flashring.cpp", r"""
#include <algorithm>
#include <esp_littlefs.h>
#include <esp_system.h>
#include <functional>
#include <sys/mman.h>
#include <sys/wait.h>
#include "pv_flashring.h"
extern char __start_kept_words[], __stop_kept_words[];
static struct Kept { char words[64]; bool damaged, for_good, refuses; } *kept;  // what outlives a restart
static size_t bytes() { return __stop_kept_words - __start_kept_words; }
static void restart(int code) { memcpy(kept->words, __start_kept_words, bytes()); fflush(stdout); _exit(code); }
typedef std::function<void(PvFlashRing &)> Use;

// One start of the board, which stops in the function `in` of the mount or, with `use`, in that call after the start.
static void start(esp_reset_reason_t reason, const char *in = "", uint32_t at_ms = 5000, Use use = nullptr) {
  fflush(stdout);
  if (!fork()) {
    memcpy(__start_kept_words, kept->words, bytes());
    reset_reason = reason, now_ms = at_ms;
    stop = [] { printf("X"); restart(1); };
    format_unmounted = [](const char *name) {
      if (!strcmp(name, "spiffs") && !kept->for_good) kept->damaged = false, stops = "";
      return kept->refuses ? -1 : 0;
    };
    stops = kept->damaged ? "mount" : use ? "" : in;
    PvFlashRing ring;
    uint32_t a, b;
    ring.begin();
    stops = kept->damaged ? "mount" : in;
    if (use) use(ring);
    stops = kept->damaged ? "mount" : "";
    for (int k = 0; k < 100; k++) ring.range(&a, &b);
    printf(ring.formatted ? "F" : ring.ok() ? "." : "-");
    restart(0);                                            // for another reason
  }
  wait(nullptr);
}
static void power_on(bool damaged = false, bool for_good = false, bool refuses = false) {
  if (kept->words[0]) puts("");
  std::fill_n((uint32_t *)kept->words, sizeof(kept->words) / 4, 7);
  kept->damaged = damaged, kept->for_good = for_good, kept->refuses = refuses;
}
int main(int, char **v) {
  root = v[1];
  mkdir("/littlefs", 0777);
  kept = (Kept *)mmap(nullptr, sizeof(Kept), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  const auto again = [](int n, esp_reset_reason_t reason, const char *in = "", uint32_t ms = 5000, Use use = nullptr) {
    while (n--) start(reason, in, ms, use);
  };
  power_on(true);                                          // a format helps
  start(ESP_RST_POWERON), again(5, ESP_RST_PANIC);
  power_on(true, true);                                    // it does not; a restart for another reason: once more
  start(ESP_RST_POWERON), again(7, ESP_RST_PANIC);
  power_on(false, false, true);                            // the flash refuses the format: nothing to tell
  again(3, ESP_RST_PANIC, "mount"), start(ESP_RST_PANIC);
  power_on();                                              // not in a row
  again(2, ESP_RST_PANIC, "mount"), start(ESP_RST_PANIC), again(2, ESP_RST_PANIC, "mount"), start(ESP_RST_PANIC);
  power_on();                                              // long runs, and one just short enough
  again(5, ESP_RST_PANIC, "mount", 600000), start(ESP_RST_PANIC), again(3, ESP_RST_PANIC, "mount", 599999), start(ESP_RST_PANIC);
  for (int k = ESP_RST_POWERON; k <= ESP_RST_BROWNOUT; k++) {  // only a crash or a watchdog says something about LittleFS
    power_on();
    again(3, (esp_reset_reason_t)k, "mount"), start((esp_reset_reason_t)k);
  }
  const struct { const char *in; Use use; } CALLS[] = {
      {"info", [](PvFlashRing &r) { r.read(); }},
      {"readdir", [](PvFlashRing &r) { uint32_t a, b; r.range(&a, &b); }},
      {"stat", [](PvFlashRing &r) { r.size(1); }},
      {"fsync", [](PvFlashRing &r) { r.append(1, "x", 1); }},
      {"fopen", [](PvFlashRing &r) { char c; r.readAt(1, 0, &c, 1); }},
      {"fopen", [](PvFlashRing &r) { r.countLines(1, 0); }},
      {"unlink", [](PvFlashRing &r) { r.remove(1); }},
      {"fsync", [](PvFlashRing &r) { r.save("1 2 3"); }},
      {"fopen", [](PvFlashRing &r) { char c[9]; r.load(c, 9); }}};
  for (auto &c : CALLS) {
    power_on();
    again(3, ESP_RST_PANIC, c.in, 5000, c.use), start(ESP_RST_PANIC);
  }
  puts("");
}
""")
    counted, not_counted = "XXXF", "XXX."
    assert got == ["XXXF..", "XXXXXX-X", "XXX.", "XX.XX.", "XXXXX.XXXF",
                   not_counted, not_counted, not_counted, counted, counted, counted, counted, not_counted, not_counted,
                   *[counted] * 9]


def test_every_block_on_the_card_is_read_back(tmp_path):
    """The SD library says "written" for a block that the card refused. The driver must notice, write it again, and say so
    if that does not help."""
    got = answers(tmp_path, "pv_sdcard.cpp", r"""
#include <cstdio>
#include <cstring>
#include "pv_sdcard.h"
#include "ff.h"
#include "diskio_impl.h"
static BYTE card[8][512], row[4][512];
static int refuse_block, refuse_times, reads_fail, writes, broken;
static const ff_diskio_impl_t *functions[4];
int ff_diskio_get_drive(BYTE *drive) { return *drive = 2, 0; }
void ff_diskio_register(BYTE drive, const ff_diskio_impl_t *f) { functions[drive] = f; }
DSTATUS ff_sd_initialize(uint8_t) { return 0; }
DSTATUS ff_sd_status(uint8_t) { return 0; }
DRESULT ff_sd_ioctl(uint8_t, uint8_t, void *) { return RES_OK; }
DRESULT ff_sd_read(uint8_t, uint8_t *to, DWORD block, UINT n) {
  if (reads_fail-- > 0) return RES_ERROR;
  memcpy(to, card[block], 512 * n);
  return RES_OK;
}
DRESULT ff_sd_write(uint8_t, const uint8_t *from, DWORD block, UINT n) {
  writes++;
  if (broken) return RES_ERROR;
  for (UINT k = 0; k < n; k++)
    if ((int)(block + k) != refuse_block || refuse_times-- <= 0) memcpy(card[block + k], from + 512 * k, 512);
  return RES_OK;
}
static void write(int block, int times, int bad_reads, int breaks) {
  static BYTE n;
  n++;
  for (int k = 0; k < 4; k++) memset(row[k], n * 4 + k, 512);
  refuse_block = block, refuse_times = times, reads_fail = bad_reads, broken = breaks, writes = 0;
  const DRESULT r = functions[2]->write(2, row[0], 3, 4);
  printf("%s %d %s\n", r == RES_OK ? "ok" : "error", writes, memcmp(card[3], row, sizeof(row)) ? "wrong" : "right");
}
int main() {
  PvSdCard sd;
  SD.mounts_fail = 1;                        // the second attempt of begin() works
  sd.begin();
  printf("%d %d\n", sd.ok(), sd.mountAttempts);
  write(0, 0, 0, 0);
  write(5, 1, 0, 0);
  write(6, 2, 0, 0);
  write(3, 1000, 0, 0);
  write(0, 0, 1, 0);
  write(0, 0, 0, 1);
}
""")
    assert got == ["1 2", "ok 1 right", "ok 2 right", "ok 3 right", "error 3 wrong", "ok 2 right", "error 1 wrong"]
