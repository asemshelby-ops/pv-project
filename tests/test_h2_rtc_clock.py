"""PC regression tests for H2 RTC clock-handling fixes (docs/LOGGER_FIELD_AUDIT.md §H2).

Each fix is tested directly against the compiled firmware code via ctypes:
  (a) pv_ds3231.cpp compiled with a fake TwoWire / RTClib harness (OSF status register 0x0F).
  (b) pv_log_logic.c via firmware/tools/logger_sim.py (stopped clock detection).
  (c) pv_log_logic.c + data/schema.py + analysis/ingest.py + scada (estimated time fallback).
  (d) pv_log_logic.c + logger.ino NVS integration (hourly NVS save + boot drift event).
"""
import ctypes
import importlib.util
import math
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
  int temp_bytes = 2;
  uint8_t temp_regs[2] = {0x19, 0x40};  // the datasheet's example: 25.25 C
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
    if (reg_ == 0x11) {
      rx_len_ = g_i2c.temp_bytes < (int)qty ? g_i2c.temp_bytes : (int)qty;
      for (int i = 0; i < rx_len_; i++) rx_[i] = g_i2c.temp_regs[i];
      return (uint8_t)rx_len_;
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

void ds_set_temp(int bytes, uint8_t msb, uint8_t lsb) {
  g_i2c.temp_bytes = bytes;
  g_i2c.temp_regs[0] = msb;
  g_i2c.temp_regs[1] = lsb;
}

float ds_temp(void) { return g_rtc->temperatureC; }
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
    so.ds_set_temp.argtypes = [ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8]
    so.ds_temp.restype = ctypes.c_float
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


@needs_gxx
def test_a_failed_read_of_the_box_temperature_is_an_empty_value(ds3231_lib):
    """T_encl. RTClib's getTemperature() does not notice a failed read and returns 17.00 C (audit L2)."""
    so = ds3231_lib
    so.ds_reset()
    assert so.ds_begin() == 1
    for msb, lsb, celsius in ((0x19, 0x40, 25.25), (0x41, 0xC0, 65.75), (0xF5, 0xC0, -10.25), (0, 0, 0.0)):
        so.ds_set_temp(2, msb, lsb)
        assert so.ds_read() == 1 and so.ds_temp() == celsius
    for n in (0, 1):                                         # bytes that came
        so.ds_set_temp(n, 0x19, 0x40)
        assert so.ds_read() == 1 and math.isnan(so.ds_temp())        # the time of the row is still good
        assert so.ds_time_valid() == 1 and so.ds_unix() == 1795586400
    so.ds_set_temp(2, 0x19, 0x40)
    so.ds_set_bus(1, 1, 7, 0, 1, 0x00)
    assert so.ds_read() == 0 and math.isnan(so.ds_temp())    # no time: not the last temperature either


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


@needs_gcc
def test_fix_b_jump_then_freeze_reports_stopped_and_never_accepts_frozen_time():
    """Jump then freeze (+90 s or -100 s): must set ST_RTC_STOPPED, log rtc_stopped once,
    and never accept any frozen timestamp (even once elapsed uptime catches up to +90 s).
    A real advancing clock correction must still be confirmed and accepted."""
    ls = _load_logger_sim()
    st_stopped = 1 << STATUS_BITS["RTC_STOPPED"]
    st_invalid = 1 << STATUS_BITS["RTC_INVALID"]
    sf_rtc = 1 << SENSOR_BITS["rtc"]

    for jump_s in (90, -100):
        sim = ls.Sim()
        sim.run(2)  # rows 0..1: T0, T0+10 (base_unix = T0+10)
        frozen_unix = ls.T0_UNIX + 10 + jump_s
        restore = _freeze_rtc(sim, frozen_unix)
        sim.run(20)  # rows 2..21: frozen at jumped time

        frozen_rows = sim.rows[2:22]
        assert all(r["date"] == "" and r["time"] == "" for r in frozen_rows), (jump_s, frozen_rows)
        assert all(int(r["status"]) & st_invalid for r in frozen_rows), jump_s
        assert all(int(r["sens_fail"]) & sf_rtc for r in frozen_rows), jump_s
        # Row 2: 1st sighting (jump rejected); Row 3: 1st non-advancing; Row 4..21: ST_RTC_STOPPED
        assert not (int(frozen_rows[0]["status"]) & st_stopped), jump_s
        assert not (int(frozen_rows[1]["status"]) & st_stopped), jump_s
        assert all(int(r["status"]) & st_stopped for r in frozen_rows[2:]), jump_s
        assert [e for e, _ in sim.events() if e == "rtc_stopped"] == ["rtc_stopped"], jump_s

        # Real advancing clock correction (+3600 s) after the frozen episode still confirms on 2nd row
        restore()
        sim.rig.rtc_offset_s = 3600
        sim.run(3)
        assert sim.rows[22]["time"] == ""
        assert sim.rows[23]["time"] != "" and int(sim.rows[23]["status"]) == 0
        assert sim.rows[24]["time"] != "" and int(sim.rows[24]["status"]) == 0
        assert any(e == "rtc_jump" for e, _ in sim.events())


# =============================================================================================
# Fix (c): Failed RTC read with valid base time -> estimated time + ST_TIME_ESTIMATED
# =============================================================================================

@needs_gcc
def test_fix_c_failed_rtc_read_with_base_writes_estimated_time_and_keeps_detectors_running():
    """Fix (c): one failed RTC read after a valid base time writes the estimated UTC time
    (pvlog_time_at) + ST_TIME_ESTIMATED instead of empty date, keeping detectors running.
    A failed RTC read with NO base time (at boot) still writes empty date + ST_RTC_INVALID."""
    from control import clib

    ls = _load_logger_sim()

    # 1. Failed RTC read at row 2 after valid base time (rows 0..1)
    sim = ls.Sim()
    rows = sim.run(5, lambda k, rig: setattr(rig.rtc, "fail", k == 2))

    assert [r["date"] for r in rows] == ["2026-11-25"] * 5
    assert [r["time"] for r in rows] == ["06:00:00", "06:00:10", "06:00:20", "06:00:30", "06:00:40"]
    assert "TIME_ESTIMATED" in STATUS_BITS
    st_est = 1 << STATUS_BITS["TIME_ESTIMATED"]
    st_inv = 1 << STATUS_BITS["RTC_INVALID"]
    sf_rtc = 1 << SENSOR_BITS["rtc"]
    assert int(rows[2]["status"]) == st_est
    assert not (int(rows[2]["status"]) & st_inv)
    assert int(rows[2]["sens_fail"]) == sf_rtc
    assert rows[2]["f_rtc"] == "1"
    assert int(rows[3]["status"]) == 0 and int(rows[3]["sens_fail"]) == 0

    # Feed all 5 rows through the real C detector gate (pv_probe_logic.c):
    # row 2 stays dated -> PROBE_GATE_RUN (never skipped, detectors keep running!)
    c_so = clib.lib()
    cfg = clib.DetGateCfg(start_min=6 * 60, end_min=18 * 60, min_good_probes=3, reset_after_fails=5)
    gate = clib.DetGate()
    c_so.probe_det_gate_init(ctypes.byref(gate), ctypes.byref(cfg))
    for k, r in enumerate(rows):
        have_time = 1 if (r["date"] and r["time"]) else 0
        # 06:00 UTC = 09:00 local (Makkah UTC+3), inside 06:00..18:00 window
        t5 = (ctypes.c_float * 5)(40.0, 41.0, 42.0, 43.0, 44.0)
        out_t = (ctypes.c_double * 5)()
        n_good = ctypes.c_int(0)
        mask = ctypes.c_uint8(0)
        act = c_so.probe_det_gate_step(
            ctypes.byref(gate), have_time, 329, 9 * 60, t5, 0, 30.0, 800.0,
            out_t, ctypes.byref(n_good), ctypes.byref(mask))
        assert act & clib.PROBE_GATE_RUN, f"row {k} was skipped by detector gate"
        assert not (act & clib.PROBE_GATE_SKIPPED), f"row {k} set PROBE_GATE_SKIPPED"

    # 2. Failed RTC read with NO base time yet (row 0) still leaves date empty + ST_RTC_INVALID
    rig0 = ls.Rig()
    rig0.rtc.fail = True
    r0 = ls.Sim(rig0).run(1)[0]
    assert r0["date"] == "" and r0["time"] == ""
    assert int(r0["status"]) == st_inv
    assert not (int(r0["status"]) & st_est)


@needs_gcc
def test_fix_c_time_estimated_bit_preserved_in_schema_analysis_and_scada(tmp_path):
    """Fix (c): TIME_ESTIMATED is registered in data/schema.py and preserved end-to-end by
    analysis/ingest.py, analysis/daily_report.py, scada/ingest.py, scada/model.py,
    scada/alarms.py, scada/server.py, and scada/influx_bridge.py."""
    from analysis import daily_report, ingest as a_ingest
    from data.schema import decode_status, has_status
    from scada import historian, influx_bridge, model, server
    from scada.ingest import FolderIngest, SerialIngest

    assert "TIME_ESTIMATED" in STATUS_BITS
    st_est = 1 << STATUS_BITS["TIME_ESTIMATED"]
    assert decode_status(st_est) == ["TIME_ESTIMATED"]

    ls = _load_logger_sim()
    sim = ls.Sim()
    sim.run(6, lambda k, rig: setattr(rig.rtc, "present", k != 3))
    for path, data in sim.rig.card.items():
        (tmp_path / path.lstrip("/")).write_bytes(bytes(data))

    # 1. analysis/ingest.py preserves status bit, sets time_source='estimated', keeps detectors running
    df = a_ingest.read_logger(tmp_path)
    assert len(df) == 6
    assert has_status(df["status"], "TIME_ESTIMATED").sum() == 1
    assert bool(has_status(df["status"], "TIME_ESTIMATED").iloc[3])
    assert list(df["time_source"]) == ["rtc", "rtc", "rtc", "estimated", "rtc", "rtc"]
    assert (df["segment"] == 0).all()  # estimated row stays in the detector segment

    # 2. analysis/daily_report.py reports TIME_ESTIMATED in Logger health
    checks = {c["name"]: c for c in daily_report.sensor_checks(df)}
    assert "TIME_ESTIMATED 1" in checks["Logger health"]["note"]

    # 3. SCADA FolderIngest + model + alarms + server + influx_bridge preserve bit & time_source
    conn = historian.connect(":memory:")
    try:
        assert FolderIngest(conn, tmp_path).poll()["rows"] == 6
        rows = [dict(r) for r in conn.execute("SELECT * FROM samples ORDER BY t_utc")]
        assert len(rows) == 6
        est_row = rows[3]
        assert est_row["status"] == st_est
        assert est_row["time_source"] == "estimated"
        assert model.status_names(est_row["status"]) == ["TIME_ESTIMATED"]
        assert "ST.TIME_ESTIMATED" in {t.name for t in model.TAGS}
        h = {x["key"]: x for x in model.health(est_row)}
        assert h["rtc"]["state"] == "warn"
        assert "estimated" in h["rtc"]["detail"].lower()

        ser = server.series(conn, span=3600)
        assert ser["status"][3] == st_est
        ln = influx_bridge.sample_line(est_row, "live")
        assert "time_source=estimated" in ln and f"status={st_est}i" in ln
    finally:
        conn.close()

    # 4. SCADA SerialIngest also preserves TIME_ESTIMATED and time_source='estimated'
    sconn = historian.connect(":memory:")
    try:
        si = SerialIngest(sconn, "COM9")
        for line in sim.files["/20261125.csv"]:
            si.handle_line(line, wall=1e9)
        srows = [dict(r) for r in sconn.execute("SELECT t_utc, status, time_source FROM samples ORDER BY t_utc")]
        assert len(srows) == 6
        assert srows[3]["status"] == st_est and srows[3]["time_source"] == "estimated"
    finally:
        sconn.close()


# =============================================================================================
# Fix (d): NVS last accepted time (<= 1/hour) + boot drift event, NEVER auto-correct RTC
# =============================================================================================

@needs_gcc
def test_fix_d_nvs_saves_at_most_once_per_hour_and_never_saves_unaccepted_time():
    """Fix (d): last accepted RTC time is saved to NVS at most once per hour (3600 s),
    unaccepted/estimated times are never saved, and rapid reboots do not rewrite NVS early."""
    ls = _load_logger_sim()
    so = ls.lib()
    assert hasattr(so, "pvlog_nvs_take_save")

    # 1. Fresh boot (empty NVS), run 725 rows (2 h 0 min 50 s): saves at rows 0, 360, 720 only
    rig = ls.Rig()
    rig.convert_ms = 0
    sim = ls.Sim(rig, scan_every=10**6)
    saved_at = []
    for k in range(725):
        r = sim.cycle()
        out = ctypes.c_uint32(0)
        if so.pvlog_nvs_take_save(sim.L, int(r["uptime_ms"]), ctypes.byref(out)):
            saved_at.append((k, out.value))
    assert len(saved_at) == 3
    assert [k for k, _ in saved_at] == [0, 360, 720]
    assert [t for _, t in saved_at] == [ls.T0_UNIX, ls.T0_UNIX + 3600, ls.T0_UNIX + 7200]

    # 2. Invalid/failing RTC never saves anything to NVS
    rig_bad = ls.Rig()
    rig_bad.rtc_valid = False
    rig_bad.convert_ms = 0
    sim_bad = ls.Sim(rig_bad, scan_every=10**6)
    for _ in range(400):
        r = sim_bad.cycle()
        out = ctypes.c_uint32(0)
        assert so.pvlog_nvs_take_save(sim_bad.L, int(r["uptime_ms"]), ctypes.byref(out)) == 0

    # 3. Reboot 5 minutes after an NVS save: NVS must NOT be rewritten until >= 1 h past NVS
    rig_r = ls.Rig()
    rig_r.convert_ms = 0
    rig_r.rtc_offset_s = 300  # 5 min ahead of saved NVS time T0_UNIX
    sim_r = ls.Sim(rig_r, scan_every=10**6)
    so.pvlog_boot_rtc_check(sim_r.L, ls.T0_UNIX, 1, 1, ls.T0_UNIX + 300)
    writes = []
    for k in range(365):
        r = sim_r.cycle()
        out = ctypes.c_uint32(0)
        if so.pvlog_nvs_take_save(sim_r.L, int(r["uptime_ms"]), ctypes.byref(out)):
            writes.append((k, out.value))
    assert len(writes) == 1
    assert writes[0][0] == 330  # 300 s + 330*10 s = 3600 s past T0_UNIX
    assert writes[0][1] == ls.T0_UNIX + 3600


@needs_gcc
def test_fix_d_boot_logs_rtc_drift_from_nvs_without_autocorrecting():
    """Fix (d): at boot log an event saying how far the RTC is from NVS (+, -, invalid,
    unreadable, or no saved time). Never auto-correct the RTC or seed base_valid from NVS."""
    ls = _load_logger_sim()
    so = ls.lib()
    assert hasattr(so, "pvlog_boot_rtc_check")

    def boot_events(nvs_utc, rtc_ok, rtc_valid, rtc_unix):
        sim = ls.Sim()
        so.pvlog_boot_rtc_check(sim.L, nvs_utc, rtc_ok, rtc_valid, rtc_unix)
        line = ctypes.create_string_buffer(400)
        evs = []
        while so.pvlog_next_event(sim.L, 5000, line, 400):
            parts = line.value.decode().split(",", 4)
            evs.append((parts[3], parts[4]))
        return sim, evs

    # 1. No saved time in NVS (first boot)
    _, evs = boot_events(0, 1, 1, ls.T0_UNIX)
    assert len(evs) == 1 and evs[0][0] == "rtc_boot"
    assert "no saved" in evs[0][1].lower()

    # 2. RTC ahead of NVS by +7200 s (2 hours power off)
    _, evs = boot_events(ls.T0_UNIX, 1, 1, ls.T0_UNIX + 7200)
    assert len(evs) == 1 and evs[0][0] == "rtc_boot"
    assert "+7200 s" in evs[0][1]

    # 3. RTC behind NVS by -1800 s
    _, evs = boot_events(ls.T0_UNIX, 1, 1, ls.T0_UNIX - 1800)
    assert len(evs) == 1 and evs[0][0] == "rtc_boot"
    assert "-1800 s" in evs[0][1]

    # 4. Dead backup battery at boot (OSF=1, RTC reset to 2000-01-01):
    #    logs how far RTC is from NVS AND must NOT auto-correct or set base_valid!
    rig_dead = ls.Rig()
    rig_dead.rtc_valid = False
    rig_dead.rtc_offset_s = 946684800 - ls.T0_UNIX  # 2000-01-01 00:00:00 UTC
    sim_dead = ls.Sim(rig_dead)
    so.pvlog_boot_rtc_check(sim_dead.L, ls.T0_UNIX, 1, 0, 946684800)
    r0 = sim_dead.cycle()
    # Must NOT have auto-corrected or seeded time from NVS!
    assert r0["date"] == "" and r0["time"] == ""
    assert int(r0["status"]) == (1 << STATUS_BITS["RTC_INVALID"])
    assert r0["_path"] == "/nodate.csv"
    boot_ev = [d for e, d in sim_dead.events() if e == "rtc_boot"]
    assert len(boot_ev) == 1
    assert f"-{ls.T0_UNIX - 946684800} s" in boot_ev[0]

    # 5. RTC unreadable at boot: logs event with saved NVS time, still no auto-correct!
    rig_gone = ls.Rig()
    rig_gone.rtc.present = False
    sim_gone = ls.Sim(rig_gone)
    so.pvlog_boot_rtc_check(sim_gone.L, ls.T0_UNIX, 0, 0, 0)
    r0 = sim_gone.cycle()
    assert r0["date"] == "" and r0["time"] == ""
    assert int(r0["status"]) == (1 << STATUS_BITS["RTC_INVALID"])
    boot_ev = [d for e, d in sim_gone.events() if e == "rtc_boot"]
    assert len(boot_ev) == 1 and "2026-11-25" in boot_ev[0]

    # 6. logger.ino wires NVS boot check + hourly save, and NEVER calls rtc.set()
    sketch = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8")
    assert "pvlog_boot_rtc_check(" in sketch
    assert "pvlog_nvs_take_save(" in sketch
    assert '"last_utc"' in sketch
    assert "rtc.set(" not in sketch and "rtc_.adjust(" not in sketch


@needs_gcc
def test_pvlog_edge_ok_boundaries():
    """pvlog_edge_ok() requires an accepted time base, valid [2025..2100) range, an exact
    +1 s edge, agreement within +-3 s, and base age < 24.8 days."""
    ls = _load_logger_sim()
    so = ls.lib()
    sim = ls.Sim()
    # No accepted time base yet -> rejected even for an in-range +1 s edge
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX, ls.T0_UNIX + 1, ls.BOOT_MS + 1000) == 0

    sim.run(1)  # base_valid = 1, base_unix = T0_UNIX, base_ms = BOOT_MS
    ms1 = ls.BOOT_MS + 1000
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX, ls.T0_UNIX + 1, ms1) == 1
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX + 3, ls.T0_UNIX + 4, ms1) == 1   # +3 s boundary
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX - 3, ls.T0_UNIX - 2, ms1) == 1   # -3 s boundary
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX + 4, ls.T0_UNIX + 5, ms1) == 0   # +4 s rejected
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX - 4, ls.T0_UNIX - 3, ms1) == 0   # -4 s rejected
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX, ls.T0_UNIX + 2, ms1) == 0       # +2 s jump rejected
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX, ls.T0_UNIX, ms1) == 0           # unchanged rejected
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX + 1, ls.T0_UNIX, ms1) == 0       # backward rejected
    assert so.pvlog_edge_ok(sim.L, 946684800, 946684801, ms1) == 0             # year 2000 rejected
    # Base older than 24.8 days (0x80000000 ms) -> rejected
    assert so.pvlog_edge_ok(sim.L, ls.T0_UNIX, ls.T0_UNIX + 1, (ls.BOOT_MS + 0x80000000) & 0xFFFFFFFF) == 0

    # Range boundaries: exact T_MIN_UNIX accepted; T_MAX_UNIX rejected
    rig_min = ls.Rig()
    rig_min.rtc_offset_s = 1735689600 - ls.T0_UNIX
    sim_min = ls.Sim(rig_min)
    sim_min.run(1)
    assert so.pvlog_edge_ok(sim_min.L, 1735689600, 1735689601, ms1) == 1
    assert so.pvlog_edge_ok(sim_min.L, 1735689599, 1735689600, ms1) == 0
    rig_max = ls.Rig()
    rig_max.rtc_offset_s = 4102444799 - ls.T0_UNIX
    sim_max = ls.Sim(rig_max)
    sim_max.run(1)
    assert so.pvlog_edge_ok(sim_max.L, 4102444799, 4102444800, ms1) == 0
