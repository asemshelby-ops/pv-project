"""pv_bme280.cpp, the real file, on a PC: every single I2C transfer of a start and of a row fails once in turn.
No failure may leave a wrong value behind. The two small libraries here read like the Adafruit ones: a failed
read is not noticed, and the buffer then still holds the register number."""
import subprocess

import pytest

from firmware.tools import pc_board

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

ARDUINO = """
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <initializer_list>
inline uint32_t now_ms = 0;
inline uint32_t millis() { return now_ms; }
inline void delay(uint32_t ms) { now_ms += ms; }
"""

# The chip: its registers, and the transfers (counted from 0) that fail.
WIRE = """
#pragma once
#include "Arduino.h"
struct TwoWire {
  uint8_t reg[256] = {}, at = 0, sent[8] = {};
  int n_sent = 0, transfer = 0, fail_from = -1, fail_n = 1;
  bool works() {
    const int k = transfer++;
    return fail_from < 0 || k < fail_from || k >= fail_from + fail_n;
  }
  bool here = false;
  void beginTransmission(uint8_t a) { here = a == 0x76; n_sent = 0; }
  size_t write(uint8_t b) { sent[n_sent++] = b; return 1; }
  uint8_t endTransmission(bool = true) {
    if (!here || !works()) return 2;
    at = sent[0];
    if (n_sent == 2 && at != 0xE0) reg[at] = sent[1];
    return 0;
  }
  uint8_t requestFrom(uint8_t, uint8_t n) { return works() ? n : 0; }
  uint8_t read() { return reg[at++]; }
  bool get(uint8_t r, uint8_t *to, int n) {
    beginTransmission(0x76);
    write(r);
    if (endTransmission(false) || !requestFrom(0x76, n)) return false;
    while (n--) *to++ = read();
    return true;
  }
  void put(uint8_t r, uint8_t v) { beginTransmission(0x76); write(r); write(v); endTransmission(); }
};
inline TwoWire Wire;
"""

LIBRARY = """
#pragma once
#include <Wire.h>
struct Adafruit_I2CDevice {
  Adafruit_I2CDevice(uint8_t, TwoWire *w) : wire(w) {}
  bool begin() { wire->beginTransmission(0x76); return wire->endTransmission() == 0; }
  uint32_t get(uint8_t reg, int n) {
    uint8_t b[3] = {reg, 0, 0};
    wire->get(reg, b, n);
    uint32_t v = 0;
    for (int k = 0; k < n; k++) v = v << 8 | b[k];
    return v;
  }
  uint16_t le(uint8_t reg) { const uint32_t v = get(reg, 2); return v >> 8 | (v & 0xFF) << 8; }
  TwoWire *wire;
};
template <class Calib>
double temperature(const Calib &c, uint32_t raw) {
  const double a = raw / 16384.0 - c.dig_T1 / 1024.0, b = raw / 131072.0 - c.dig_T1 / 8192.0;
  return (a * c.dig_T2 + b * b * c.dig_T3) / 5120.0;
}
"""

SAMPLING = """
  enum sensor_mode { MODE_NORMAL = 3, MODE_FORCED = 1 };
  enum sensor_sampling { SAMPLING_X1 = 1, SAMPLING_X16 = 5 };
  enum sensor_filter { FILTER_OFF = 0 };
"""

BME = """
#pragma once
#include "library.h"
enum { BME280_REGISTER_CHIPID = 0xD0, BME280_REGISTER_SOFTRESET = 0xE0 };
struct bme280_calib_data {
  uint16_t dig_T1; int16_t dig_T2, dig_T3;
  uint16_t dig_P1; int16_t dig_P2, dig_P3, dig_P4, dig_P5, dig_P6, dig_P7, dig_P8, dig_P9;
  uint8_t dig_H1; int16_t dig_H2; uint8_t dig_H3; int16_t dig_H4, dig_H5; int8_t dig_H6;
};
class Adafruit_BME280 {
 public:
""" + SAMPLING + """
  void setSampling(sensor_mode m = MODE_NORMAL, sensor_sampling = SAMPLING_X16, sensor_sampling = SAMPLING_X16,
                   sensor_sampling = SAMPLING_X16, sensor_filter = FILTER_OFF) { write8(0xF4, 0x24 | m); }
  bool takeForcedMeasurement() { write8(0xF4, 0x25); return true; }
  float readTemperature() { return temperature(_bme280_calib, i2c_dev->get(0xFA, 3) >> 4); }
  float readPressure() { return i2c_dev->get(0xF7, 3) / 100.0; }
  float readHumidity() {
    const double fine = readTemperature() * 5120.0 - 76800.0;
    const bme280_calib_data &c = _bme280_calib;
    double h = (i2c_dev->get(0xFD, 2) - (c.dig_H4 * 64.0 + c.dig_H5 / 16384.0 * fine)) *
               (c.dig_H2 / 65536.0 * (1.0 + c.dig_H6 / 67108864.0 * fine * (1.0 + c.dig_H3 / 67108864.0 * fine)));
    h *= 1.0 - c.dig_H1 * h / 524288.0;
    return h > 100 ? 100 : h < 0 ? 0 : h;
  }

 protected:
  uint8_t read8(uint8_t r) { return i2c_dev->get(r, 1); }
  void write8(uint8_t r, uint8_t v) { i2c_dev->wire->put(r, v); }
  bool isReadingCalibration() { return read8(0xF3) & 1; }
  void readCoefficients() {
    bme280_calib_data &c = _bme280_calib;
    c.dig_T1 = i2c_dev->le(0x88); c.dig_T2 = i2c_dev->le(0x8A); c.dig_T3 = i2c_dev->le(0x8C);
    c.dig_P1 = i2c_dev->le(0x8E);
    int16_t *p[] = {&c.dig_P2, &c.dig_P3, &c.dig_P4, &c.dig_P5, &c.dig_P6, &c.dig_P7, &c.dig_P8, &c.dig_P9};
    for (int k = 0; k < 8; k++) *p[k] = i2c_dev->le(0x90 + 2 * k);
    c.dig_H1 = read8(0xA1); c.dig_H2 = i2c_dev->le(0xE1); c.dig_H3 = read8(0xE3);
    c.dig_H4 = (int8_t)read8(0xE4) * 16 | (read8(0xE5) & 0xF);
    c.dig_H5 = (int8_t)read8(0xE6) * 16 | read8(0xE5) >> 4;
    c.dig_H6 = read8(0xE7);
  }
  Adafruit_I2CDevice *i2c_dev = nullptr;
  int32_t _sensorID = 0;
  bme280_calib_data _bme280_calib = {};
};
"""

BMP = """
#pragma once
#include "library.h"
class Adafruit_BMP280 {
 public:
""" + SAMPLING + """
  explicit Adafruit_BMP280(TwoWire *w) : dev_(0x76, w) {}
  bool begin(uint8_t, uint8_t id) {
    if (!dev_.begin() || dev_.get(0xD0, 1) != id) return false;
    c_.dig_T1 = dev_.le(0x88); c_.dig_T2 = dev_.le(0x8A); c_.dig_T3 = dev_.le(0x8C);
    setSampling();
    return true;
  }
  void setSampling(sensor_mode m = MODE_NORMAL, sensor_sampling = SAMPLING_X16, sensor_sampling = SAMPLING_X16,
                   sensor_filter = FILTER_OFF) { dev_.wire->put(0xF4, 0x24 | m); }
  float readTemperature() { return temperature(c_, dev_.get(0xFA, 3) >> 4); }
  float readPressure() { return dev_.get(0xF7, 3) / 100.0; }

 private:
  struct { uint16_t dig_T1; int16_t dig_T2, dig_T3; } c_ = {};
  Adafruit_I2CDevice dev_;
};
"""

# T1..T3 and the raw temperature are the example of Bosch's BMP280 data sheet (25.08 degC); the rest is made up.
MAIN = """
#include "pv_bme280.h"
#include <cstdlib>
static void chip(TwoWire &w, int id) {
  w = TwoWire();
  const auto le = [&](int r, int v) { w.reg[r] = v & 0xFF; w.reg[r + 1] = v >> 8 & 0xFF; };
  const int c[] = {27504, 26435, -1000, 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000};
  for (int k = 0; k < 12; k++) le(0x88 + 2 * k, c[k]);
  w.reg[0xA1] = 75; le(0xE1, 370); w.reg[0xE4] = 19; w.reg[0xE5] = 0x20; w.reg[0xE6] = 3; w.reg[0xE7] = 30;
  w.reg[0xD0] = id;
  const uint8_t raw[] = {0x65, 0x5A, 0xC0, 0x7E, 0xED, 0x00, 0x74, 0x00};
  memcpy(w.reg + 0xF7, raw, 8);
}
// Five rows, as in the logger: begin() again after a row without a value. The bus is fine again from row 4 on.
// Returns the wrong values that were given as good ones, or -1 if the last row has no value.
static int run(int id, int from, int n, float t, float rh, int *transfers) {
  chip(Wire, id);
  Wire.fail_from = from;
  Wire.fail_n = n;
  PvBme280 env;
  int wrong = 0;
  bool good = false;
  for (int row = 0; row < 5; row++) {
    if (row == 3) Wire.fail_from = -1;
    if (!env.ok()) env.begin();
    good = env.ok() && env.read();
    if (good && (fabsf(env.temperatureC - t) > 0.2f || (id == 0x60 && fabsf(env.humidityPct - rh) > 0.1f))) wrong++;
  }
  if (transfers) *transfers = Wire.transfer;
  return good ? wrong : -1;
}
int main(int, char **argv) {
  const int id = strtol(argv[1], nullptr, 16);
  chip(Wire, id);
  PvBme280 env;
  env.begin();
  env.read();
  const float t = env.temperatureC, rh = env.humidityPct;
  int transfers = 0, wrong = 0, lost = 0;
  run(id, -1, 0, t, rh, &transfers);
  for (int n : {1, 2, 5, 20}) {
    for (int from = 0; from < transfers; from++) {
      const int r = run(id, from, n, t, rh, nullptr);
      if (r > 0) wrong += r;
      if (r < 0) lost++;
    }
  }
  printf("%.2f %.1f %d %d %d\\n", t, rh, transfers, wrong, lost);
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    d = tmp_path_factory.mktemp("bme280")
    files = {"Arduino.h": ARDUINO, "Wire.h": WIRE, "library.h": LIBRARY, "Adafruit_BME280.h": BME,
             "Adafruit_BMP280.h": BMP, "main.cpp": MAIN}
    for name, text in files.items():
        (d / name).write_text(text)
    src = pc_board.ROOT / "firmware/libraries/PvDaq/src"
    out = d / "bme280.exe"
    subprocess.run([pc_board.find_gxx(), "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{d}", f"-I{src}",
                    str(d / "main.cpp"), str(src / "pv_bme280.cpp"), "-o", str(out)], check=True)
    return out


@pytest.mark.parametrize("chip", ["60", "58"], ids=["BME280", "BMP280"])
def test_a_failed_transfer_never_leaves_a_wrong_value(exe, chip):
    r = subprocess.run([str(exe), chip], capture_output=True, text=True, check=True, timeout=60)
    t, rh, transfers, wrong, lost = r.stdout.split()
    assert float(t) == pytest.approx(25.08, abs=0.01)
    assert chip == "58" or 20 < float(rh) < 80
    assert int(transfers) > 40
    assert int(wrong) == 0      # before the repair of 2026-12-23: wrong temperatures until the restart, 100 % humidity
    assert int(lost) == 0       # values are back as soon as the bus is fine
