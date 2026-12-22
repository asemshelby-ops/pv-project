// DS3231 real-time clock (+ AT24C32 EEPROM on the same module, 0x57). Uses RTClib.
// The RTC holds UTC (firmware/tools/set_rtc.py); all logged timestamps are UTC. The logger
// adds UTC+3 (Makkah, no daylight saving) only for NASIM's inputs, whose solar geometry
// expects local time (export/c/nasim.c: tz_hours = 3).
#pragma once
#include <RTClib.h>
#include "pv_config.h"
#include "pv_device.h"

class PvDs3231 : public PvDevice {
 public:
  explicit PvDs3231(TwoWire &wire = Wire) : wire_(wire) {}
  bool begin() override;   // probe 0x68; reads status reg 0x0F (OSF) with byte count checked
  bool read() override;    // time + status reg 0x0F (OSF) + die temperature
  const char *name() const override { return "DS3231"; }

  void set(const DateTime &t) { rtc_.adjust(t); timeValid = true; }

  DateTime time() const { return DateTime(unix_); }   // time of the last read()
  float temperatureC = NAN;     // die temperature, 0.25 degC steps (for info only)
  bool timeValid = false;       // false when DS3231 OSF bit (0x0F bit 7) is set

 private:
  bool readRegs(uint8_t reg, uint8_t *b, uint8_t n);
  TwoWire &wire_;
  RTC_DS3231 rtc_;
  uint32_t unix_ = 0;   // stored as seconds: RTClib's DateTime has no copy-assignment
};
