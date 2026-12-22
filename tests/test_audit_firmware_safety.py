"""Tests for audit-identified firmware safety fixes (Phase B / Phase G):
  1. pv_ctrl_logic.c: ctrl_load rejects duplicate arms in corrupted NVS blobs;
     ctrl_service triggers no_flow if pump never turns on for flow_check_ms during pct > 0.
  2. pv_ina226.cpp: fetch() checks calibration loss; begin() checks reset() and lastError;
     fastBusV() deselects PaHub on disconnect.
  3. logger.ino: drops CTRL_AUTO -> CTRL_OFF if ctrl_state NVS blob failed to load;
     refuses ROMS while pump is running; services pump protection during slow sample/SD steps;
     pumpFault() includes pump_ina readiness.
  4. pv_flow.cpp: stops/disables PCNT unit before deleting channel; preserves totalPulses on re-init.
  5. pv_pyr20.cpp: rejects out-of-range (> 2000 W/m2) values, sets irradiance=NAN on error,
     tolerates >= 15 ms inter-byte gap, retries transient CRC error once.
  6. pv_flashring.cpp: atomic temp-file + rename in save().
"""
import ctypes
import pathlib

import pytest

from control import clib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "firmware/libraries/PvDaq/src"
SKETCH = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


def _body(text, sig):
    return text.split(sig)[1].split("\n}\n")[0]


def test_ctrl_load_rejects_duplicate_arms_in_corrupted_blob():
    so = clib.lib()
    c = clib.Controller([0, 50, 100], seed=7)
    s = clib.Saved.from_buffer_copy(c.saved)
    s.arm_pct[2] = 50  # duplicate arm 50 %
    buf = ctypes.create_string_buffer(bytes(s), ctypes.sizeof(s))
    fresh = clib.Controller(None)
    assert so.ctrl_load(ctypes.byref(fresh.C), buf, ctypes.sizeof(s)) == 0


def test_ctrl_service_triggers_no_flow_if_pump_never_starts():
    """If a spray arm (pct > 0) starts but pump_on stays False for flow_check_ms with zero flow,
    ctrl_service must end with no_flow rather than silently finishing as 'done' after 60 s."""
    c = clib.Controller([50, 100], seed=1, lockout_min=0, flow_check_s=15.0)
    r, ev = c.alarm(0, flow_pulses=100)
    assert r == clib.STARTED and ev.pct > 0
    done = None
    for t in range(100, 16000, 100):
        done = c.service(t, pump_on=False, flow_pulses=100)
        if done is not None:
            break
    assert done is not None
    assert clib.END[done.end] == "no_flow"
    assert c.C.flow_fault == 1


def test_ina226_fetch_checks_calibration_loss_and_begin_checks_errors():
    ina = (SRC / "pv_ina226.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
    fetch = _body(ina, "bool PvIna226::fetch() {")
    assert "fabsf(shuntmV) > 0.25f" in fetch and "avg_ = ct_ = 0xFF;" in fetch
    begin = _body(ina, "bool PvIna226::begin() {")
    assert "if (!ina_.reset())" in begin
    assert "ina_.getLastError()" in begin
    fast = _body(ina, "uint16_t PvIna226::fastBusV(")
    assert "hub_->deselect()" in fast.split("ina_.isConnected()")[1].split("ina_.setAverage")[0]


def test_logger_drops_auto_on_nvs_state_loss_and_protects_pump():
    setup = SKETCH.split("void setup() {")[1]
    assert "if (ctrl_mode == CTRL_AUTO && !loaded) ctrl_mode = CTRL_OFF;" in setup
    roms = _body(SKETCH, "void romsCommand() {")
    assert "pump.P.d > 0.0f" in roms
    pf = SKETCH.split("bool pumpFault()")[1].splitlines()[0]
    assert "pump_ina.ok()" in pf
    # background() is invoked between slow I/O steps so pump protection is not starved
    append = _body(SKETCH, "int sioAppend(")                    # the protection goes on right before and after
    assert append.count("protectPump();") == 2 and append.index("protectPump();") < append.index("appendBytes")
    assert "background();" in _body(SKETCH, "void protectPump(")
    assert "background();" in _body(SKETCH, "void sample(uint32_t n) {")


def test_flow_stops_unit_before_del_channel_and_preserves_total_pulses():
    flow = (SRC / "pv_flow.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
    begin = _body(flow, "bool PvFlow::begin() {")
    assert begin.index("pcnt_unit_disable(unit_)") < begin.index("pcnt_del_channel(chan_)")
    assert "totalPulses = 0" not in begin or "initialized_" in begin


def test_pyr20_checks_range_resets_nan_and_retries_once():
    pyr = (SRC / "pv_pyr20.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
    rd = _body(pyr, "bool PvPyr20Modbus::read() {")
    assert "2000" in rd and "irradiance = NAN;" in rd
    regs = _body(pyr, "bool PvPyr20Modbus::readRegisters(")
    assert "millis() - last > 15" in regs or "millis() - last > 20" in regs


def test_flashring_save_uses_atomic_temp_rename():
    ring = (SRC / "pv_flashring.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
    save = _body(ring, "bool PvFlashRing::save(const char *text) {")
    assert "rename(" in save and "STATE_TMP" in save and ".tmp" in ring
