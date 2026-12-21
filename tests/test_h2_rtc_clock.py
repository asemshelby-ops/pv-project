"""PC regression tests for H2 RTC clock-handling fixes (docs/LOGGER_FIELD_AUDIT.md §H2).

Each fix is tested directly against the compiled firmware code via ctypes:
  (a) pv_ds3231.cpp compiled with a fake TwoWire / RTClib harness (OSF status register 0x0F).
  (b) pv_log_logic.c via firmware/tools/logger_sim.py (stopped clock detection).
  (c) pv_log_logic.c + data/schema.py + analysis/ingest.py + scada (estimated time fallback).
  (d) pv_log_logic.c + logger.ino NVS integration (hourly NVS save + boot drift event).
"""
import ctypes
import importlib.util
import pathlib
import shutil
import subprocess
import tempfile

import pytest

from data.schema import SENSOR_BITS, STATUS_BITS

ROOT = pathlib.Path(__file__).resolve().parent.parent
PVDAQ_SRC = ROOT / "firmware/libraries/PvDaq/src"


def _load_logger_sim():
    spec = importlib.util.spec_from_file_location("logger_sim", ROOT / "firmware/tools/logger_sim.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_gxx():
    return shutil.which("g++")


def _find_gcc():
    return shutil.which("gcc")


needs_gxx = pytest.mark.skipif(_find_gxx() is None, reason="no g++")
needs_gcc = pytest.mark.skipif(_find_gcc() is None, reason="no gcc")


# =============================================================================================
# Fix (a): pv_ds3231.cpp — read status register 0x0F directly, never via RTClib lostPower()
# =============================================================================================

_ARDUINO_H = r"""
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
"""

_RTCLIB_H = r"""
#pragma once
#include <cstdint>
#include <ctime>

struct FakeI2cState {
  int ack = 1;
  int fail_time_endtx = 0;
  int time_bytes = 7;
  int fail_status_endtx = 0;
  int status_bytes = 1;
  uint8_t time_regs[7] = {0x00, 0x00, 0x06, 0x03, 0x25, 0x11, 0x26}; // 2026-11-25 06:00:00
  uint8_t status_reg = 0x00;
  uint8_t uninit_fail_byte = 0xFF;  // simulates RTClib 2.1.4 uninitialised stack byte on failure
  float die_temp = 35.25f;
  int status_reads = 0;
  int lost_power_calls = 0;
};

extern FakeI2cState g_i2c;

class TwoWire {
 public:
  void beginTransmission(uint8_t addr) {
    addr_ = addr;
    has_reg_ = false;
    reg_ = 0;
  }
  size_t write(uint8_t b) {
    if (!has_reg_) {
      reg_ = b;
      has_reg_ = true;
    }
    return 1;
  }
  uint8_t endTransmission(bool /*stop*/ = true) {
    if (!g_i2c.ack || addr_ != 0x68) return 2;
    if (reg_ == 0x00 && g_i2c.fail_time_endtx) return 2;
    if (reg_ == 0x0F && g_i2c.fail_status_endtx) return 2;
    return 0;
  }
  uint8_t requestFrom(uint8_t addr, uint8_t qty) {
    rx_pos_ = 0;
    rx_len_ = 0;
    if (!g_i2c.ack || addr != 0x68) return 0;
    if (reg_ == 0x00) {
      int n = g_i2c.time_bytes < (int)qty ? g_i2c.time_bytes : (int)qty;
      if (n < 0) n = 0;
      for (int i = 0; i < n && i < 7; i++) rx_[i] = g_i2c.time_regs[i];
      rx_len_ = n;
      return (uint8_t)n;
    }
    if (reg_ == 0x0F) {
      g_i2c.status_reads++;
      int n = g_i2c.status_bytes < (int)qty ? g_i2c.status_bytes : (int)qty;
      if (n < 0) n = 0;
      if (n >= 1) rx_[0] = g_i2c.status_reg;
      rx_len_ = n;
      return (uint8_t)n;
    }
    return 0;
  }
  int read() {
    if (rx_pos_ < rx_len_) return rx_[rx_pos_++];
    return -1;
  }

 private:
  uint8_t addr_ = 0;
  uint8_t reg_ = 0;
  bool has_reg_ = false;
  uint8_t rx_[16] = {};
  int rx_pos_ = 0;
  int rx_len_ = 0;
};

extern TwoWire Wire;

class DateTime {
 public:
  explicit DateTime(uint32_t t = 0) : unix_(t), valid_(true) {}
  DateTime(uint16_t y, uint8_t mo, uint8_t d, uint8_t hh, uint8_t mi, uint8_t ss) {
    static const uint8_t mdays[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    valid_ = (y >= 2000 && y <= 2099 && mo >= 1 && mo <= 12 && hh <= 23 && mi <= 59 && ss <= 59);
    if (valid_) {
      uint8_t dim = mdays[mo - 1];
      if (mo == 2 && ((y % 4 == 0 && y % 100 != 0) || (y % 400 == 0))) dim = 29;
      if (d < 1 || d > dim) valid_ = false;
    }
    if (!valid_) {
      unix_ = 0;
      return;
    }
    // Proleptic Gregorian civil-from-days inverse (H. Hinnant)
    int32_t yr = (int32_t)y - (mo <= 2 ? 1 : 0);
    int32_t era = (yr >= 0 ? yr : yr - 399) / 400;
    uint32_t yoe = (uint32_t)(yr - era * 400);
    uint32_t doy = (153u * (mo + (mo > 2 ? -3 : 9)) + 2u) / 5u + d - 1u;
    uint32_t doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
    int64_t days = (int64_t)era * 146097 + (int64_t)doe - 719468;
    unix_ = (uint32_t)(days * 86400 + hh * 3600 + mi * 60 + ss);
  }
  bool isValid() const { return valid_; }
  uint32_t unixtime() const { return unix_; }

 private:
  uint32_t unix_ = 0;
  bool valid_ = false;
};

class RTC_DS3231 {
 public:
  bool begin(TwoWire * /*wire*/) { return g_i2c.ack != 0; }
  bool lostPower() {
    g_i2c.lost_power_calls++;
    // RTClib 2.1.4 read_register() ignores I2C failure and returns an uninitialised byte.
    uint8_t b = (g_i2c.ack && !g_i2c.fail_status_endtx && g_i2c.status_bytes >= 1)
                    ? g_i2c.status_reg
                    : g_i2c.uninit_fail_byte;
    return (b >> 7) != 0;
  }
  void adjust(const DateTime & /*dt*/) { g_i2c.status_reg &= (uint8_t)~0x80u; }
  float getTemperature() { return g_i2c.die_temp; }
};
"""

_WRAP_CPP = r"""
#include <new>
#include "pv_ds3231.h"

FakeI2cState g_i2c;
TwoWire Wire;
alignas(PvDs3231) static unsigned char g_rtc_buf[sizeof(PvDs3231)];
static PvDs3231 *g_rtc = nullptr;

extern "C" {

void ds_reset(void) {
  if (g_rtc) g_rtc->~PvDs3231();
  g_i2c = FakeI2cState{};
  Wire = TwoWire{};
  g_rtc = new (g_rtc_buf) PvDs3231(Wire);
}

void ds_set_bus(int ack, int fail_time_endtx, int time_bytes,
                int fail_status_endtx, int status_bytes, uint8_t status_reg) {
  g_i2c.ack = ack;
  g_i2c.fail_time_endtx = fail_time_endtx;
  g_i2c.time_bytes = time_bytes;
  g_i2c.fail_status_endtx = fail_status_endtx;
  g_i2c.status_bytes = status_bytes;
  g_i2c.status_reg = status_reg;
}

int ds_begin(void) { return g_rtc->begin() ? 1 : 0; }
int ds_read(void) { return g_rtc->read() ? 1 : 0; }
int ds_time_valid(void) { return g_rtc->timeValid ? 1 : 0; }
uint32_t ds_unix(void) { return g_rtc->time().unixtime(); }
int ds_status_reads(void) { return g_i2c.status_reads; }
int ds_lost_power_calls(void) { return g_i2c.lost_power_calls; }

}  // extern "C"
"""


@pytest.fixture(scope="module")
def ds3231_lib():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pvds3231_"))
    (tmp / "Arduino.h").write_text(_ARDUINO_H, encoding="utf-8")
    (tmp / "RTClib.h").write_text(_RTCLIB_H, encoding="utf-8")
    (tmp / "wrap.cpp").write_text(_WRAP_CPP, encoding="utf-8")
    out = tmp / "pv_ds3231_test.dll"
    subprocess.run(
        [_find_gxx(), "-std=c++17", "-O2", "-fno-exceptions", "-fno-rtti",
         "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
         "-static-libgcc", "-static-libstdc++", f"-I{tmp}", f"-I{PVDAQ_SRC}",
         str(PVDAQ_SRC / "pv_ds3231.cpp"), str(tmp / "wrap.cpp"), "-o", str(out)],
        check=True,
    )
    so = ctypes.CDLL(str(out))
    so.ds_set_bus.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_uint8]
    so.ds_unix.restype = ctypes.c_uint32
    return so


@needs_gxx
def test_fix_a_ds3231_failed_status_read_never_latches_time_invalid(ds3231_lib):
    """Fix (a) latch bug: a failed I2C read of status register 0x0F (NACK or short byte count)
    in begin() or read() must NOT mark timeValid false or latch it across later healthy rows."""
    so = ds3231_lib
    so.ds_reset()

    # Clean boot (OSF=0): clock is valid
    so.ds_set_bus(1, 0, 7, 0, 1, 0x00)
    assert so.ds_begin() == 1
    assert so.ds_time_valid() == 1

    # Glitch during retry begin(): NACK on 0x0F, then short byte count (0 bytes instead of 1)
    so.ds_set_bus(1, 0, 7, 1, 1, 0x00)
    assert so.ds_begin() == 0
    assert so.ds_time_valid() == 1
    so.ds_set_bus(1, 0, 7, 0, 0, 0x00)
    assert so.ds_begin() == 0
    assert so.ds_time_valid() == 1

    # Glitch during read(): NACK on 0x0F, then short byte count (0 bytes)
    so.ds_set_bus(1, 0, 7, 1, 1, 0x00)
    assert so.ds_read() == 0
    assert so.ds_time_valid() == 1
    so.ds_set_bus(1, 0, 7, 0, 0, 0x00)
    assert so.ds_read() == 0
    assert so.ds_time_valid() == 1

    # Subsequent healthy row stays valid
    so.ds_set_bus(1, 0, 7, 0, 1, 0x00)
    assert so.ds_read() == 1
    assert so.ds_time_valid() == 1
    assert so.ds_unix() == 1795586400  # 2026-11-25 06:00:00 UTC


@needs_gxx
def test_fix_a_ds3231_reads_0x0f_every_row_without_lostpower(ds3231_lib):
    """Fix (a): pv_ds3231.cpp never calls RTClib lostPower(); reads 0x0F directly on every
    row and tracks OSF bit 7 dynamically (including recovery without reboot)."""
    so = ds3231_lib
    so.ds_reset()

    # Boot with OSF=1 -> timeValid false
    so.ds_set_bus(1, 0, 7, 0, 1, 0x80)
    assert so.ds_begin() == 1
    assert so.ds_time_valid() == 0
    assert so.ds_lost_power_calls() == 0
    assert so.ds_status_reads() >= 1

    # OSF clears on chip (non-OSF bits 0x7F set) -> next read() updates timeValid to 1
    so.ds_set_bus(1, 0, 7, 0, 1, 0x7F)
    before = so.ds_status_reads()
    assert so.ds_read() == 1
    assert so.ds_status_reads() == before + 1
    assert so.ds_time_valid() == 1

    # OSF sets mid-run (0x80) -> next read() updates timeValid to 0
    so.ds_set_bus(1, 0, 7, 0, 1, 0x80)
    assert so.ds_read() == 1
    assert so.ds_status_reads() == before + 2
    assert so.ds_time_valid() == 0

    # OSF clears again -> recovers on next read()
    so.ds_set_bus(1, 0, 7, 0, 1, 0x00)
    assert so.ds_read() == 1
    assert so.ds_status_reads() == before + 3
    assert so.ds_time_valid() == 1
    assert so.ds_lost_power_calls() == 0

    code_lines = [l.split("//", 1)[0]
                  for l in (PVDAQ_SRC / "pv_ds3231.cpp").read_text(encoding="utf-8").splitlines()]
    assert not any("lostPower" in l for l in code_lines)


# =============================================================================================
# Fix (b): pv_log_logic.c — reject stopped RTC clock (>= 5 s elapsed), 2 rows -> rtc_stopped
# =============================================================================================

def _freeze_rtc(sim, frozen_unix):
    """Replace rig.rtc_read with a frozen clock returning `frozen_unix`; returns restore fn."""
    orig = sim.rig.rtc_read

    def frozen_read(ctx, unix_s, valid):
        if not sim.rig._use(sim.rig.rtc):
            return 0
        unix_s[0] = frozen_unix
        valid[0] = int(sim.rig.rtc_valid)
        return 1

    sim.rig.rtc_read = frozen_read
    sim.io = sim.rig.io()

    def restore():
        sim.rig.rtc_read = orig
        sim.io = sim.rig.io()

    return restore


@needs_gcc
def test_fix_b_stopped_rtc_frozen_60_rows_rejected_and_logged(tmp_path):
    """Fix (b): RTC frozen for 60 rows -> no repeated timestamps accepted, rtc_stopped event
    logged once after 2 consecutive rows, ST_RTC_STOPPED set from 2nd frozen row onward,
    and analysis/ingest.py recovers all rows instead of dropping 59 duplicates."""
    from analysis import ingest

    ls = _load_logger_sim()
    sim = ls.Sim()
    sim.run(2)  # rows 0..1: 06:00:00, 06:00:10
    frozen_unix = ls.T0_UNIX + 10
    restore = _freeze_rtc(sim, frozen_unix)
    sim.run(60)  # rows 2..61: RTC frozen at 06:00:10 for 60 rows

    assert "RTC_STOPPED" in STATUS_BITS
    st_stopped = 1 << STATUS_BITS["RTC_STOPPED"]
    st_invalid = 1 << STATUS_BITS["RTC_INVALID"]
    sf_rtc = 1 << SENSOR_BITS["rtc"]

    frozen_rows = sim.rows[2:62]
    # No repeated timestamp accepted on any of the 60 frozen rows
    non_empty_times = [(r["date"], r["time"]) for r in sim.rows[:62] if r["time"]]
    assert len(non_empty_times) == len(set(non_empty_times)) == 2
    assert all(r["date"] == "" and r["time"] == "" for r in frozen_rows)
    assert all(int(r["sens_fail"]) & sf_rtc for r in frozen_rows)
    assert all(int(r["status"]) & st_invalid for r in frozen_rows)
    # 1st frozen row: rejected, not yet ST_RTC_STOPPED; 2nd..60th: ST_RTC_STOPPED set
    assert not (int(frozen_rows[0]["status"]) & st_stopped)
    assert all(int(r["status"]) & st_stopped for r in frozen_rows[1:])
    assert frozen_rows[-1]["f_rtc"] == "60"

    # Event "rtc_stopped" logged exactly once for the episode
    stopped_events = [d for e, d in sim.events() if e == "rtc_stopped"]
    assert len(stopped_events) == 1

    # Unfreeze and advance normally: recovers cleanly and clears ST_RTC_STOPPED
    restore()
    sim.run(2)
    assert sim.rows[62]["time"] != "" and int(sim.rows[62]["status"]) == 0
    assert sim.rows[63]["time"] != "" and int(sim.rows[63]["status"]) == 0

    # Offline analysis/ingest.py keeps all 64 rows (no duplicate-timestamp drop!)
    for path, data in sim.rig.card.items():
        (tmp_path / path.lstrip("/")).write_bytes(bytes(data))
    df = ingest.read_logger(tmp_path)
    assert len(df) == 64
    assert df.attrs["rows_duplicate"] == 0


@needs_gcc
def test_fix_b_stopped_rtc_respects_5s_uptime_threshold():
    """Fix (b): same RTC second with < 5 s uptime elapsed is NOT rejected; >= 5 s IS rejected."""
    ls = _load_logger_sim()
    so = ls.lib()
    sim = ls.Sim()

    # Row 0 at uptime 5000 ms -> T0 accepted
    sim.rig.ms = 5000
    r0 = ls.Row()
    so.pvlog_read(sim.L, ctypes.byref(sim.io), ctypes.byref(r0))
    assert r0.have_time == 1 and r0.unix_s == ls.T0_UNIX

    # Freeze RTC at T0
    _freeze_rtc(sim, ls.T0_UNIX)

    # 4999 ms later (< 5 s): must NOT be rejected as stopped
    sim.rig.ms = 5000 + 4999
    r1 = ls.Row()
    so.pvlog_read(sim.L, ctypes.byref(sim.io), ctypes.byref(r1))
    assert r1.have_time == 1 and r1.unix_s == ls.T0_UNIX
    # base_ms is now 9999

    # 5000 ms after base_ms (== 5 s): 1st rejected row, no rtc_stopped yet
    sim.rig.ms = 9999 + 5000
    r2 = ls.Row()
    so.pvlog_read(sim.L, ctypes.byref(sim.io), ctypes.byref(r2))
    assert r2.have_time == 0
    assert "RTC_STOPPED" in STATUS_BITS
    assert not (r2.status & (1 << STATUS_BITS["RTC_STOPPED"]))

    # Another 5000 ms later: 2nd consecutive stopped row -> ST_RTC_STOPPED + event queued
    sim.rig.ms = 9999 + 10000
    r3 = ls.Row()
    so.pvlog_read(sim.L, ctypes.byref(sim.io), ctypes.byref(r3))
    assert r3.have_time == 0
    assert r3.status & (1 << STATUS_BITS["RTC_STOPPED"])
    line = ctypes.create_string_buffer(400)
    ev_lines = []
    while so.pvlog_next_event(sim.L, sim.rig.ms, line, 400):
        ev_lines.append(line.value.decode())
    assert any(",rtc_stopped," in ln for ln in ev_lines)
