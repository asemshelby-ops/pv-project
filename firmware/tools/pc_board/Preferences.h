// The ESP32's key-value store in flash (NVS), as a folder with one file per key. Like the real
// one: a value is there after a reset, a missing key or one of another type gives the default,
// a put returns the number of bytes stored (0 = failed), and a power cut during a put leaves the
// old value.
#pragma once
#include "drivers.h"

class Preferences {
 public:
  bool begin(const char *, bool) { return open_ = board.nvs_ok != 0; }
  bool isKey(const char *k) { return open_ && pcSize(path(k)) >= 0; }
  int8_t getChar(const char *k, int8_t d = 0) { return get<int8_t>(k, d); }
  uint8_t getUChar(const char *k, uint8_t d = 0) { return get<uint8_t>(k, d); }
  uint32_t getUInt(const char *k, uint32_t d = 0) { return get<uint32_t>(k, d); }
  size_t putChar(const char *k, int8_t v) { return put(k, &v, sizeof(v)); }
  size_t putUChar(const char *k, uint8_t v) { return put(k, &v, sizeof(v)); }
  size_t putUInt(const char *k, uint32_t v) { return put(k, &v, sizeof(v)); }
  size_t putBytes(const char *k, const void *v, size_t n) { return put(k, v, n); }
  size_t getBytes(const char *k, void *v, size_t n) {
    const std::string t = open_ ? pcRead(path(k)) : "";
    if (t.empty() || t.size() > n) return 0;
    memcpy(v, t.data(), t.size());
    return t.size();
  }

 private:
  static std::string path(const char *k) { return board.dir + "/nvs/" + k; }
  template <class T> T get(const char *k, T d) {
    T v;
    return getBytes(k, &v, sizeof(v)) == sizeof(v) ? v : d;
  }
  size_t put(const char *k, const void *v, size_t n) {
    if (!open_ || !board.nvs_write_ok) return 0;
    board.pass_us(3000);
    if (board.nvs_write_ok < 0) return n;
    std::filesystem::remove(path(k));
    return pcAppend(path(k), (const char *)v, n) ? n : 0;
  }
  bool open_ = false;
};
