"""Part 2: Daily pump self-test pure-C classifier and schedule unit tests.

Compiles pv_selftest_logic.c on the PC via control.clib and checks every classification outcome
(PASS, CLOG, DRY_OR_OPEN, JAM), scheduling gates, soft-start settling, fault latch/reset, and
firmware wiring/config checks. Every input is synthetic."""
import ctypes
import math
import pathlib

import pytest

from control import clib
from data.schema import SELFTEST_RESULTS

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = (ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text(encoding="utf-8")
SKETCH = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")

PASS, CLOG, DRY_OR_OPEN, JAM = 1, 2, 3, 4
TRIP_NONE, TRIP_OVERCURRENT, TRIP_DRY, TRIP_SENSOR = 0, 1, 2, 3


def _cfg(**kw):
    d = dict(enabled=1, utc_min=360, window_min=30, run_ms=2000, settle_ms=1000,
             i_low_a=0.20, i_high_a=1.20, flow_min_lmin=0.30, min_pulses=5,
             pulses_per_l=5000.0, bat_min_v=12.2)
    d.update(kw)
    return clib.SelfTestCfg(**d)


def _body(name):
    return SKETCH.split(name)[1].split("\n}\n")[0]


# --- Pure C median and classifier tests ----------------------------------------------------------

def test_result_text_matches_schema():
    so = clib.lib()
    assert tuple(so.selftest_result_text(k).decode() for k in range(1, 5)) == SELFTEST_RESULTS
    assert so.selftest_result_text(0) == b""
    assert so.selftest_result_text(5) == b"?"


def test_selftest_median_handles_odd_even_nan_and_empty():
    so = clib.lib()
    arr = (ctypes.c_float * 5)(0.9, 0.5, 0.7, 0.6, 0.8)
    assert so.selftest_median(arr, 5) == pytest.approx(0.7)
    arr4 = (ctypes.c_float * 4)(0.9, 0.5, 0.7, 0.6)
    assert so.selftest_median(arr4, 4) == pytest.approx(0.65)
    arr_nan = (ctypes.c_float * 4)(float("nan"), 0.5, float("inf"), 0.7)
    assert so.selftest_median(arr_nan, 4) == pytest.approx(0.6)
    assert math.isnan(so.selftest_median(arr, 0))


@pytest.mark.parametrize("med_i,flow,pulses,trip,ppl,want", [
    (0.65, 1.20, 200, TRIP_NONE, 5000.0, PASS),
    (0.20, 0.30, 50, TRIP_NONE, 5000.0, PASS),           # exact lower bounds pass
    (1.20, 0.30, 50, TRIP_NONE, 5000.0, PASS),           # exact upper I bound passes
    (0.65, 0.29, 48, TRIP_NONE, 5000.0, CLOG),           # normal I, low calibrated flow
    (0.65, float("nan"), 10, TRIP_NONE, 5000.0, CLOG),   # calibrated but flow NaN -> CLOG
    (0.65, float("nan"), 4, TRIP_NONE, 0.0, CLOG),       # uncalibrated, pulses < min_pulses
    (0.65, float("nan"), 5, TRIP_NONE, 0.0, PASS),       # uncalibrated, pulses == min_pulses
    (0.19, 1.20, 200, TRIP_NONE, 5000.0, DRY_OR_OPEN),   # low current
    (float("nan"), 1.20, 200, TRIP_NONE, 5000.0, DRY_OR_OPEN),  # missing current reading
    (1.21, 1.20, 200, TRIP_NONE, 5000.0, JAM),           # high current
    (0.65, 1.20, 200, TRIP_OVERCURRENT, 5000.0, JAM),    # hardware overcurrent trip -> JAM
    (0.65, 1.20, 200, TRIP_DRY, 5000.0, DRY_OR_OPEN),    # hardware dry trip -> DRY_OR_OPEN
    (0.65, 1.20, 200, TRIP_SENSOR, 5000.0, DRY_OR_OPEN), # INA226 sensor trip -> DRY_OR_OPEN
])
def test_classifier_outcomes(med_i, flow, pulses, trip, ppl, want):
    so = clib.lib()
    cfg = _cfg(pulses_per_l=ppl)
    assert so.selftest_classify(ctypes.byref(cfg), med_i, flow, pulses, trip) == want


# --- Schedule, gates, settle window, fault latch & reset -----------------------------------------

def test_schedule_and_gates_allow_once_per_utc_day_in_auto_only():
    so = clib.lib()
    st = clib.SelfTest()
    cfg = _cfg()
    so.selftest_init(ctypes.byref(st), ctypes.byref(cfg))
    # 2026-11-25 06:00:00 UTC (09:00 Makkah)
    t_0600 = 1795586400
    assert (t_0600 % 86400) // 60 == 360

    # Refused outside AUTO, outside window, when tank_low, low battery, pump_fault, or !flow_ok
    assert so.selftest_maybe_start(ctypes.byref(st), clib.OFF, 0, 1, t_0600, 0, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.MANUAL, 0, 1, t_0600, 0, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 1, 1, t_0600, 0, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 0, t_0600, 0, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600 - 60, 0, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600 + 30 * 60, 0, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 1, 12.8, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 0, 12.1, 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 0, float("nan"), 0, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 0, 12.8, 1, 1, 0, 1000) == 0
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 0, 12.8, 0, 0, 0, 1000) == 0

    # All gates OK at 06:00 UTC -> starts
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 0, 12.8, 0, 1, 100, 1000) == 1
    assert st.active == 1

    # Samples during settle (< 1000 ms) are ignored (e.g. startup spike 2.0 A ignored!)
    so.selftest_sample(ctypes.byref(st), 1200, 2.0, 1)
    so.selftest_sample(ctypes.byref(st), 1999, 2.0, 1)
    assert st.n_samples == 0
    # Settled samples (>= 1000 ms) recorded
    for dt_ms, i_a in ((1000, 0.62), (1400, 0.68), (1800, 0.65)):
        so.selftest_sample(ctypes.byref(st), 1000 + dt_ms, i_a, 1)
    assert st.n_samples == 3

    out = clib.SelfTestOut()
    assert so.selftest_service(ctypes.byref(st), 2999, 250, 0, 0, 0, ctypes.byref(out)) == 0
    assert so.selftest_service(ctypes.byref(st), 3000, 250, 0, 0, 0, ctypes.byref(out)) == 1
    assert out.result == PASS and st.active == 0 and st.fault == 0
    assert out.median_i_a == pytest.approx(0.65)
    # 150 pulses / 5000 ppl * 60000 / 2000 = 0.90 L/min
    assert out.flow_lmin == pytest.approx(0.90) and out.pulses == 150

    # Same UTC day -> does NOT run a second time
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600 + 60, 0, 12.8, 0, 1, 250, 5000) == 0
    # Next UTC day -> runs again
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600 + 86400, 0, 12.8, 0, 1, 250, 9000) == 1


def test_the_two_seconds_count_from_the_start_of_the_pump():
    so, st, cfg, out = clib.lib(), clib.SelfTest(), _cfg(), clib.SelfTestOut()
    s, o = ctypes.byref(st), ctypes.byref(out)
    so.selftest_init(s, ctypes.byref(cfg))
    assert so.selftest_maybe_start(s, clib.AUTO, 0, 1, 1795586400, 0, 12.8, 0, 1, 100, 1000) == 1
    so.selftest_begin_run(s, 130, 7000)                       # the lines about the start took 6 s
    so.selftest_sample(s, 7999, 2.0, 1)                       # soft start: does not count
    so.selftest_sample(s, 8000, 0.65, 1)
    assert so.selftest_service(s, 8999, 280, 0, 0, 0, o) == 0
    assert so.selftest_service(s, 9000, 280, 0, 0, 0, o) == 1
    assert (out.result, out.run_ms, out.samples, out.pulses) == (PASS, 2000, 1, 150)


def test_failed_selftest_latches_fault_until_pump_reset_and_survives_restore():
    so = clib.lib()
    st = clib.SelfTest()
    cfg = _cfg()
    so.selftest_init(ctypes.byref(st), ctypes.byref(cfg))
    t_0600 = 1795586400
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, t_0600, 0, 12.8, 0, 1, 500, 0) == 1
    so.selftest_sample(ctypes.byref(st), 1500, 0.65, 1)  # normal I
    out = clib.SelfTestOut()
    # Only 10 pulses in 2 s -> 0.06 L/min < 0.30 L/min -> CLOG
    assert so.selftest_service(ctypes.byref(st), 2000, 510, 0, 0, 0, ctypes.byref(out)) == 1
    assert out.result == CLOG and st.fault == 1

    # Persisted across reboot via selftest_restore -> blocks next day too until PUMP RESET
    st2 = clib.SelfTest()
    so.selftest_init(ctypes.byref(st2), ctypes.byref(cfg))
    so.selftest_restore(ctypes.byref(st2), st.fault, st.last_day)
    assert st2.fault == 1
    assert so.selftest_maybe_start(ctypes.byref(st2), clib.AUTO, 0, 1, t_0600 + 86400, 0, 12.8, 0, 1, 510, 0) == 0

    # PUMP RESET clears latch
    so.selftest_clear_fault(ctypes.byref(st2))
    assert st2.fault == 0
    assert so.selftest_maybe_start(ctypes.byref(st2), clib.AUTO, 0, 1, t_0600 + 86400, 0, 12.8, 0, 1, 510, 0) == 1


def test_tank_low_during_selftest_aborts_without_pump_hardware_fault():
    so = clib.lib()
    st = clib.SelfTest()
    cfg = _cfg()
    so.selftest_init(ctypes.byref(st), ctypes.byref(cfg))
    assert so.selftest_maybe_start(ctypes.byref(st), clib.AUTO, 0, 1, 1795586400, 0, 12.8, 0, 1, 0, 0) == 1
    out = clib.SelfTestOut()
    assert so.selftest_service(ctypes.byref(st), 500, 0, 0, 0, 1, ctypes.byref(out)) == -1
    assert st.active == 0 and st.fault == 0


# --- Config and logger.ino wiring checks ---------------------------------------------------------

def test_selftest_config_assumptions_and_sketch_wiring():
    assert "#define ENABLE_PUMP_SELFTEST 1" in CONFIG
    for name in ("SELFTEST_UTC_MIN", "SELFTEST_WINDOW_MIN", "SELFTEST_RUN_MS",
                 "SELFTEST_SETTLE_MS", "SELFTEST_I_LOW_A", "SELFTEST_I_HIGH_A",
                 "SELFTEST_FLOW_MIN_LMIN", "SELFTEST_MIN_PULSES"):
        line = next(l for l in CONFIG.splitlines() if f"{name} =" in l)
        assert "[ASSUMPTION]" in line, line
    pf = SKETCH.split("bool pumpFault()")[1].splitlines()[0]
    assert "selftest.fault" in pf
    assert "selftest_clear_fault(&selftest);" in _body("void pumpCommand(const char *c) {")
    assert "selftest_abort(&selftest);" in _body("void ctrlCommand(const char *c) {")
    assert '"PUMP_FAULT"' in _body("void selftestLoop() {")
    start = _body("void selftestStart() {")
    assert start.index("pumpLog(") < start.index("selftest_begin_run(") < start.index("pump.request(1.0f);")
