// The part of Arduino / ESP-IDF that firmware/logger/logger.ino uses, for the PC: the real sketch
// runs on it with fake hardware (board.h). Built by firmware/tools/pc_board.py; never flashed.
#pragma once
#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include "board.h"

using std::isinf;
using std::isnan;
using std::max;
using std::min;
#define constrain(x, lo, hi) ((x) < (lo) ? (lo) : (x) > (hi) ? (hi) : (x))

#define IRAM_ATTR
#define RTC_NOINIT_ATTR
enum { LOW = 0, HIGH = 1, INPUT = 1, OUTPUT = 3, INPUT_PULLUP = 5, FALLING = 2, CHANGE = 3, FILE_READ = 0 };

inline uint32_t millis() { return board.now_ms(); }
inline void delay(uint32_t ms) { board.pass_us(1000ull * ms); }
inline void pinMode(int, int) {}
inline void digitalWrite(int, int) {}
inline int digitalRead(int pin) { return board.pin(pin); }
inline int digitalPinToInterrupt(int pin) { return pin; }
inline void noInterrupts() {}
inline void interrupts() {}
inline void attachInterrupt(int pin, void (*isr)(), int mode) {
  if (pin == 27) board.button_isr = isr, board.button_both = mode == CHANGE;
}

inline bool ledcAttachChannel(int, uint32_t, uint8_t, uint8_t) { return board.ledc_ok != 0; }
inline void ledcDetach(int) {}
inline void ledcWrite(int pin, uint32_t counts) { board.pwm(pin, counts); }

class String {
 public:
  String() {}
  String(double v, int decimals) {
    char t[48];
    snprintf(t, sizeof(t), "%.*f", decimals, v);
    s_ = t;
  }
  void reserve(size_t n) { s_.reserve(n); }
  String &operator+=(const char *t) { s_ += t; return *this; }
  String &operator+=(char c) { s_ += c; return *this; }
  String &operator+=(uint32_t v) { s_ += std::to_string(v); return *this; }
  String &operator+=(const String &o) { s_ += o.s_; return *this; }
  const char *c_str() const { return s_.c_str(); }

 private:
  std::string s_;
};

class Print {
 public:
  void print(const char *t) { out_ += t; flush_lines(); }
  void print(char c) { out_ += c; flush_lines(); }
  void println(const char *t = "") { out_ += t; out_ += '\n'; flush_lines(); }
  void printf(const char *f, ...) __attribute__((format(printf, 2, 3))) {
    char t[1024];
    va_list a;
    va_start(a, f);
    vsnprintf(t, sizeof(t), f, a);
    va_end(a);
    print(t);
  }

 private:
  void flush_lines() {
    for (size_t n; (n = out_.find('\n')) != std::string::npos; out_.erase(0, n + 1))
      board.say("|", out_.substr(0, n));
  }
  std::string out_;
};

class HardwareSerial : public Print {
 public:
  void begin(uint32_t) {}
  int available() { return (int)board.typed.size(); }
  int read() {
    if (board.typed.empty()) return -1;
    const char c = board.typed[0];
    board.typed.erase(0, 1);
    return c;
  }
};
inline HardwareSerial Serial, Serial2;

class TwoWire {
 public:
  void begin(int, int, uint32_t) {}
  void end() {}
  void setTimeOut(uint16_t) {}
  void beginTransmission(uint8_t) {}
  uint8_t endTransmission() { return 2; }
};
inline TwoWire Wire;

struct EspClass {
  uint32_t getFreeHeap() { return 200000; }
  uint32_t getMinFreeHeap() { return 190000; }
};
inline EspClass ESP;
inline uint32_t esp_random() { return board.random(); }
inline uint32_t uxTaskGetStackHighWaterMark(void *) { return 4000; }
inline void enableLoopWDT() { board.feed(); }
inline void feedLoopWDT() { board.feed(); }
