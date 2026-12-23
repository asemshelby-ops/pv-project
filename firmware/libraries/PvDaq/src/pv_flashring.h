// The ESP32's own flash as a small file system (LittleFS, on the partition the default
// 4 MB layout calls "spiffs": 1.4 MB), used by the logger for ONE thing: the ring buffer
// that holds rows while the microSD card is away (pv_store_logic.c decides what goes in
// and out; this file only reads and writes the segment files it asks for).
// Files: /ring/NNNNNNNN.seg (segment number, 8 digits) and /state/state.txt.
// Like the card driver, it uses the C file functions so that a failed write is seen.
#pragma once
#include <LittleFS.h>
#include "pv_device.h"

class PvFlashRing : public PvDevice {
 public:
  // Mounts the partition. It is formatted, and `formatted` says why, if it holds no LittleFS
  // (first boot, or an old SPIFFS image), if it could not be mounted MOUNT_TRIES times in a
  // row, or if LittleFS stopped the board three times in a row soon after its start. After six
  // such stops it is not used any more until the next power-on. This is the internal flash
  // only: nothing here can touch the microSD card.
  bool begin() override;
  bool read() override;            // refreshes totalBytes / usedBytes
  const char *name() const override { return "LittleFS ring"; }

  // 1 = segments exist, 0 = none, -1 = no answer. A flash that is not mounted is tried again.
  int range(uint32_t *first, uint32_t *last);
  int32_t size(uint32_t seq);                       // bytes; -1 = no such segment, -2 = no answer
  int append(uint32_t seq, const char *data, size_t n);  // 1 = written, 0 = refused, -1 = refused: no room
  int readAt(uint32_t seq, uint32_t off, char *buf, size_t n);   // count; -1 = error
  int32_t countLines(uint32_t seq, uint32_t off);   // line feeds from byte off on; -1 = error
  bool remove(uint32_t seq);
  bool save(const char *text);                      // the state file, replaced as a whole
  int load(char *buf, size_t n);                    // its length; -1 = none, or no answer

  const char *formatted = nullptr;                  // why, until the logger has told it
  size_t totalBytes = 0, usedBytes = 0;

 private:
  static constexpr int MOUNT_TRIES = 30;            // one per row: 5 minutes
  static void segPath(char *out, size_t size, uint32_t seq);
  int failed_mounts_ = 0;
};
