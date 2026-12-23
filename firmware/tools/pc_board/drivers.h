// Fake drivers with the interfaces of firmware/libraries/PvDaq/src/pv_*.h, as far as the logger
// uses them. pv_pump.cpp and every pv_*_logic.c are the real files.
#pragma once
#include <ctime>
#include <fstream>
#include "Arduino.h"
#include "pv_config.h"
#include "pv_device.h"

// ---- RTClib ----
struct TimeSpan {
  explicit TimeSpan(int32_t s) : s(s) {}
  int32_t s;
};
class DateTime {
 public:
  explicit DateTime(uint32_t unix_s = 0) : t_(unix_s) {
    const time_t x = (time_t)unix_s;
    c_ = *gmtime(&x);
  }
  DateTime(int y, int m, int d) : DateTime(days(y, m, d) * 86400u) {}
  int year() const { return c_.tm_year + 1900; }
  int month() const { return c_.tm_mon + 1; }
  int day() const { return c_.tm_mday; }
  int hour() const { return c_.tm_hour; }
  int minute() const { return c_.tm_min; }
  int second() const { return c_.tm_sec; }
  uint32_t unixtime() const { return t_; }
  DateTime operator+(const TimeSpan &s) const { return DateTime(t_ + (uint32_t)s.s); }

 private:
  static uint32_t days(int y, int m, int d) {  // civil date -> days since 1970-01-01
    y -= m <= 2;
    const int era = y / 400, yoe = y - era * 400;
    const int doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
    return (uint32_t)(era * 146097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719468);
  }
  uint32_t t_;
  tm c_;
};

class FakeDevice : public PvDevice {
 protected:
  bool answer(double present) {
    board.pass_us(500);
    return setStatus(present != 0 ? PvStatus::Ok : PvStatus::NotFound);
  }
};

class PvDs3231 : public FakeDevice {
 public:
  bool begin() override { return answer(board.rtc_ok); }
  bool read() override {
    unix_ = board.utc();
    timeValid = board.rtc_valid != 0;
    return answer(board.rtc_ok);
  }
  const char *name() const override { return "DS3231"; }
  DateTime time() const { return DateTime(unix_); }
  float temperatureC = 40;
  bool timeValid = false;

 private:
  uint32_t unix_ = 0;
};

class PvBme280 : public FakeDevice {
 public:
  bool begin() override { return answer(board.env_ok); }
  bool read() override {
    temperatureC = (float)board.value(board.ta, 0.01, 20);
    return answer(board.env_ok);
  }
  const char *name() const override { return "BME280"; }
  float temperatureC = NAN, humidityPct = 20;
};

class PvPaHub : public FakeDevice {
 public:
  bool begin() override { return answer(board.hub_ok); }
  bool read() override { return answer(board.hub_ok); }
  const char *name() const override { return "PaHub"; }
};

enum { INA226_16_SAMPLES = 2, INA226_1100_us = 4 };
class PvIna226 : public PvDevice {
 public:
  PvIna226(const char *label, PvPaHub *hub, uint8_t ch) : label_(label), hub_(hub), ch_(ch) {}
  bool begin() override {
    single_ = false;
    return there();
  }
  bool read() override { return there() && values(); }
  bool trigger(uint8_t, uint8_t = INA226_1100_us) {
    if (!ok() && status() != PvStatus::ReadError) return false;
    if (!there()) return false;
    single_ = true;
    t_us_ = board.us;
    return true;
  }
  bool ready() { return there() && board.us - t_us_ >= 35000; }  // 16 averages x 2 x 1.1 ms
  bool fetch() { return there() && values(); }
  const char *name() const override { return label_; }
  float busV = NAN, currentA = NAN, powerW = NAN;

 private:
  bool there() {
    board.pass_us(300);
    if (hub_->ok() && board.hub_ok && (ch_ == PAHUB_CH_PANEL || board.ina_ok))
      return setStatus(PvStatus::Ok);
    busV = currentA = powerW = NAN;
    return setStatus(status() == PvStatus::NotStarted ? PvStatus::NotFound : PvStatus::ReadError);
  }
  bool values() {
    busV = (float)(ch_ == PAHUB_CH_PANEL ? board.value(13.5, 0.002, 10) : board.bat_v);
    currentA = (float)(ch_ == PAHUB_CH_PANEL ? board.value(4.0, 0.001, 1) : board.duty ? board.pump_amps() : 0.0);
    powerW = busV * currentA;
    return true;
  }
  const char *label_;
  PvPaHub *hub_;
  uint8_t ch_;
  bool single_ = false;
  uint64_t t_us_ = 0;
};

struct OneWire {
  static uint8_t crc8(const uint8_t *r, int) { return r[7]; }
};
class PvDs18b20 : public FakeDevice {
 public:
  static constexpr uint8_t MAX_SENSORS = 10;
  static constexpr uint32_t CONVERSION_MS = 750;
  explicit PvDs18b20(int) {}
  bool begin() override;                      // the ROMs of the sketch's T_ROM table (main.cpp)
  bool read() override { return true; }
  bool startConversion() { return true; }
  bool convert() {
    board.pass_us(750000);
    return true;
  }
  float readRom(const uint8_t *r) {
    board.pass_us(10000);
    const int k = indexOf(r);
    if (k < 0 || k >= (int)board.probes) return NAN;
    if (k == 0 && board.t1 != -999) return (float)board.t1;
    return (float)(board.value(board.t_mod, 0.01, 30) + board.wave * 0.1 * k);
  }
  const char *name() const override { return "DS18B20"; }
  uint8_t count = 0;
  uint8_t rom[MAX_SENSORS][8] = {};
  static bool romCrcOk(const uint8_t *) { return true; }
  static bool looksGenuine(const uint8_t *) { return true; }
  static void romText(const uint8_t *r, char *out) { snprintf(out, 24, "28-%02X", r[1]); }
  int indexOf(const uint8_t *r) const {
    for (int k = 0; k < count; k++)
      if (!memcmp(rom[k], r, 8)) return k;
    return -1;
  }
};

class PvPyr20Modbus : public FakeDevice {
 public:
  PvPyr20Modbus(HardwareSerial &, int, int) {}
  bool begin() override { return answer(board.pyr_ok); }
  bool read() override {
    irradiance = (float)board.value(board.g, 0.2, 100);
    board.pass_us(30000);
    return answer(board.pyr_ok);
  }
  const char *name() const override { return "PYR20 Modbus"; }
  float irradiance = NAN;
};
class PvPyr20Analog : public FakeDevice {
 public:
  explicit PvPyr20Analog(int) {}
  bool begin() override { return answer(1); }
  bool read() override {
    millivolts = (uint32_t)board.g;
    return answer(1);
  }
  const char *name() const override { return "PYR20 analog"; }
  uint32_t millivolts = 0;
};

// ---- the card and the flash ring: files in board.dir ----
inline std::string pcPath(const char *root, const char *path) { return board.dir + "/" + root + path; }
inline int32_t pcSize(const std::string &p) {
  std::error_code e;
  const auto n = std::filesystem::file_size(p, e);
  return e ? -1 : (int32_t)n;
}
inline bool pcAppend(const std::string &p, const char *data, size_t n) {
  std::filesystem::create_directories(std::filesystem::path(p).parent_path());
  std::ofstream f(p, std::ios::binary | std::ios::app);
  f.write(data, (std::streamsize)n);
  return (bool)f.flush();
}
inline std::string pcRead(const std::string &p) {
  std::ifstream f(p, std::ios::binary);
  return std::string(std::istreambuf_iterator<char>(f), {});
}

// Like pv_sdcard.cpp, nothing works after a failed write until begin() or read() says the card is fine again;
// read() only looks whether one was mounted.
class PvSdCard : public FakeDevice {
 public:
  bool begin() override {
    if (!board.sd_ok) board.pass_us((uint64_t)(1000 * board.sd_mount_ms));
    return mounted_ = answer(board.sd_ok);
  }
  bool read() override { return answer(mounted_); }
  const char *name() const override { return "microSD"; }
  bool appendBytes(const char *path, const char *data, size_t n) {
    if (!ok()) return false;
    const std::string bad = board.sd_bad == 1   ? "/events.csv"
                            : board.sd_bad == 2 ? "/markers.csv"
                            : board.sd_bad == 3 ? "/PP"
                                                : "/" + std::to_string((long)board.sd_bad) + ".csv";
    if (board.sd_bad && !strncmp(path, bad.c_str(), bad.size())) return answer(0);
    size_t done = 0;  // bytes of this write that are on the card
    const auto put = [&](size_t to) {
      const size_t from = done;
      done = to > from ? to : from;
      return done == from || pcAppend(pcPath("sd", path), data + from, done - from);
    };
    const uint64_t half_us = (uint64_t)(500 * board.sd_ms);
    if (board.sd_ok && board.sd_write == 1 && board.sd_cut) put(n / 2);  // there if the power goes now
    board.pass_us(half_us);
    if (!board.sd_ok || board.sd_write == 0) return answer(0);
    if (board.sd_write != 1) return put(board.sd_write == 2 ? n / 2 : n), answer(0);
    const bool ok = put(n);
    board.pass_us(half_us);
    return answer(1) && ok;
  }
  bool appendLine(const char *path, const char *line, const char *header = nullptr) {
    std::string t;
    if (header && fileSize(path) < 0) t = std::string(header) + "\r\n";
    t += std::string(line) + "\r\n";
    return appendBytes(path, t.data(), t.size());
  }
  int32_t fileSize(const char *path) { return !ok() ? -2 : board.sd_ok ? pcSize(pcPath("sd", path)) : -1; }
  int tail(const char *path, char *buf, size_t n) {
    if (!ok() || !board.sd_ok) return -1;
    const std::string t = pcRead(pcPath("sd", path));
    const size_t k = t.size() < n ? t.size() : n;
    memcpy(buf, t.data() + t.size() - k, k);
    return (int)k;
  }

 private:
  bool mounted_ = false;
};

// Blocks of 4096 bytes, like LittleFS, which refuses a line when no block is left to copy one into.
class PvFlashRing : public FakeDevice {
 public:
  bool begin() override {
    used_ = 4;  // the file system itself
    each([this](uint32_t s) { used_ += blocks(pcSize(seg(s))); });
    return answer(board.ring_ok);
  }
  bool read() override {
    totalBytes = (size_t)board.ring_kb * 1024;
    usedBytes = board.ring_ok ? used_ * 4096 : totalBytes;  // LittleFS says "all of it" when it cannot tell
    return true;
  }
  const char *name() const override { return "LittleFS ring"; }
  int range(uint32_t *first, uint32_t *last) {
    if (!board.ring_ok) return -1;
    if (board.ring_format) {  // the driver had to
      std::filesystem::remove_all(board.dir + "/ring");
      std::filesystem::create_directories(board.dir + "/ring");
      begin();
      board.ring_format = 0;
      formatted = "the reason";
    }
    int n = 0;
    each([&](uint32_t s) {
      *first = n ? (s < *first ? s : *first) : s;
      *last = n ? (s > *last ? s : *last) : s;
      n = 1;
    });
    return n;
  }
  int32_t size(uint32_t seq) { return board.ring_ok ? pcSize(seg(seq)) : -2; }
  int append(uint32_t seq, const char *d, size_t n) {
    const int32_t had = pcSize(seg(seq));
    const size_t more = blocks(had + (int32_t)n) - blocks(had);
    if (!writes()) return 0;
    if ((used_ + more + 1) * 4 > board.ring_kb) return -1;
    used_ += more;
    return pcAppend(seg(seq), d, n);
  }
  int readAt(uint32_t seq, uint32_t off, char *buf, size_t n) {
    if (size(seq) < 0) return -1;
    const std::string t = pcRead(seg(seq));
    if (off >= t.size()) return 0;
    const size_t k = t.size() - off < n ? t.size() - off : n;
    memcpy(buf, t.data() + off, k);
    return (int)k;
  }
  int32_t countLines(uint32_t seq, uint32_t off) {
    if (size(seq) < 0) return -1;
    const std::string t = pcRead(seg(seq));
    int32_t n = 0;
    for (size_t k = off; k < t.size(); k++) n += t[k] == '\n';
    return n;
  }
  bool remove(uint32_t seq) {
    if (!writes()) return false;
    used_ -= blocks(pcSize(seg(seq)));
    return std::filesystem::remove(seg(seq));
  }
  bool save(const char *text) {
    if (!writes()) return false;
    std::filesystem::remove(board.dir + "/ring/state.txt");
    return pcAppend(board.dir + "/ring/state.txt", text, strlen(text));
  }
  int load(char *buf, size_t n) {
    const std::string t = pcRead(board.dir + "/ring/state.txt");
    if (!board.ring_ok || t.empty() || t.size() > n) return -1;
    memcpy(buf, t.data(), t.size());
    return (int)t.size();
  }
  const char *formatted = nullptr;
  size_t totalBytes = 0, usedBytes = 0;

 private:
  static std::string seg(uint32_t s) { return board.dir + "/ring/" + std::to_string(s) + ".seg"; }
  static bool writes() { return board.ring_ok && board.ring_write; }
  static size_t blocks(int32_t bytes) { return bytes > 0 ? (size_t)(bytes + 4095) / 4096 : 0; }
  template <class F> static void each(F f) {
    std::error_code e;
    for (auto &x : std::filesystem::directory_iterator(board.dir + "/ring", e))
      if (x.path().extension() == ".seg") f((uint32_t)std::stoul(x.path().stem().string()));
  }
  size_t used_ = 4;
};

class PvFlow : public FakeDevice {
 public:
  bool begin() override { return answer(board.flow_ok); }
  bool read() override {
    const uint32_t c = runningCount();
    pulses = c - last_;
    last_ = c;
    return answer(board.flow_ok);
  }
  uint32_t runningCount() { return (uint32_t)board.pulses; }
  const char *name() const override { return "flow sensor"; }
  uint32_t pulses = 0;
  float litresPerMin = NAN;

 private:
  uint32_t last_ = 0;
};

// ---- SD.h, only for /schedule.csv (ENABLE_BLOCKS 1) ----
class File {
 public:
  explicit File(const std::string &t = "", bool ok = false) : t_(t), ok_(ok) {}
  explicit operator bool() const { return ok_; }
  size_t readBytes(char *b, size_t n) {
    n = t_.size() < n ? t_.size() : n;
    memcpy(b, t_.data(), n);
    return n;
  }
  void close() {}

 private:
  std::string t_;
  bool ok_;
};
struct SdClass {
  File open(const char *path, int) {
    const std::string p = pcPath("sd", path);
    return pcSize(p) < 0 ? File() : File(pcRead(p), true);
  }
};
inline SdClass SD;
