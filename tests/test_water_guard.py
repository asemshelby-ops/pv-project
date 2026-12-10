"""Part 1: Water guard unit tests (daily litre cap + float switch input).

Compiles and runs the firmware's pure C modules (pv_ctrl_logic.c, pv_float_logic.c) on the PC
plus structural checks on pv_config.h, PINMAP.md, and logger.ino. Every input is synthetic."""
import ctypes
import math
import pathlib

import pytest

from control import clib
from data.schema import CTRL_EVENTS_COLUMNS

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = (ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text(encoding="utf-8")
PINMAP = (ROOT / "firmware/PINMAP.md").read_text(encoding="utf-8")
SKETCH = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


def _body(name):
    return SKETCH.split(name)[1].split("\n}\n")[0]


def _run_spray(c, t_ms, pulses_in_event, pulses_start, unix_s=None):
    """Trigger one alarm and run a full spray event delivering pulses_in_event flow pulses."""
    r, ev = c.alarm(t_ms, unix_s=unix_s, flow_pulses=pulses_start)
    assert r == clib.STARTED, clib.SKIP[ev.skip]
    done = c.service(t_ms + 60_000, ev.pct > 0, flow_pulses=pulses_start + pulses_in_event)
    assert done is not None and clib.END[done.end] == "done"
    return done, t_ms + 60_000, pulses_start + pulses_in_event


# --- Daily litre integration, NVS persistence, UTC day rollover, cap & fallback ------------------

def test_litres_integrate_per_spray_and_hit_cap_litres_without_using_arm():
    # 5000 pulses/L, cap 4.0 L: 2 sprays of 2.0 L each hit 4.0 L -> 3rd alarm skips cap_litres
    c = clib.Controller([50, 100], seed=1, lockout_min=0, max_events_day=20,
                        max_spray_s_day=3600, max_l_day=4.0, pulses_per_l=5000.0)
    assert c.so.ctrl_litre_cap_active(ctypes.byref(c.C)) == 1
    t, p = 0, 100
    _, t, p = _run_spray(c, t, 10_000, p)   # +2.0 L
    assert c.litres_day() == pytest.approx(2.0)
    _, t, p = _run_spray(c, t + 1000, 10_000, p)   # +2.0 L -> 4.0 L
    assert c.litres_day() == pytest.approx(4.0)

    pos_before = (c.C.s.block, c.C.s.pos, c.C.s.next_event_id)
    r, ev = c.alarm(t + 2000, flow_pulses=p)
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == "cap_litres"
    assert (c.C.s.block, c.C.s.pos, c.C.s.next_event_id) == pos_before
    line = clib.event_line(ev, "2026-11-25,08:00:00", "controller", pulses_per_l=5000.0)
    row = dict(zip(CTRL_EVENTS_COLUMNS, line.split(",")))
    assert row["skip"] == "cap_litres" and row["event_id"] == ""


def test_litres_day_survives_reboot_and_resets_at_utc_day_change():
    t0_unix = 1795586400  # 2026-11-25 06:00:00 UTC
    c = clib.Controller([50, 100], seed=2, lockout_min=0, max_l_day=4.0, pulses_per_l=1000.0)
    _, t, p = _run_spray(c, 0, 2500, 0, unix_s=t0_unix)   # 2.5 L
    assert c.litres_day(t0_unix + 60) == pytest.approx(2.5)

    # Reboot: saved NVS blob preserves litres_day
    c2 = clib.Controller.reboot(c.saved, lockout_min=0, max_l_day=4.0, pulses_per_l=1000.0)
    assert c2.litres_day(t0_unix + 120) == pytest.approx(2.5)
    _, t, p = _run_spray(c2, t + 1000, 1600, p, unix_s=t0_unix + 120)   # 4.1 L >= 4.0 L
    assert c2.litres_day(t0_unix + 180) == pytest.approx(4.1)

    r, ev = c2.alarm(t + 2000, unix_s=t0_unix + 200, flow_pulses=p)
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == "cap_litres"

    # Next UTC day: ctrl_litres_day reports 0 immediately and next alarm is allowed
    next_day = t0_unix + 86400
    assert c2.litres_day(next_day) == 0.0
    r2, _ = c2.alarm(t + 3000, unix_s=next_day, flow_pulses=p)
    assert r2 == clib.STARTED
    assert c2.C.s.litres_day == 0.0


def test_reset_litres_day_persists_to_nvs_and_reallows_spraying():
    c = clib.Controller([50, 100], seed=1, lockout_min=0, max_l_day=2.0, pulses_per_l=1000.0)
    _, t, p = _run_spray(c, 0, 2500, 0)
    assert c.alarm(t + 1000, flow_pulses=p)[0] == clib.SKIPPED
    c.reset_litres_day()
    c2 = clib.Controller.reboot(c.saved, lockout_min=0, max_l_day=2.0, pulses_per_l=1000.0)
    assert c2.litres_day() == 0.0
    assert c2.alarm(t + 2000, flow_pulses=p)[0] == clib.STARTED


def test_corrupted_nvs_litres_day_rejected():
    so = clib.lib()
    c = clib.Controller([50, 100], seed=1)
    for bad_val in (-0.1, float("nan"), float("inf")):
        s = clib.Saved.from_buffer_copy(c.saved)
        s.litres_day = bad_val
        buf = ctypes.create_string_buffer(bytes(s), ctypes.sizeof(s))
        fresh = clib.Controller(None)
        assert so.ctrl_load(ctypes.byref(fresh.C), buf, ctypes.sizeof(s)) == 0


def test_uncalibrated_flow_sensor_disables_litre_cap_and_falls_back_to_spray_seconds():
    # FLOW_PULSES_PER_L == 0 -> litre cap inactive; spray-seconds cap (120 s) still stops 3rd event
    c = clib.Controller([50, 100], seed=1, lockout_min=0, max_events_day=20,
                        max_spray_s_day=120, max_l_day=0.01, pulses_per_l=0.0)
    assert c.so.ctrl_litre_cap_active(ctypes.byref(c.C)) == 0
    t, p = 0, 0
    _, t, p = _run_spray(c, t, 50_000, p)
    assert c.litres_day() == 0.0
    _, t, p = _run_spray(c, t + 1000, 50_000, p)
    assert c.litres_day() == 0.0
    r, ev = c.alarm(t + 2000, flow_pulses=p)
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == "cap_spray"


def test_water_guard_disabled_flag_turns_off_litre_cap():
    c = clib.Controller([50, 100], seed=1, lockout_min=0, max_l_day=0.0, pulses_per_l=1000.0)
    assert c.so.ctrl_litre_cap_active(ctypes.byref(c.C)) == 0
    _, t, p = _run_spray(c, 0, 10_000, 0)
    assert c.litres_day() == pytest.approx(10.0)
    assert c.alarm(t + 1000, flow_pulses=p)[0] == clib.STARTED


# --- Float switch pure C debounce logic (pv_float_logic.c) ---------------------------------------

def test_float_init_is_failsafe_at_boot():
    so = clib.lib()
    f = clib.FloatGuard()
    # low_level=1 (HIGH = tank low / broken wire with external pull-up)
    so.float_init(ctypes.byref(f), 2000, 1, 1, 0)
    assert f.tank_low == 1 and f.raw_low == 1 and f.pending == 0
    so.float_init(ctypes.byref(f), 2000, 1, 0, 0)
    assert f.tank_low == 0 and f.raw_low == 0 and f.pending == 0


def test_float_debounce_ignores_slosh_and_triggers_at_exact_boundary():
    so = clib.lib()
    f = clib.FloatGuard()
    so.float_init(ctypes.byref(f), 2000, 1, 0, 100)  # boot OK (LOW)

    # Brief HIGH glitch for 1999 ms then back to LOW: must NOT trip
    assert so.float_update(ctypes.byref(f), 1, 1000) == 0
    assert so.float_update(ctypes.byref(f), 1, 2999) == 0
    assert f.tank_low == 0 and f.pending == 1
    assert so.float_update(ctypes.byref(f), 0, 3000) == 0
    assert f.tank_low == 0 and f.pending == 0

    # Sustained HIGH for exactly 2000 ms: triggers +1 (OK -> LOW) once
    assert so.float_update(ctypes.byref(f), 1, 5000) == 0
    assert so.float_update(ctypes.byref(f), 1, 6999) == 0
    assert so.float_update(ctypes.byref(f), 1, 7000) == 1
    assert f.tank_low == 1 and f.pending == 0
    assert so.float_update(ctypes.byref(f), 1, 9000) == 0  # no repeat event

    # Recovery LOW for 2000 ms: triggers -1 (LOW -> OK) once
    assert so.float_update(ctypes.byref(f), 0, 10_000) == 0
    assert so.float_update(ctypes.byref(f), 0, 11_999) == 0
    assert f.tank_low == 1
    assert so.float_update(ctypes.byref(f), 0, 12_000) == -1
    assert f.tank_low == 0


def test_float_debounce_millis_wraparound_and_zero_debounce():
    so = clib.lib()
    f = clib.FloatGuard()
    start = 0xFFFF_FE00
    so.float_init(ctypes.byref(f), 2000, 1, 0, start)
    assert so.float_update(ctypes.byref(f), 1, 0xFFFF_FF00) == 0
    assert so.float_update(ctypes.byref(f), 1, (0xFFFF_FF00 + 1999) & 0xFFFF_FFFF) == 0
    assert so.float_update(ctypes.byref(f), 1, (0xFFFF_FF00 + 2000) & 0xFFFF_FFFF) == 1
    assert f.tank_low == 1

    # Zero debounce transitions immediately; low_level=0 polarity
    so.float_init(ctypes.byref(f), 0, 0, 1, 0)
    assert f.tank_low == 0
    assert so.float_update(ctypes.byref(f), 0, 50) == 1
    assert f.tank_low == 1


# --- Controller + tank_low gate and mid-spray abort ----------------------------------------------

def test_tank_low_skips_alarm_without_using_arm():
    c = clib.Controller([0, 30, 50, 70, 100], seed=1)
    r, ev = c.alarm(0, tank_low=True)
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == "tank_low"
    assert c.C.s.next_event_id == 1 and (c.C.s.block, c.C.s.pos) == (0, 0) and c.C.duty == 0
    assert c.alarm(10_000, tank_low=False)[0] == clib.STARTED


def test_tank_low_mid_spray_aborts_pump_and_preserves_litres_sprayed():
    c = clib.Controller([50, 100], seed=1, lockout_min=0, max_l_day=4.0, pulses_per_l=1000.0)
    r, ev = c.alarm(0, flow_pulses=100)
    assert r == clib.STARTED and ev.pct > 0
    assert c.service(10_000, True, flow_pulses=600, tank_low=False) is None
    done = c.service(12_000, True, flow_pulses=750, tank_low=True)
    assert done is not None and clib.END[done.end] == "tank_low"
    assert c.C.active == 0 and c.C.duty == 0.0
    assert c.litres_day() == pytest.approx(0.65)   # 650 / 1000 L saved


def test_arm_0_is_not_aborted_by_tank_low_mid_event():
    seed = 1
    while clib.block_order(seed, 0, 2)[0] != 0:
        seed += 1
    c = clib.Controller([0, 50], seed=seed, lockout_min=0)
    r, ev = c.alarm(0)
    assert r == clib.STARTED and ev.pct == 0
    assert c.service(10_000, False, tank_low=True) is None
    done = c.service(60_000, False, tank_low=True)
    assert done is not None and clib.END[done.end] == "done"


# --- Config, PINMAP, and sketch wiring checks ----------------------------------------------------

def test_config_flags_pins_and_assumptions():
    assert "#define ENABLE_WATER_GUARD 1" in CONFIG
    assert "#define HAS_FLOAT 0" in CONFIG
    assert "constexpr int FLOAT_SWITCH = 39;" in CONFIG
    assert "constexpr float CTRL_MAX_L_DAY = 4.0f;" in CONFIG
    assert "constexpr uint32_t FLOAT_DEBOUNCE_MS = 2000;" in CONFIG
    assert "constexpr int FLOAT_LOW_LEVEL = 1;" in CONFIG
    for name in ("CTRL_MAX_L_DAY", "FLOAT_DEBOUNCE_MS", "FLOAT_LOW_LEVEL"):
        line = next(l for l in CONFIG.splitlines() if f"{name} =" in l)
        assert "[ASSUMPTION]" in line, line
    assert "| Tank float switch | **39**" in PINMAP


def test_sketch_wires_water_guard_float_switch_and_water_command():
    setup = SKETCH.split("void setup() {")[1]
    assert "ctrl_litre_cap_active(&ctrl)" in setup
    assert "FLOW_PULSES_PER_L is 0" in setup
    assert "pinMode(pins::FLOAT_SWITCH, INPUT);" in setup
    assert "float_init(&float_guard" in setup
    assert '"TANK_LOW"' in setup

    alarm = _body("void ctrlAlarm(const pvlog_row_t &row, float score) {")
    assert "in.tank_low = tankLow();" in alarm
    assert "CTRL_SKIP_TANK_LOW" in alarm and '"TANK_LOW"' in alarm

    cloop = _body("void ctrlLoop() {")
    assert "t.tank_low = tankLow();" in cloop

    floop = _body("void floatLoop() {")
    assert "float_update(&float_guard" in floop and '"TANK_LOW"' in floop and "pump.off();" in floop

    pcmd = _body("void pumpCommand(const char *c) {")
    assert "tankLow()" in pcmd

    cmd = _body("void command(const char *c) {")
    assert 'else if (!strcmp(c, "WATER")) waterCommand();' in cmd
    assert "#if" not in cmd
