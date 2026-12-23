"""pv_ds18b20.cpp, the real file, compiled with a small fake of DallasTemperature 4.0.6 that follows its setResolution()."""
import subprocess

import pytest

from firmware.tools import pc_board

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

FAKES = {
    "Arduino.h": "#pragma once\n#include <cmath>\n#include <cstdint>\n#include <cstdio>\n#include <cstring>\n",
    "OneWire.h": """
#pragma once
#include "Arduino.h"
struct OneWire {
  explicit OneWire(int) {}
  static uint8_t crc8(const uint8_t *r, int) { return r[7]; }
};
""",
    # setResolution() writes the setting of a probe that shows another one, and copies it into the probe's EEPROM
    # (20 ms) unless setAutoSaveScratchPad(false) was called.
    "DallasTemperature.h": """
#pragma once
#include "OneWire.h"
#define DEVICE_DISCONNECTED_C -127
struct Probe {
  uint8_t setting;
  bool keeps_it;       // a clone that always answers with its own setting
  int eeprom_writes;
};
inline Probe probe[3] = {{0x7F, false, 0}, {0x1F, false, 0}, {0x1F, true, 0}};
class DallasTemperature {
 public:
  explicit DallasTemperature(OneWire *) {}
  void begin() {}
  uint8_t getDeviceCount() { return 3; }
  bool getAddress(uint8_t *rom, uint8_t i) { return memset(rom, i, 8); }
  void setAutoSaveScratchPad(bool on) { save_ = on; }
  void setResolution(uint8_t) {
    for (Probe &p : probe) {
      if (p.setting == 0x7F) continue;
      if (!p.keeps_it) p.setting = 0x7F;
      p.eeprom_writes += save_;
    }
  }
  void setWaitForConversion(bool) {}
  void requestTemperatures() {}
  float getTempC(const uint8_t *) { return 25; }

 private:
  bool save_ = true;
};
""",
    "main.cpp": """
#include "pv_ds18b20.h"
int main() {
  PvDs18b20 probes(4);
  for (int minute = 0; minute < 1440; minute++) probes.begin();   // the logger looks for new probes every minute
  for (const Probe &p : probe) printf("%02X %d\\n", p.setting, p.eeprom_writes);
}
""",
}


def test_the_search_for_new_probes_does_not_wear_out_their_eeprom(tmp_path):
    for name, text in FAKES.items():
        (tmp_path / name).write_text(text)
    src = pc_board.ROOT / "firmware/libraries/PvDaq/src"
    exe = tmp_path / "ds18b20.exe"
    subprocess.run([pc_board.find_gxx(), "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{tmp_path}", f"-I{src}",
                    str(tmp_path / "main.cpp"), str(src / "pv_ds18b20.cpp"), "-o", str(exe)], check=True)
    good, nine_bit, clone = subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout.splitlines()
    assert good == "7F 0"
    assert nine_bit == "7F 1"     # 12 bit from the first start on, also after the probe was without power
    assert clone == "1F 1"        # was 1440 a day; the data sheet promises 50,000, and that only up to 55 degC
