"""pv_ina226.cpp, the real file, on a PC: every single I2C transfer of the pump's current readings fails in turn.
A reading that counts as good was taken with the settings the pump protection asked for. The small library here
works like the INA226 library 0.6.6: a setting is read, changed and written back, a register that could not be
read counts as 0, and the write after it hides the error."""
import subprocess

import pytest

from firmware.tools import pc_board

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

ARDUINO = """
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <initializer_list>
inline uint32_t now_us = 0;
inline uint32_t micros() { return now_us; }
inline uint32_t millis() { return now_us / 1000; }
inline void delay(uint32_t ms) { now_us += ms * 1000; }
"""

# The chip: its registers, one conversion at a time, and the transfers (counted from 0) that fail.
WIRE = """
#pragma once
#include "Arduino.h"
struct TwoWire {
  uint16_t reg[256] = {};
  uint8_t at = 0, sent[4] = {};
  int n_sent = 0, transfer = 0, fail_from = -1, fail_n = 1, left = 0;
  uint32_t ready_us = 0;
  bool converting = false, right = false;  // right: this conversion has 16 averages of 1.1 ms
  bool here = false;
  bool works() {
    const int k = transfer++;
    now_us += 300;
    return fail_from < 0 || k < fail_from || k >= fail_from + fail_n;
  }
  void beginTransmission(uint8_t a) { here = a == 0x41; n_sent = 0; }
  size_t write(uint8_t b) { sent[n_sent++] = b; return 1; }
  uint8_t endTransmission(bool = true) {
    if (!here || !works()) return 2;
    if (n_sent) at = sent[0];
    if (n_sent == 3) put(at, sent[1] << 8 | sent[2]);
    return 0;
  }
  void put(uint8_t r, uint16_t v) {
    if (r == 0 && v & 0x8000) { v = 0x4127; reg[5] = 0; }
    reg[r] = v;
    if (r) return;
    static const int us[] = {140, 204, 332, 588, 1100, 2116, 4156, 8244}, n[] = {1, 4, 16, 64, 128, 256, 512, 1024};
    converting = v & 3;
    right = (v >> 3 & 0x1FF) == (2 << 6 | 4 << 3 | 4);
    ready_us = now_us + n[v >> 9 & 7] * (us[v >> 6 & 7] + us[v >> 3 & 7]);
    reg[6] = 0;
  }
  uint8_t requestFrom(uint8_t, uint8_t n) {
    if (!works()) return 0;
    if (converting && now_us >= ready_us) {
      reg[1] = 2000;                                      // 5 mV on 5 mOhm = 1 A
      reg[2] = 10240;                                     // 12.8 V
      reg[4] = !reg[5] ? 0 : right ? 2000 : 9000;         // 1 A of 0.5 mA steps; 4.5 A: one short sample
      reg[3] = reg[4];
      reg[6] |= 8;
      converting = (reg[0] & 7) > 4;                      // one conversion, or again and again
    }
    left = n;
    return n;
  }
  uint8_t read() {
    const uint8_t b = left-- == 2 ? reg[at] >> 8 : reg[at] & 0xFF;
    if (!left && at == 6) reg[6] &= ~8;
    return b;
  }
};
inline TwoWire Wire;
"""

LIBRARY = """
#pragma once
#include <Wire.h>
enum { INA226_1_SAMPLE = 0, INA226_16_SAMPLES = 2, INA226_140_us = 0, INA226_1100_us = 4, INA226_ERR_NONE = 0 };
class INA226 {
 public:
  explicit INA226(uint8_t a, TwoWire *w = &Wire) : a_(a), w_(w) {}
  bool begin() { return isConnected(); }
  bool isConnected() { w_->beginTransmission(a_); return w_->endTransmission() == 0; }
  uint16_t getManufacturerID() { return get(0xFE); }
  uint16_t getDieID() { return get(0xFF); }
  bool reset() { return put(0, get(0) | 0x8000) == 0; }
  int setMaxCurrentShunt(float, float) { put(5, 2048); return 0; }
  float getCurrentLSB() { return 0.0005f; }
  float getBusVoltage() { return get(2) * 0.00125f; }
  float getShuntVoltage_mV() { return (int16_t)get(1) * 0.0025f; }
  float getCurrent() { return (int16_t)get(4) * 0.0005f; }
  float getPower() { return get(3) * 0.0125f; }
  bool isConversionReady() { return get(6) & 8; }
  bool setAverage(uint8_t v) { return change(7 << 9, v << 9); }
  bool setBusVoltageConversionTime(uint8_t v) { return change(7 << 6, v << 6); }
  bool setShuntVoltageConversionTime(uint8_t v) { return change(7 << 3, v << 3); }
  bool setModeShuntBusTrigger() { return change(7, 3); }
  bool setModeBusContinuous() { return change(7, 6); }
  uint16_t getRegister(uint8_t r) { return get(r); }
  int getLastError() { const int e = error_; error_ = 0; return e; }

 private:
  bool change(uint16_t mask, uint16_t v) { put(0, (get(0) & ~mask) | v); return true; }
  uint16_t get(uint8_t r) {
    error_ = 0;
    w_->beginTransmission(a_);
    w_->write(r);
    if (w_->endTransmission()) { error_ = -1; return 0; }
    if (w_->requestFrom(a_, (uint8_t)2) != 2) { error_ = -2; return 0; }
    const uint16_t high = w_->read();
    return high << 8 | w_->read();
  }
  int put(uint8_t r, uint16_t v) {
    error_ = 0;
    w_->beginTransmission(a_);
    w_->write(r);
    w_->write(v >> 8);
    w_->write(v & 0xFF);
    const int n = w_->endTransmission();
    if (n) error_ = -1;
    return n;
  }
  uint8_t a_;
  TwoWire *w_;
  int error_ = 0;
};
"""

# Eight readings as pv_pump.cpp takes them. The bus is fine again for the last two.
MAIN = """
#include "pv_ina226.h"
static bool reading(PvIna226 &ina) {
  if (!ina.trigger(INA226_16_SAMPLES)) return false;
  for (const uint32_t t0 = millis(); millis() - t0 <= 150; delay(1))
    if (ina.ready()) return ina.fetch();
  return false;
}
// Returns the wrong currents that were given as good ones, or -1 if a reading fails on the good bus.
static int run(int from, int n, int *transfers) {
  Wire = TwoWire();
  Wire.reg[0] = 0x4127;
  Wire.reg[0xFE] = 0x5449;
  Wire.reg[0xFF] = 0x2260;
  PvIna226 ina("pump", nullptr, 0);
  if (!ina.begin()) return -1;
  const int start = Wire.transfer;
  if (from >= 0) Wire.fail_from = start + from;
  Wire.fail_n = n;
  int wrong = 0;
  bool lost = false;
  for (int k = 0; k < 8; k++) {
    if (k == 6) Wire.fail_from = -1;
    const bool good = reading(ina);
    if (good && fabsf(ina.currentA - 1.0f) > 0.01f) wrong++;
    if (!good && k >= 6) lost = true;
  }
  if (transfers) *transfers = Wire.transfer - start;
  return lost ? -1 : wrong;
}
int main() {
  int transfers = 0, wrong = 0, lost = 0;
  const int calm = run(-1, 0, &transfers);
  for (int n : {1, 2, 3, 5, 20}) {
    for (int from = 0; from < transfers; from++) {
      const int r = run(from, n, nullptr);
      if (r > 0) wrong += r;
      if (r < 0) lost++;
    }
  }
  printf("%d %d %d %d\\n", calm, transfers, wrong, lost);
}
"""


def test_a_good_current_reading_has_the_settings_of_the_pump_protection(tmp_path):
    files = {"Arduino.h": ARDUINO, "Wire.h": WIRE, "INA226.h": LIBRARY, "main.cpp": MAIN}
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    src = pc_board.ROOT / "firmware/libraries/PvDaq/src"
    exe = tmp_path / "ina226.exe"
    subprocess.run([pc_board.find_gxx(), "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{tmp_path}", f"-I{src}",
                    str(tmp_path / "main.cpp"), str(src / "pv_ina226.cpp"), str(src / "pv_pahub.cpp"), "-o", str(exe)],
                   check=True)
    r = subprocess.run([str(exe)], capture_output=True, text=True, check=True, timeout=60)
    calm, transfers, wrong, lost = map(int, r.stdout.split())
    assert calm == 0 and transfers > 80
    assert wrong == 0       # before 2026-12-24: one bad transfer, then one short sample instead of 16 averages for good
    assert lost == 0        # and the readings are back with the bus
