"""Batch B unit tests: Part 4 (marker press codes), Part 5 (probe cross-check + CSV v7 + PC drop),
Part 6 (return-to-trend lockout), and Part 7 (spray-block scheduler + PC generator).

Every input is synthetic."""
import ctypes
import math
import pathlib

import pandas as pd
import pytest

from analysis import fake_logger, ingest
from control import clib, design, schedule
from data import synth
from data.schema import (CTRL_EVENTS_COLUMNS, LOGGER_CSV_VERSION, LOGGER_V7_COLUMNS,
                         MARKER_CODES, decode_probe_flags)
from scada import historian, ingest as scada_ingest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = (ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text(encoding="utf-8")
SKETCH = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


# ================================================================================================
# Part 4: Marker press codes (pv_marker_logic.c)
# ================================================================================================

def _mk_init(debounce=40, min_press=50, window=2000, long_ms=2000, initial=0):
    so = clib.lib()
    m = clib.MarkerDec()
    cfg = clib.MarkerCfg(debounce_ms=debounce, min_press_ms=min_press,
                         window_ms=window, long_ms=long_ms)
    so.marker_init(ctypes.byref(m), ctypes.byref(cfg), initial, 0)
    return so, m


def _feed(so, m, events):
    """Feed [(t_ms, pressed), ...] and return list of (code, ts_ms) emitted."""
    out = []
    ts = ctypes.c_uint32(0)
    for t_ms, p in events:
        c = so.marker_update(ctypes.byref(m), int(p), t_ms & 0xFFFF_FFFF, ctypes.byref(ts))
        if c:
            out.append((c, ts.value))
    return out


def test_marker_codes_1_2_3_short_and_long_press():
    so, m = _mk_init()
    for k, name in MARKER_CODES.items():
        assert so.marker_code_text(k).decode() == name

    # 1 short press (120 ms hold) -> panel_cleaned after 2 s window
    got = _feed(so, m, [(100, 1), (140, 1), (260, 0), (300, 0), (2139, 0), (2140, 0)])
    assert got == [(1, 140)]

    # 2 short presses within 2 s -> tank_refilled
    got = _feed(so, m, [
        (5000, 1), (5040, 1), (5150, 0), (5190, 0),
        (5400, 1), (5440, 1), (5550, 0), (5590, 0),
        (7040, 0),
    ])
    assert got == [(2, 5040)]

    # 3 short presses within 2 s -> shade_cloth_on
    got = _feed(so, m, [
        (10000, 1), (10040, 1), (10120, 0), (10160, 0),
        (10300, 1), (10340, 1), (10420, 0), (10460, 0),
        (10600, 1), (10640, 1), (10720, 0), (10760, 0),
        (12040, 0),
    ])
    assert got == [(3, 10040)]

    # 1 long press (>= 2000 ms) -> shade_cloth_off, and release does NOT emit a short tap
    got = _feed(so, m, [
        (20000, 1), (20040, 1), (22039, 1), (22040, 1),
        (22500, 0), (22540, 0), (25000, 0),
    ])
    assert got == [(4, 20040)]


def test_marker_ignores_bounce_very_short_press_and_boot_held():
    # Contact bounce (< 40 ms) ignored
    so, m = _mk_init(debounce=40, min_press=50)
    got = _feed(so, m, [(100, 1), (120, 0), (130, 1), (150, 0), (3000, 0)])
    assert got == []

    # Very short press: debounces cleanly (debounce=20 ms) but held only 35 ms (< min_press=50 ms)
    so2, m2 = _mk_init(debounce=20, min_press=50)
    got2 = _feed(so2, m2, [(100, 1), (120, 1), (135, 0), (155, 0), (3000, 0)])
    assert got2 == []

    # Button already held at boot must not fire until released and pressed fresh
    so3, m3 = _mk_init(initial=1)
    got3 = _feed(so3, m3, [(3000, 1), (3100, 0), (3140, 0), (6000, 0)])
    assert got3 == []


def test_markers_csv_5col_and_old_3col_load_in_ingest_and_scada(tmp_path):
    p_new = tmp_path / "markers_new.csv"
    p_new.write_text(
        "date,time,millis,code,meaning\n"
        "2026-11-25,06:00:05.123,10123,1,panel_cleaned\n"
        "2026-11-25,06:05:00.000,305000,2,tank_refilled\n",
        encoding="utf-8",
    )
    df, no_time = ingest.read_markers(p_new)
    assert no_time == 0 and len(df) == 2
    assert list(df["code"]) == ["1", "2"] and list(df["meaning"]) == ["panel_cleaned", "tank_refilled"]

    conn = historian.connect(":memory:")
    try:
        assert scada_ingest._store_marker(conn, "2026-11-25,06:00:05.123,10123", "test")
        assert scada_ingest._store_marker(
            conn, "2026-11-25,06:05:00.000,305000,2,tank_refilled", "test")
        rows = conn.execute("SELECT millis, note FROM markers ORDER BY millis").fetchall()
        assert [(r["millis"], r["note"]) for r in rows] == [(10123, None), (305000, "tank_refilled")]
    finally:
        conn.close()


# ================================================================================================
# Part 5: Probe cross-check (pv_probe_logic.c) + PC analysis drop-flagged
# ================================================================================================

def _probe_init(check_s=600, fault_checks=3, dev_max_c=3.0, lsb_c=0.0625, median_move_c=0.0625):
    so = clib.lib()
    p = clib.ProbeCheck()
    cfg = clib.ProbeCfg(enabled=1, check_s=check_s, fault_checks=fault_checks,
                        dev_max_c=dev_max_c, lsb_c=lsb_c, median_move_c=median_move_c)
    so.probe_init(ctypes.byref(p), ctypes.byref(cfg))
    return so, p


def test_probe_deviation_flags_after_30_min_and_clears_on_recovery():
    so, p = _probe_init()
    arr = lambda vals: (ctypes.c_float * 5)(*vals)
    # T3 is +4.0 C above median (45.0 C) for 3 consecutive 10-min checks (0, 600, 1200 s)
    assert so.probe_update(ctypes.byref(p), 0, arr([45.0, 45.1, 49.1, 44.9, 45.0])) == 0
    assert so.probe_update(ctypes.byref(p), 300, arr([45.0, 45.1, 49.1, 44.9, 45.0])) == 0  # < 10 min skipped
    assert so.probe_update(ctypes.byref(p), 600, arr([45.2, 45.3, 49.3, 45.1, 45.2])) == 0  # check 2
    changed = so.probe_update(ctypes.byref(p), 1200, arr([45.4, 45.5, 49.5, 45.3, 45.4]))   # check 3 -> flag!
    assert changed == (1 << 2) and p.flags == (1 << 2)
    assert decode_probe_flags(p.flags) == ["T3_DEV"]

    # T3 recovers at next check -> cleared
    changed2 = so.probe_update(ctypes.byref(p), 1800, arr([45.6, 45.7, 45.6, 45.5, 45.6]))
    assert changed2 == (1 << 2) and p.flags == 0


def test_probe_stuck_flags_only_when_median_moved():
    so, p = _probe_init()
    arr = lambda vals: (ctypes.c_float * 5)(*vals)
    # Steady night (median unchanged at 25.0): T1..T5 all constant -> NO stuck fault
    for step in range(5):
        assert so.probe_update(ctypes.byref(p), step * 600, arr([25.0] * 5)) == 0
    assert p.flags == 0

    # Morning warmup: T2 stays frozen at 25.0000 while median rises from 25.0 -> 26.5 over 3 checks
    so2, p2 = _probe_init()
    assert so2.probe_update(ctypes.byref(p2), 0, arr([25.0, 25.0, 25.0, 25.0, 25.0])) == 0     # anchor
    assert so2.probe_update(ctypes.byref(p2), 600, arr([25.5, 25.0, 25.5, 25.5, 25.5])) == 0   # stuck 1
    assert so2.probe_update(ctypes.byref(p2), 1200, arr([26.0, 25.0, 26.0, 26.0, 26.0])) == 0  # stuck 2
    changed = so2.probe_update(ctypes.byref(p2), 1800, arr([26.5, 25.0, 26.5, 26.5, 26.5]))    # stuck 3 -> flag!
    assert changed == (1 << (1 + 5)) and decode_probe_flags(p2.flags) == ["T2_STUCK"]

    # T2 moves by 1 LSB (0.0625 C) -> clears stuck flag
    changed_clr = so2.probe_update(ctypes.byref(p2), 2400, arr([27.0, 25.0625, 27.0, 27.0, 27.0]))
    assert changed_clr == (1 << (1 + 5)) and p2.flags == 0


def test_pc_ingest_keeps_probe_flagged_rows_as_degraded_and_loads_old_csv_v6(tmp_path):
    days, _ = synth.generate(seed=5, n_days=1, hard=False)
    v7_dir, v6_dir = tmp_path / "v7", tmp_path / "v6"
    days_flagged = days.copy()
    days_flagged["probe_flag"] = 0
    days_flagged.loc[days_flagged.index[100:120], "probe_flag"] = 1 << 2  # T3_DEV on 20 rows
    fake_logger.write_logger_files(days_flagged, v7_dir, version=7)
    fake_logger.write_logger_files(days, v6_dir, version=6)

    df_v7 = ingest.read_logger(v7_dir)
    assert LOGGER_CSV_VERSION == 7 and LOGGER_V7_COLUMNS == ["probe_flag"]
    assert (df_v7["csv_version"] == 7).all()
    assert (df_v7["probe_flag"].iloc[100:120] == 4).all()
    # Rule since 2026-12-21 (config.MIN_GOOD_PROBES): one flagged probe leaves 4 good, so the
    # rows stay usable, marked probe_degraded, with T3 emptied for the detectors. (Until then
    # flagged rows were dropped whole; drop_probe_flagged still does that for other users.)
    assert len(df_v7) == len(days)
    assert (df_v7["segment"].iloc[100:120] >= 0).all()
    assert (df_v7["probe_degraded"].iloc[100:120] == 1).all()
    assert (df_v7["n_good_probes"].iloc[100:120] == 4).all()
    assert int(df_v7["probe_degraded"].sum()) == 20 and df_v7["T3"].iloc[100:120].notna().all()
    det_df = ingest.detector_frame(df_v7)
    df_v6 = ingest.read_logger(v6_dir)
    assert (df_v6["csv_version"] == 6).all() and df_v6["probe_flag"].isna().all()
    assert int(df_v6["probe_degraded"].sum()) == 0
    det_v6 = ingest.detector_frame(df_v6)
    assert len(det_df) == len(det_v6) and int(det_df["T3"].isna().sum()) == 20
    assert len(ingest.drop_probe_flagged(df_v7)) == len(days) - 20


# ================================================================================================
# Part 6: Return-to-trend lockout (pv_washout_logic.c, ENABLE_WASHOUT = 0)
# ================================================================================================

def test_washout_early_recovery_max_guard_min_guard_and_missing_sensor_fallback():
    so = clib.lib()
    # Faiman steady state: T_exp = 30 + 773.6 / 38.68 = 50.0 C
    cfg = clib.WashoutCfg(min_lockout_s=5 * 60, max_lockout_s=30 * 60, fixed_lockout_s=15 * 60,
                          dt_c=1.0, u_eff=38.68)
    assert so.washout_expected_t(30.0, 773.6, 38.68) == pytest.approx(50.0, abs=0.01)

    t_end = 100_000
    # 1. Hard minimum guard: even if T_mod == 50.0 C, locked at 4 min 59 s
    assert so.washout_is_locked(ctypes.byref(cfg), t_end + 299, t_end, 50.0, 30.0, 773.6) == 1
    # 2. Recovered early at 6 min (before fixed 15 min): T_mod = 49.2 >= 50.0 - 1.0 -> UNLOCKED!
    assert so.washout_is_locked(ctypes.byref(cfg), t_end + 360, t_end, 49.2, 30.0, 773.6) == 0
    # Still cool at 6 min (T_mod = 48.5 < 49.0) -> LOCKED
    assert so.washout_is_locked(ctypes.byref(cfg), t_end + 360, t_end, 48.5, 30.0, 773.6) == 1
    # 3. Never recovered (still 42 C at 29 min -> locked; at 30 min max guard -> UNLOCKED)
    assert so.washout_is_locked(ctypes.byref(cfg), t_end + 29 * 60, t_end, 42.0, 30.0, 773.6) == 1
    assert so.washout_is_locked(ctypes.byref(cfg), t_end + 30 * 60, t_end, 42.0, 30.0, 773.6) == 0
    # 4. Missing sensor (t_mod, ta, or g NaN) -> falls back to fixed 15 min lockout
    for args in ((float("nan"), 30.0, 773.6), (49.5, float("nan"), 773.6), (49.5, 30.0, float("nan"))):
        assert so.washout_is_locked(ctypes.byref(cfg), t_end + 14 * 60, t_end, *args) == 1
        assert so.washout_is_locked(ctypes.byref(cfg), t_end + 15 * 60, t_end, *args) == 0


def test_washout_integrated_into_controller():
    c = clib.Controller([50, 100], seed=1, lockout_min=15.0, enable_washout=1,
                        washout_min_min=5.0, washout_max_min=30.0, washout_dt_c=1.0,
                        washout_u_eff=38.68)
    r, _ = c.alarm(0, g=773.6, t_mod=52.0, ta=30.0)
    assert r == clib.STARTED
    c.service(60_000, True)  # spray ended at t0 + 60 s
    # At 7 min after spray end, panel still cool (45 C vs 50 C) -> lockout
    r_cool, ev_cool = c.alarm(60_000 + 7 * 60_000, g=773.6, t_mod=45.0, ta=30.0)
    assert r_cool == clib.SKIPPED and clib.SKIP[ev_cool.skip] == "lockout"
    # At 8 min after spray end, panel recovered (49.5 C >= 49.0 C) -> starts early!
    r_ok, _ = c.alarm(60_000 + 8 * 60_000, g=773.6, t_mod=49.5, ta=30.0)
    assert r_ok == clib.STARTED


# ================================================================================================
# Part 7: Spray-block scheduler (pv_sched_logic.c + control/schedule.py, ENABLE_BLOCKS = 0)
# ================================================================================================

def test_schedule_generator_uses_seeded_design_and_c_parser_reads_it(tmp_path):
    csv_text = schedule.format_csv(
        seed=42, start_date="2026-12-15", n_days=2,
        times_utc=["07:00", "08:30", "10:00", "11:30", "13:00"],
        minutes=2, arms=(0, 30, 50, 70, 100),
    )
    out_file = tmp_path / "schedule.csv"
    schedule.main(["--seed", "42", "--start", "2026-12-15", "--days", "2",
                   "--times", "07:00,08:30,10:00,11:30,13:00", "--minutes", "2",
                   "--arms", "0", "30", "50", "70", "100", "-o", str(out_file)])
    assert out_file.read_text(encoding="utf-8") == csv_text

    # Duties match control.design.sequence bit for bit
    want_duties = [d for _, _, d in design.sequence(42, [0, 30, 50, 70, 100], 10)]
    so = clib.lib()
    tbl = clib.SchedTable()
    n = so.sched_parse_text(ctypes.byref(tbl), csv_text.encode(), 15)
    assert n == 10 and tbl.bad_lines == 0 and tbl.overflow_lines == 0
    assert [tbl.entries[k].duty_pct for k in range(n)] == want_duties
    assert all(tbl.entries[k].duration_s == 120 for k in range(n))


def test_schedule_parser_rejects_bad_lines_and_due_fires_once():
    so = clib.lib()
    tbl = clib.SchedTable()
    text = "\n".join([
        "# comment line",
        "date,start_utc,minutes,duty",
        "2026-12-15,07:00,2,50",          # valid #0
        "2026-12-15,08:00:30,3,100",      # valid #1 (with seconds)
        "2026-13-01,07:00,2,50",          # bad month
        "2026-12-15,25:00,2,50",          # bad hour
        "2026-12-15,09:00,0,50",          # 0 minutes
        "2026-12-15,09:00,16,50",         # > max_minutes (15)
        "2026-12-15,09:00,2,101",         # duty > 100
        "garbage line",
        "2026-12-15,09:00,2,50,extra",    # trailing garbage
    ]) + "\n"
    n = so.sched_parse_text(ctypes.byref(tbl), text.encode(), 15)
    assert n == 2 and tbl.bad_lines == 7

    se = clib.SchedEntry()
    t0 = tbl.entries[0].start_unix_s
    assert so.sched_due(ctypes.byref(tbl), t0 - 1, 60, ctypes.byref(se)) == 0
    assert so.sched_due(ctypes.byref(tbl), t0 + 10, 60, ctypes.byref(se)) == 1
    assert se.duty_pct == 50 and se.duration_s == 120
    # Same entry never fires twice
    assert so.sched_due(ctypes.byref(tbl), t0 + 20, 60, ctypes.byref(se)) == 0
    # Stale past entry (past grace window) is retired and never fires late
    t1 = tbl.entries[1].start_unix_s
    assert so.sched_due(ctypes.byref(tbl), t1 + 120, 60, ctypes.byref(se)) == 0


def test_scheduled_block_passes_gates_logs_scheduled_origin_and_keeps_natural_balance():
    c = clib.Controller([0, 50, 100], seed=7, lockout_min=0, max_spray_s_day=300)
    pos_before = (c.C.s.block, c.C.s.pos)

    # Gate refusal: low irradiance -> skipped with origin = "scheduled"
    r_low, ev_low = c.scheduled(0, duty_pct=50, duration_s=120, g=200.0)
    assert r_low == clib.SKIPPED and clib.SKIP[ev_low.skip] == "g_low"
    f_low = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(ev_low).split(",")))
    assert f_low["origin"] == "scheduled" and f_low["skip"] == "g_low"

    # Gate refusal: tank low
    r_tl, ev_tl = c.scheduled(1000, duty_pct=50, duration_s=120, tank_low=True)
    assert r_tl == clib.SKIPPED and clib.SKIP[ev_tl.skip] == "tank_low"

    # Gate refusal: duty below d_min -> ignored
    r_dmin, _ = c.scheduled(2000, duty_pct=10, duration_s=120)
    assert r_dmin == clib.IGNORED

    # All gates OK -> runs for 120 s (not default 60 s), logs origin="scheduled", block/pos untouched
    r_ok, ev_ok = c.scheduled(3000, duty_pct=50, duration_s=120, flow_pulses=100)
    assert r_ok == clib.STARTED and ev_ok.pct == 50
    assert (c.C.s.block, c.C.s.pos) == pos_before
    assert c.service(3000 + 60_000, True, flow_pulses=500) is None   # still running at 60 s!
    done = c.service(3000 + 120_000, True, flow_pulses=900, pump_v=12.0, pump_i=0.5)
    assert done is not None and clib.END[done.end] == "done"
    f_done = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(done, pulses_per_l=1000.0).split(",")))
    assert f_done["origin"] == "scheduled" and f_done["sprayed_s"] == "120.0"


# ================================================================================================
# Config flags and [ASSUMPTION] checks for Batch B
# ================================================================================================

def test_batch_b_config_flags_and_assumptions():
    assert "#define ENABLE_MARKER_CODES 1" in CONFIG
    assert "#define ENABLE_PROBE_CHECK 1" in CONFIG
    assert "#define ENABLE_WASHOUT 0" in CONFIG
    assert "#define ENABLE_BLOCKS 0" in CONFIG
    for name in ("MARKER_DEBOUNCE_MS", "MARKER_MIN_PRESS_MS", "MARKER_WINDOW_MS", "MARKER_LONG_MS",
                 "PROBE_CHECK_S", "PROBE_FAULT_MIN", "PROBE_DEV_MAX_C", "PROBE_MEDIAN_MOVE_C",
                 "WASHOUT_U_EFF", "WASHOUT_DT_C", "WASHOUT_MIN_LOCKOUT_MIN",
                 "WASHOUT_MAX_LOCKOUT_MIN", "SCHED_GRACE_S", "SCHED_MAX_BLOCK_MIN"):
        line = next(l for l in CONFIG.splitlines() if f"{name} =" in l)
        assert "[ASSUMPTION]" in line, line
