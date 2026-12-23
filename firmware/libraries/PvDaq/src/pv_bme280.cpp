#include "pv_bme280.h"

// One register, with the read checked. 0xD0 = "id", 0xF3 = "status" (Bosch datasheets).
bool PvBme280::readReg(uint8_t addr, uint8_t reg, uint8_t &value) {
  wire_.beginTransmission(addr);
  wire_.write(reg);
  if (wire_.endTransmission(false) != 0) return false;
  if (wire_.requestFrom(addr, (uint8_t)1) != 1) return false;
  value = wire_.read();
  return true;
}

// Waits until the chip has finished its measurement (status bit 3 = 0). Our own loop,
// because the BMP280 library's wait has no time limit and neither library notices a read
// that failed. False = the chip did not answer, or was still busy after timeout_ms.
bool PvBme280::waitIdle(uint32_t timeout_ms) {
  const uint32_t start = millis();
  delay(2);  // the "measuring" bit is set shortly after the trigger
  for (;;) {
    uint8_t status;
    if (!readReg(address, 0xF3, status)) return false;
    if (!(status & 0x08)) return true;
    if (millis() - start > timeout_ms) return false;
    delay(1);
  }
}

const char *PvBme280::model() const {
  switch (chipId) {
    case 0x60: return "BME280";
    case 0x58: return "BMP280";
    case 0x56:
    case 0x57: return "BMP280 (sample)";
    default: return "unknown";
  }
}

bool PvBme280::begin() {
  address = 0;
  chipId = 0;
  for (uint8_t a : {BME280_ADDR_A, BME280_ADDR_B}) {
    if (readChipId(a, chipId)) {
      address = a;
      break;
    }
  }
  if (!address) return setStatus(PvStatus::NotFound, "no ACK at 0x76 or 0x77");
  if (chipId != 0x60 && chipId != 0x58 && chipId != 0x56 && chipId != 0x57) {
    char d[48];
    snprintf(d, sizeof(d), "unknown chip ID 0x%02X", chipId);
    return setStatus(PvStatus::ReadError, d);
  }

  // The full start (soft reset, reading the factory calibration into the library) runs
  // once per chip. A later begin() (the logger calls it at the next row after every
  // failed read) only writes the sampling mode again, which is all a chip that was
  // re-powered has lost, and takes a few transactions instead of about forty. The BME280
  // start is beginBounded(), not the library's begin(): see pv_bme280.h.
  if (initAddr_ != address || initId_ != chipId) {
    initAddr_ = initId_ = 0;
    const bool started = chipId == 0x60 ? bme_.beginBounded(address, &wire_) : startBmp();
    if (!started) return setStatus(PvStatus::ReadError, "library init failed");
    initAddr_ = address;
    initId_ = chipId;
  }
  if (!configure()) return setStatus(PvStatus::ReadError, "lost on the bus");
  return setStatus(PvStatus::Ok, hasHumidity() ? "" : "BMP280: no humidity");
}

// The BMP280 library keeps its calibration private and does not notice a failed read of it.
// So it is started twice, with a measurement after each start: a calibration number that
// was wrong once gives two different temperatures. In 0.2 s the air does not change by
// 0.2 degC [ASSUMPTION]; a smaller error is not seen here.
bool PvBme280::startBmp() {
  float t[2] = {NAN, NAN};
  for (float &value : t) {
    if (!bmp_.begin(address, chipId)) return false;
    bmp_.setSampling(Adafruit_BMP280::MODE_FORCED, Adafruit_BMP280::SAMPLING_X1,
                     Adafruit_BMP280::SAMPLING_X1, Adafruit_BMP280::FILTER_OFF);
    if (!waitIdle(100)) return false;
    value = bmp_.readTemperature();
  }
  return fabsf(t[0] - t[1]) <= 0.2f;   // false for NaN too
}

// Writes the sampling mode (the library does not report a failed write), then reads the
// chip ID once more: false if the chip did not answer.
bool PvBme280::configure() {
  if (chipId == 0x60) {
    bme_.setSampling(Adafruit_BME280::MODE_FORCED, Adafruit_BME280::SAMPLING_X1,
                     Adafruit_BME280::SAMPLING_X1, Adafruit_BME280::SAMPLING_X1,
                     Adafruit_BME280::FILTER_OFF);
  } else {
    bmp_.setSampling(Adafruit_BMP280::MODE_FORCED, Adafruit_BMP280::SAMPLING_X1,
                     Adafruit_BMP280::SAMPLING_X1, Adafruit_BMP280::FILTER_OFF);
  }
  uint8_t id = 0;
  return readChipId(address, id) && id == chipId;
}

void PvBme280::readValues(float &t, float &rh, float &p) {
  const bool bme = chipId == 0x60;
  t = bme ? bme_.readTemperature() : bmp_.readTemperature();
  rh = bme ? bme_.readHumidity() : NAN;
  p = (bme ? bme_.readPressure() : bmp_.readPressure()) / 100.0f;
}

// Audit 2026-11-21: the Adafruit libraries do not report a failed I2C read. With the
// sensor unplugged, takeForcedMeasurement() still returned true and readTemperature()
// computed a temperature from whatever was in its buffer: a wrong value with no error.
// So the chip ID is read before and after the measurement (it proves the chip was there
// the whole time), the wait for the result is our own bounded loop, and the values must
// be inside the sensor's range (Bosch datasheets: -40..85 degC, 0..100 %RH).
// Review 2026-12-23: one failed read between the two ID checks still passed (a failed
// humidity read came out as 100 %). The chip keeps the result of a forced measurement, so
// the values are read twice and must be exactly equal.
bool PvBme280::read() {
  uint8_t id = 0;
  if (!address || !readChipId(address, id) || id != chipId) {
    temperatureC = humidityPct = pressureHpa = NAN;
    return setStatus(PvStatus::ReadError, "lost on the bus");
  }
  bool good;
  if (chipId == 0x60) {
    good = bme_.takeForcedMeasurement();     // triggers and waits, at most 2 s (library)
    good = good && waitIdle(100);
  } else {
    // Writing "forced" mode starts one measurement (Bosch datasheet). The library's own
    // takeForcedMeasurement() is not used: its wait loop has no time limit.
    bmp_.setSampling(Adafruit_BMP280::MODE_FORCED, Adafruit_BMP280::SAMPLING_X1,
                     Adafruit_BMP280::SAMPLING_X1, Adafruit_BMP280::FILTER_OFF);
    good = waitIdle(100);
  }
  float t2, rh2, p2;
  readValues(temperatureC, humidityPct, pressureHpa);
  readValues(t2, rh2, p2);
  good = good && temperatureC == t2 && (!hasHumidity() || humidityPct == rh2);
  if (pressureHpa != p2) pressureHpa = NAN;   // not logged, so it does not cost the row
  good = good && readChipId(address, id) && id == chipId;  // still there after the reads
  const bool t_ok = temperatureC >= -40.0f && temperatureC <= 85.0f;   // false for NaN too
  const bool rh_ok = !hasHumidity() || (humidityPct >= 0.0f && humidityPct <= 100.0f);
  if (!good || !t_ok || !rh_ok) {
    temperatureC = humidityPct = pressureHpa = NAN;
    return setStatus(PvStatus::ReadError, !good ? "measurement failed" : "value out of range");
  }
  return setStatus(PvStatus::Ok, hasHumidity() ? "" : "BMP280: no humidity");
}
