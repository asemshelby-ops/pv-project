#include "pv_ds3231.h"

static constexpr uint8_t DS3231_REG_STATUS = 0x0F;
static constexpr uint8_t DS3231_REG_TEMP = 0x11;
static constexpr uint8_t DS3231_OSF_BIT = 0x80;

// Reads n registers from `reg` on, with the byte count checked. RTClib 2.1.4 does not check it:
// lostPower() then returns an uninitialised byte whose bit 7 can latch timeValid false until
// reboot, and getTemperature() returns 17.00 C (docs/LOGGER_FIELD_AUDIT.md H2, L2).
bool PvDs3231::readRegs(uint8_t reg, uint8_t *b, uint8_t n) {
  wire_.beginTransmission(DS3231_ADDR);
  wire_.write(reg);
  if (wire_.endTransmission(false) != 0) return false;
  if (wire_.requestFrom(DS3231_ADDR, n) != n) return false;
  for (uint8_t i = 0; i < n; i++) b[i] = (uint8_t)wire_.read();
  return true;
}

bool PvDs3231::begin() {
  temperatureC = NAN;
  if (!rtc_.begin(&wire_)) return setStatus(PvStatus::NotFound, "no ACK at 0x68");
  uint8_t sr = 0;
  if (!readRegs(DS3231_REG_STATUS, &sr, 1)) return setStatus(PvStatus::ReadError, "status register read failed");
  timeValid = (sr & DS3231_OSF_BIT) == 0u;
  return setStatus(PvStatus::Ok, timeValid ? "" : "oscillator stopped: time not set");
}

// Two BCD digits -> number; false if a digit is above 9 (not a value the chip can hold).
static bool bcd(uint8_t b, uint8_t &out) {
  if ((b & 0x0F) > 9 || (b >> 4) > 9) return false;
  out = (uint8_t)((b >> 4) * 10 + (b & 0x0F));
  return true;
}

// The seven time registers 0x00..0x06 are read HERE, not with RTClib's now(): now() does
// not report a failed read and then builds a date from whatever was in its buffer, which
// can look valid (audit 2026-11-21). Decoding is RTClib's (DS3231 datasheet, 24-hour
// mode): seconds, minutes, hours, weekday, date, month (+ century bit 7), year - 2000.
// The status register 0x0F (OSF bit 7) is also read on every row with the byte count
// checked; a failed status read returns ReadError without marking timeValid false.
bool PvDs3231::read() {
  temperatureC = NAN;
  uint8_t b[7];
  wire_.beginTransmission(DS3231_ADDR);
  wire_.write((uint8_t)0x00);
  if (wire_.endTransmission(false) != 0) return setStatus(PvStatus::ReadError, "lost on the bus");
  if (wire_.requestFrom(DS3231_ADDR, (uint8_t)7) != 7) {
    return setStatus(PvStatus::ReadError, "lost on the bus");
  }
  for (uint8_t &x : b) x = (uint8_t)wire_.read();
  uint8_t ss, mi, hh, dd, mo, yy;
  if (!bcd(b[0] & 0x7F, ss) || !bcd(b[1], mi) || !bcd(b[2], hh) || !bcd(b[4], dd) ||
      !bcd(b[5] & 0x7F, mo) || !bcd(b[6], yy) || ss > 59 || mi > 59 || hh > 23 || dd < 1 ||
      dd > 31 || mo < 1 || mo > 12) {
    return setStatus(PvStatus::ReadError, "invalid date read");
  }
  const DateTime t(2000U + yy, mo, dd, hh, mi, ss);
  if (!t.isValid()) return setStatus(PvStatus::ReadError, "invalid date read");
  uint8_t sr = 0;
  if (!readRegs(DS3231_REG_STATUS, &sr, 1)) return setStatus(PvStatus::ReadError, "status register read failed");
  timeValid = (sr & DS3231_OSF_BIT) == 0u;
  unix_ = t.unixtime();
  // Die temperature, logged as T_encl: 0x11 whole degrees (two's complement), 0x12 bits 7:6 quarters.
  // If only this read fails, the time is still good and T_encl stays empty in this row.
  if (readRegs(DS3231_REG_TEMP, b, 2)) temperatureC = (float)(int8_t)b[0] + 0.25f * (float)(b[1] >> 6);
  return setStatus(PvStatus::Ok, timeValid ? "" : "time not set");
}
