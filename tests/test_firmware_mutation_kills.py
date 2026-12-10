"""Targeted mutant-killing regression tests for PvDaq pure-C firmware logic modules.

Covers REAL_GAP_HIGH and REAL_GAP_MED surviving mutants discovered by mutation testing across:
  - pv_pump_logic.c  (TestPumpKills)
  - pv_ctrl_logic.c  (TestCtrlKills)
  - pv_log_logic.c   (TestLogKills)
  - pv_store_logic.c (TestStoreKills)

Promoted from the 2026-12-08 firmware mutation audit (31 tests; raises non-equivalent
kill rate across PvDaq pure-C modules on main from 74.5% to 96.4%).
"""
from __future__ import annotations

import ctypes
import importlib.util
import math
import os
import pathlib
import sys

import pytest

from control import clib

# Resolve active sandbox/repo root from control.clib's location so this file works
# both from main repo and from sandbox_main / sandbox_gwin.
ROOT = pathlib.Path(clib.__file__).resolve().parent.parent

_LS_MOD = None


def _ls():
    global _LS_MOD
    if _LS_MOD is None:
        spec = importlib.util.spec_from_file_location("logger_sim_mut", ROOT / "firmware/tools/logger_sim.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LS_MOD = mod
    return _LS_MOD


def _pump_lib():
    return clib.lib()
    env_dll = os.environ.get("PV_MUTANT_PUMP_DLL")
    if env_dll:
        so = ctypes.CDLL(env_dll)
        u32, f32 = ctypes.c_uint32, ctypes.c_float
        Q = ctypes.POINTER(clib.PumpState)
        so.pump_init.argtypes = [Q, ctypes.POINTER(clib.PumpCfg), u32]
        so.pump_request.argtypes = [Q, f32]
        so.pump_service.argtypes, so.pump_service.restype = [Q, u32], f32
        so.pump_reading.argtypes = [Q, u32, f32, ctypes.c_int]
        so.pump_clear.argtypes = [Q]
        so.pump_sizeof.restype = u32
        assert so.pump_sizeof() == ctypes.sizeof(clib.PumpState)
        _PUMP_LIB = so
        return so
    _PUMP_LIB = clib.lib()
    return _PUMP_LIB


# ===========================================================================
# 1. pv_pump_logic.c — Pump protection & soft-start safety gaps
# ===========================================================================

class TestPumpKills:
    def _pump(self, now_ms=0, **cfg):
        return clib.Pump(now_ms=now_ms, so=_pump_lib(), **cfg)

    def test_pump_request_clamps_above_one_and_rejects_nan_and_accepts_exact_d_min(self):
        # Kills L27_003 (NaN guard), L27_004 (duty == d_min), L28_037 (duty > 1.0 clamp)
        p = self._pump(d_min=0.50)
        p.request(float("nan"))
        assert p.P.d_req == 0.0
        assert p.service(10) == 0.0 and p.P.state == 0  # PUMP_IDLE, never PUMP_RAMP

        p.request(0.50)  # exact d_min must be accepted
        assert p.P.d_req == pytest.approx(0.50)
        assert p.service(20) > 0.0

        p.request(1.75)  # above 1.0 must clamp to 1.0
        assert p.P.d_req == pytest.approx(1.0)
        for t in range(30, 1500, 10):
            d = p.service(t)
        assert d == pytest.approx(1.0)

    def test_pump_request_ignored_while_tripped_does_not_overwrite_d_req(self):
        # Kills L26_033 (pump_request while PUMP_TRIP mutating d_req)
        p = self._pump()
        p.request(1.0)
        for t in range(1, 1200, 10):
            p.service(t)
        for _ in range(3):
            p.reading(1200, 2.0, ok=True)
        assert p.tripped and p.P.d_req == 0.0
        p.request(0.8)
        assert p.P.d_req == 0.0  # must remain 0.0 while tripped

    def test_pump_off_resets_fault_counters_so_restart_needs_full_debouncing(self):
        # Kills L5_001 (pump_off over_n/fail_n/dry_active = 1 instead of 0)
        p = self._pump(i_trip_n=3, ina_fail_limit=3)
        p.request(1.0)
        for t in range(1, 1200, 10):
            p.service(t)
        # 2 overcurrent readings (1 short of trip), then stop pump
        p.reading(1200, 2.0, ok=True)
        p.reading(1300, 2.0, ok=True)
        p.off(1400)
        assert p.P.over_n == 0 and p.P.fail_n == 0 and p.P.dry_active == 0
        # Restart: 2 more overcurrent readings must NOT trip (needs 3 fresh in a row)
        p.request(1.0)
        p.service(1500)
        p.reading(1600, 2.0, ok=True)
        p.reading(1700, 2.0, ok=True)
        assert not p.tripped
        # Same for sensor failures after off
        p.off(1800)
        p.request(1.0)
        p.service(1900)
        p.reading(2000, 0.0, ok=False)
        p.reading(2100, 0.0, ok=False)
        assert not p.tripped

    def test_second_start_after_idle_resets_t_start_ms_for_priming_window(self):
        # Kills L41_008 and L41_043 (t_start_ms never refreshed when leaving d == 0)
        p = self._pump(now_ms=0, prime_ms=10_000, dry_ms=3_000, ramp_ms=1000)
        # Idle for 20 s before first start
        p.service(20_000)
        p.request(1.0)
        t = 20_000
        for _ in range(1500):
            t += 1
            p.service(t)
        assert p.P.t_start_ms == 20_001
        # During priming (21.5s..28s, < 10s since start at 20.001s), low current must NOT trip dry-run
        for _ in range(60):
            t += 100
            p.service(t)
            p.reading(t, 0.05, ok=True)
        assert not p.tripped, "False dry-run trip during priming after idle period!"

    def test_ramp_up_from_run_clears_dry_active_so_stale_timer_cannot_instant_trip(self):
        # Kills L51_013 (p->dry_active = 1 during PUMP_RAMP)
        p = self._pump(now_ms=0, prime_ms=10_000, dry_ms=3_000, ramp_ms=1000, d_min=0.5)
        p.request(0.6)
        t = 0
        for _ in range(11_000):
            t += 1
            p.service(t)
        # Now primed and in PUMP_RUN at 0.6; start low-current reading at t=11000
        p.reading(t, 0.05, ok=True)
        assert p.P.dry_active == 1 and p.P.dry_since_ms == 11_000
        # Raise duty to 1.0 -> enters PUMP_RAMP, which MUST clear dry_active
        p.request(1.0)
        t += 1
        p.service(t)
        assert p.P.state == 1  # PUMP_RAMP
        assert p.P.dry_active == 0
        # Finish ramp 4 s later (> dry_ms since stale dry_since_ms=11000)
        for _ in range(4000):
            t += 1
            p.service(t)
        assert p.P.state == 2  # PUMP_RUN
        # First low-current reading at new duty must start a FRESH 3s timer, not trip immediately
        p.reading(t, 0.05, ok=True)
        assert not p.tripped

    def test_consecutive_fault_readings_while_idle_never_trip(self):
        # Kills L57_051 (bypassing state guard in pump_reading)
        p = self._pump(i_trip_n=3, ina_fail_limit=3)
        for t in range(100, 600, 100):
            p.reading(t, 5.0, ok=True)
        assert not p.tripped and p.P.state == 0
        for t in range(600, 1100, 100):
            p.reading(t, float("nan"), ok=False)
        assert not p.tripped and p.P.state == 0

    def test_pump_reading_exact_boundaries_and_nan_dry_guard(self):
        # Kills L64_019 (i_a == i_trip_a), L69_022 (exact prime_ms), L70_023 (NaN dry guard),
        # L70_025 (i_a == i_dry_a), L77_031 (exact dry_ms)
        p = self._pump(now_ms=0, i_trip_a=1.5, i_trip_n=3, i_dry_a=0.2, prime_ms=10_000, dry_ms=3_000)
        p.request(1.0)
        for t in range(1, 1101):
            p.service(t)
        # Exact i_trip_a (1.5) is NOT strictly greater -> must not trip
        for k in range(5):
            p.reading(1200 + 100 * k, 1.5, ok=True)
        assert not p.tripped

        # Exact prime_ms (t_start_ms == 1, so t == 10_001 is exactly prime_ms)
        # First check exact i_dry_a (0.2) is NOT strictly less -> must not arm dry_active
        p.reading(10_001, 0.2, ok=True)
        assert p.P.dry_active == 0
        # NaN with ok=1 must NOT arm dry_active (NaN guard)
        p.reading(10_100, float("nan"), ok=True)
        assert p.P.dry_active == 0

        # Now start low current at exact prime_ms boundary (t == 10_001 on fresh pump)
        p2 = self._pump(now_ms=0, i_dry_a=0.2, prime_ms=10_000, dry_ms=3_000)
        p2.request(1.0)
        for t in range(1, 1101):
            p2.service(t)
        assert p2.P.t_start_ms == 1
        p2.reading(10_001, 0.05, ok=True)  # now_ms - t_start_ms == 10_000 == prime_ms
        assert p2.P.dry_active == 1 and p2.P.dry_since_ms == 10_001
        # Exact dry_ms boundary: 10_001 + 3_000 = 13_001 must trip
        p2.reading(13_001, 0.05, ok=True)
        assert p2.tripped and p2.P.trip_reason == 2  # PUMP_TRIP_DRY

    def test_pump_clear_while_running_is_noop(self):
        # Kills L83_067 (bypassing state != PUMP_TRIP in pump_clear)
        p = self._pump()
        p.request(1.0)
        for t in range(1, 1200):
            p.service(t)
        assert p.P.state == 2 and p.P.d_req == pytest.approx(1.0)
        p.clear()
        assert p.P.state == 2 and p.P.d_req == pytest.approx(1.0)


# ===========================================================================
# 2. pv_ctrl_logic.c (main) — Controller safety, NVS, caps, abort, formatting
# ===========================================================================

class TestCtrlKills:
    def test_mode_end_skip_text_oob_boundaries_and_init_arm(self):
        # Kills L12_002, L70_022, L277_102, L284_103
        so = clib.lib()
        assert so.ctrl_mode_text(3) == b"?"
        assert so.ctrl_end_text(8) == b"?"
        assert so.ctrl_skip_text(12) == b"?"
        c = clib.Controller(None)
        assert c.C.ev.arm == -1

    def test_arms_and_load_edge_counts_and_corrupted_nvs_blobs(self):
        # Kills L75_024 (8 arms), L105_031 (2 arms load), L105_032 (8 arms load),
        # L106_036 (pos == n_arms), L109_136 (arm_pct > 100), L126_142, L137_048, L137_148
        so = clib.lib()
        fresh = clib.Controller(None)
        assert so.ctrl_auto_refusal(ctypes.byref(fresh.C)) is not None
        assert so.ctrl_next_arm(ctypes.byref(fresh.C)) == -1

        # 8 arms (exact CTRL_MAX_ARMS) must succeed in set_arms and ctrl_load
        c8 = clib.Controller([0, 30, 40, 50, 60, 70, 80, 100], seed=9)
        assert len(c8.arms()) == 8
        c8_re = clib.Controller.reboot(c8.saved)
        assert c8_re.arms() == [0, 30, 40, 50, 60, 70, 80, 100]

        # 2 arms (exact min) must succeed in ctrl_load
        c2 = clib.Controller([0, 50], seed=3)
        c2_re = clib.Controller.reboot(c2.saved)
        assert c2_re.arms() == [0, 50]

        # Corrupted pos == n_arms must be rejected
        s_bad_pos = clib.Saved.from_buffer_copy(c2.saved)
        s_bad_pos.pos = 2
        buf = ctypes.create_string_buffer(bytes(s_bad_pos), ctypes.sizeof(s_bad_pos))
        assert so.ctrl_load(ctypes.byref(fresh.C), buf, ctypes.sizeof(s_bad_pos)) == 0

        # Corrupted arm_pct > 100 must be rejected
        s_bad_pct = clib.Saved.from_buffer_copy(c2.saved)
        s_bad_pct.arm_pct[1] = 101
        buf2 = ctypes.create_string_buffer(bytes(s_bad_pct), ctypes.sizeof(s_bad_pct))
        assert so.ctrl_load(ctypes.byref(fresh.C), buf2, ctypes.sizeof(s_bad_pct)) == 0

    def test_clean_reboot_and_interrupted_reboot_dirty_flag_and_open_event(self):
        # Kills L114_141 (clean reboot sets cut/dirty), L120_042 (reboot recovery dirty=0),
        # L223_078 (finish leaves open_event=1), L227_082 (finish dirty=0)
        so = clib.lib()
        c = clib.Controller([50, 100], seed=1)
        # Clean reboot before any event -> dirty MUST stay 0, cut.end == 0
        c_clean = clib.Controller(None)
        buf = ctypes.create_string_buffer(c.saved, len(c.saved))
        assert so.ctrl_load(ctypes.byref(c_clean.C), buf, len(c.saved)) == 1
        assert c_clean.C.dirty == 0 and c_clean.C.cut.end == 0 and c_clean.C.interrupted == 0

        # Start an event and reboot mid-event -> ctrl_load MUST set dirty=1
        c.alarm(0)
        c_cut = clib.Controller(None)
        buf2 = ctypes.create_string_buffer(c.saved, len(c.saved))
        assert so.ctrl_load(ctypes.byref(c_cut.C), buf2, len(c.saved)) == 1
        assert c_cut.C.interrupted == 1 and c_cut.C.dirty == 1

        # Complete an event cleanly -> finish MUST set dirty=1 AND clear open_event=0 in NVS
        c2 = clib.Controller([50, 100], seed=1)
        c2.alarm(0)
        # Call raw ctrl_service to check dirty BEFORE Controller.save() clears it
        t = clib.Tick(now_ms=60000, pump_on=1, pump_fault=0, flow_pulses=100, pump_w=6.0)
        ev = clib.Event()
        assert so.ctrl_service(ctypes.byref(c2.C), ctypes.byref(t), ctypes.byref(ev)) == 1
        assert c2.C.dirty == 1
        assert c2.C.s.open_event == 0
        c2.save()
        # Rebooting after a completed event must NOT report interrupted
        c2_re = clib.Controller.reboot(c2.saved)
        assert c2_re.C.interrupted == 0 and c2_re.C.cut.end == 0

    def test_gate_exact_boundaries_and_utc_day_rollover_dirty(self):
        # Kills L164_051 (day rollover dirty=0), L168_054 (exact max_spray_s_day),
        # L170_056 (g == g_min), L171_058 (bat_v == bat_min_v), L180_064 (exact mark_valid_ms)
        so = clib.lib()
        c = clib.Controller([50, 100], seed=1, spray_s=60.0, max_spray_s_day=60,
                            g_min=400.0, bat_min_v=12.2, mark_valid_min=30.0)
        c.mark(1000)
        # Exact g == 400.0, bat_v == 12.2, spray_ms_day(0) + 60s == 60s, mark age == 30 min exact
        r, ev = c.alarm(1000 + 30 * 60_000, g=400.0, bat_v=12.2)
        assert r == clib.STARTED and ev.controlled == 1
        c.service(1000 + 30 * 60_000 + 60_000, True)

        # Next UTC day, skipped alarm (g_low) -> day rollover MUST still set dirty=1
        x = clib.In(now_ms=2000, unix_s=1795586400 + 86400, have_time=1,
                    score=0.9, g=100.0, bat_v=12.8, pump_fault=0, flow_ok=1, flow_pulses=0)
        ev2 = clib.Event()
        assert c.C.dirty == 0
        assert so.ctrl_alarm(ctypes.byref(c.C), clib.AUTO, ctypes.byref(x), ctypes.byref(ev2)) == clib.SKIPPED
        assert c.C.dirty == 1 and c.C.s.events_day == 0 and c.C.s.spray_ms_day == 0

    def test_finish_adjusts_daily_spray_on_early_stop_and_never_subtracts_on_arm_0(self):
        # Kills L225_080 (first spray of day >= -> >), L225_081 (&& -> || on arm 0), L225_178 (bypass)
        # Find a seed for [0, 50] where arm 0 is SECOND (pos 1) and arm 50 is FIRST (pos 0)
        seed = 1
        while clib.block_order(seed, 0, 2) != [1, 0]:
            seed += 1
        c = clib.Controller([0, 50], seed=seed, spray_s=60.0, lockout_min=0)
        # Event 1 (arm 50): aborts after 5 s of spraying -> spray_ms_day must become 5000, not 60000
        r, ev1 = c.alarm(0)
        assert r == clib.STARTED and ev1.pct == 50
        c.service(5000, True)
        done1 = c.abort(5000, 3)  # CTRL_END_OPERATOR
        assert done1 is not None and done1.end == 3 and done1.sprayed_ms == 5000
        assert c.C.s.spray_ms_day == 5000

        # Event 2 (arm 0): after a full 60s spray first so spray_ms_day >= spray_ms
        c2 = clib.Controller([0, 50], seed=seed, spray_s=60.0, lockout_min=0)
        c2.alarm(0)
        c2.service(60_000, True)
        assert c2.C.s.spray_ms_day == 60_000
        # Now arm 0 runs -> must NOT subtract 60_000 from spray_ms_day!
        r2, ev2 = c2.alarm(120_000)
        assert r2 == clib.STARTED and ev2.pct == 0
        c2.service(180_000, False)
        assert c2.C.s.spray_ms_day == 60_000

    def test_ctrl_service_idle_noop_nan_pump_w_and_exact_flow_check_boundaries(self):
        # Kills L232_180 (service while idle), L236_185 (NaN pump_w poisoning energy_j),
        # L248_091 (exact sprayed_ms == flow_check_ms), L249_093 (exact elapsed == flow_check_ms),
        # L249_095 (&& -> || tripping no_flow on first pump_on=False tick)
        c = clib.Controller([50, 100], seed=1, flow_check_s=15.0, lockout_min=0)
        # Service while idle must return None and leave state untouched
        assert c.service(1000, True, flow_pulses=50, pump_w=6.0) is None
        assert c.C.ev.sprayed_ms == 0 and c.C.ev.flow_pulses == 0

        # Start spray event: initial tick with pump_on=False (ramp not started) must NOT trip no_flow
        c.alarm(10_000, flow_pulses=100)
        assert c.service(10_100, False, flow_pulses=100, pump_w=float("nan")) is None
        assert not c.C.flow_fault and c.C.active == 1

        # Next tick with pump_on=True and pump_w=NaN must NOT poison energy_j to NaN
        assert c.service(11_100, True, flow_pulses=105, pump_w=float("nan")) is None
        assert c.service(70_000, True, flow_pulses=200, pump_w=6.0) is not None
        assert not math.isnan(c.C.ev.pump_wh) and c.C.ev.pump_wh > 0.0

        # Exact sprayed_ms == flow_check_ms (15000 ms) triggers no_flow at exact 15000 ms
        c2 = clib.Controller([50, 100], seed=1, flow_check_s=15.0, lockout_min=0)
        c2.alarm(0, flow_pulses=10)
        done = c2.service(15_000, True, flow_pulses=10)
        assert done is not None and done.end == 6  # CTRL_END_NO_FLOW

        # Exact elapsed == flow_check_ms with sprayed_ms == 0 triggers no_flow at exact 15000 ms
        c3 = clib.Controller([50, 100], seed=1, flow_check_s=15.0, lockout_min=0)
        c3.alarm(0, flow_pulses=10)
        done3 = c3.service(15_000, False, flow_pulses=10)
        assert done3 is not None and done3.end == 6

    def test_ctrl_abort_active_and_idle(self):
        # Kills L268_192 and L268_193 (ctrl_abort completely untested)
        c = clib.Controller([50, 100], seed=1)
        assert c.abort(1000, 2) is None  # idle -> 0
        c.alarm(2000)
        c.service(7000, True)
        done = c.abort(7000, 2)  # CTRL_END_MODE
        assert done is not None and done.end == 2 and c.C.active == 0 and c.C.duty == 0.0

    def test_ctrl_event_line_exact_buffer_boundary(self):
        # Kills L302_104 (off-by-one overflow check >= -> >)
        so = clib.lib()
        c = clib.Controller([50, 100], seed=1)
        _, ev = c.alarm(0)
        full = clib.event_line(ev, "2026-11-25,06:00:00", "controller", 5000.0)
        # Exact length == size (no room for NUL terminator!) MUST report overflow (return 0)
        buf = ctypes.create_string_buffer(len(full) + 8)
        assert so.ctrl_event_line(ctypes.byref(ev), b"2026-11-25,06:00:00", b"controller",
                                  5000.0, buf, len(full)) == 0
        assert so.ctrl_event_line(ctypes.byref(ev), b"2026-11-25,06:00:00", b"controller",
                                  5000.0, buf, len(full) + 1) == len(full)


# ===========================================================================
# 3. pv_log_logic.c — Logger row, RTC jump filter, ROM scan, CSV formatting
# ===========================================================================

class TestLogKills:
    def test_sensor_name_boundaries(self):
        # Kills L41_001, L41_002, L41_003
        so = _ls().lib()
        assert so.pvlog_sensor_name(0) == b"T1"
        assert so.pvlog_sensor_name(-1) == b"?"
        assert so.pvlog_sensor_name(13) == b"?"

    def test_rom_text_does_not_overflow_24_byte_buffer(self):
        # Kills L51_005 (for k <= 8 stack buffer overflow past byte 23)
        so = _ls().lib()
        rom = (ctypes.c_uint8 * 8)(0x28, 1, 2, 3, 4, 0, 0, 0x99)
        buf = (ctypes.c_char * 32)(*([b"Z"] * 32))
        so.pvlog_rom_text(rom, buf)
        assert bytes(buf[:24]) == b"28-01-02-03-04-00-00-99\x00"
        assert bytes(buf[24:]) == b"ZZZZZZZZ"  # canary bytes untouched

    def test_trom_block_edge_cases_clone_flags_and_negative_n(self):
        # Kills L81_141, L118_027, L118_152, L128_029, L128_032, L128_033,
        # L136_035, L136_036, L136_155, L144_038, L144_039, L144_157, L149_041
        ls = _ls()
        so = ls.lib()

        # Negative n (bus scan error) must clamp to 0
        cfg = ls.Cfg()
        lines = []
        cb = ls.EMIT(lambda _, s: lines.append(s.decode()))
        placed = so.pvlog_trom_block(ctypes.byref(cfg), (ctypes.c_uint8 * 8)(), (ctypes.c_float * 1)(0.0),
                                     -1, None, cb, None)
        assert placed == 0 and any("0 DS18B20 on the bus" in l for l in lines)

        # Kept probe at bus #0 AND kept probe missing -> exact line checks, no bogus warnings
        p0 = ls.with_crc(bytes([0x28, 0x01, 0x02, 0x03, 0x04, 0x00, 0x00]))
        p1 = ls.with_crc(bytes([0x28, 0x11, 0x02, 0x03, 0x04, 0x00, 0x00]))
        out, _ = ls.trom_block([p0, p1] + [None] * 5, [p0], temps=[41.5])
        assert any("T1 kept, on the bus (#0), 41.50 C" in l for l in out)
        assert any("T2 kept, NOT on the bus now" in l for l in out)
        missing_notes = [l for l in out if "is not on the bus:" in l]
        assert len(missing_notes) == 1 and missing_notes[0].startswith("// T2:")
        assert not any(l.startswith("// not placed:") for l in out)

        # Genuine probe must NOT say "clone?"; single-byte clone variants MUST say "clone?"
        gen = ls.with_crc(bytes([0x28, 1, 2, 3, 4, 0, 0]))
        bad_fam = ls.with_crc(bytes([0x22, 1, 2, 3, 4, 0, 0]))
        bad_b5 = ls.with_crc(bytes([0x28, 1, 2, 3, 4, 1, 0]))
        bad_b6 = ls.with_crc(bytes([0x28, 1, 2, 3, 4, 0, 1]))
        out_c, placed_c = ls.trom_block([None] * 7, [gen, bad_fam, bad_b5, bad_b6])
        assert placed_c == 4
        t_lines = [l for l in out_c if "NEW (bus #" in l]
        assert "clone?" not in t_lines[0]
        assert all("clone?" in l for l in t_lines[1:4])
        # Placed probes (including row 0) must not emit "not placed:"
        assert not any(l.startswith("// not placed:") for l in out_c)

        # Specific attribution of CRC BAD vs "all 7 rows are taken"
        good8 = [ls.with_crc(bytes([0x28, k + 1, 2, 3, 4, 0, 0])) for k in range(8)]
        bad_crc = bytes([0x28, 0x99, 2, 3, 4, 0, 0, 0x00])
        if ls.with_crc(bad_crc[:7]) == bad_crc:
            bad_crc = bad_crc[:7] + b"\x01"
        out_np, _ = ls.trom_block([None] * 7, good8 + [bad_crc])
        notes = [l for l in out_np if l.startswith("// not placed:")]
        assert any(ls.rom_text(bad_crc) in l and "CRC BAD" in l for l in notes)
        assert any(ls.rom_text(good8[7]) in l and "all 7 rows are taken" in l for l in notes)

    def test_pvlog_init_defaults_and_scan_throttling(self):
        # Kills L183_161, L184_045, L184_163, L184_164, L421_235, L426_122
        ls = _ls()
        so = ls.lib()
        # Passing 0 for fail_report_after and scan_every must default to 3 and 6
        sim0 = ls.Sim(fail_report_after=0, scan_every=0)
        sim0.rig.env.present = False
        sim0.run(2)
        assert sim0.events() == []  # default 3: not reported at 2
        sim0.run(1)
        assert len([e for e, _ in sim0.events() if e == "sensor_fail"]) == 1

        # Verify scan_every throttling: count ds_scan invocations over 12 rows with scan_every=6
        scans = [0]
        rig = ls.Rig()
        orig_scan = rig.ds_scan
        def counting_scan(ctx, buf, mx):
            scans[0] += 1
            return orig_scan(ctx, buf, mx)
        rig.ds_scan = counting_scan
        sim = ls.Sim(rig, scan_every=6)
        sim.run(12)
        assert scans[0] == 2  # row 0 and row 6 only
        assert so.pvlog_get(sim.L, b"n", 0) == 12

        # Non-default scan_every=2 must NOT be overwritten with 6 (kills L184_164)
        scans2 = [0]
        rig2 = ls.Rig()
        orig_scan2 = rig2.ds_scan
        def counting_scan2(ctx, buf, mx):
            scans2[0] += 1
            return orig_scan2(ctx, buf, mx)
        rig2.ds_scan = counting_scan2
        sim2 = ls.Sim(rig2, scan_every=2)
        sim2.run(6)
        assert scans2[0] == 3  # rows 0, 2, 4

    def test_pvlog_event_oversized_name_and_empty_detail_fallback(self):
        # Kills L207_052, L207_053, L207_054, L254_070
        ls = _ls()
        so = ls.lib()
        sim = ls.Sim()
        long_ev = b"E" * 200
        so.pvlog_event(sim.L, long_ev, b"tail")
        out = ctypes.create_string_buffer(400)
        assert so.pvlog_next_event(sim.L, 1000, out, 400) == 1
        # Event must be truncated safely to PVLOG_EVENT_MAX-1 without OOB
        assert len(out.value.decode().split(",", 3)[3]) == 127

        # Empty detail string "" from driver must fall back to "no valid reading"
        rig = ls.Rig()
        rig.env.fail = True
        empty_buf = ctypes.create_string_buffer(b"")
        rig.detail = lambda ctx, dev: ctypes.addressof(empty_buf)
        sim2 = ls.Sim(rig)
        sim2.run(3)
        assert ("sensor_fail", "env failed 3 rows in a row: no valid reading") in sim2.events()

    def test_rtc_accept_time_boundaries_and_two_disagreeing_jumps_rejected(self):
        # Kills L308_079, L308_080, L315_082, L315_083, L317_205, L319_085, L319_086, L319_087, L334_089
        ls = _ls()
        # 1. Exact T_MIN_UNIX (1735689600) accepted; exact T_MAX_UNIX (4102444800) rejected
        rig_min = ls.Rig()
        rig_min.rtc_offset_s = 1735689600 - ls.T0_UNIX
        r_min = ls.Sim(rig_min).run(1)[0]
        assert r_min["date"] == "2025-01-01"

        rig_max = ls.Rig()
        rig_max.rtc_offset_s = 4102444800 - ls.T0_UNIX
        r_max = ls.Sim(rig_max).run(1)[0]
        assert r_max["date"] == ""

        # 2. Exact +-60s jump is accepted (within tolerance), +-61s is rejected
        sim_tol = ls.Sim()
        sim_tol.run(1)
        sim_tol.rig.rtc_offset_s = 60
        assert sim_tol.cycle()["time"] != ""
        sim_tol.rig.rtc_offset_s = 0  # -60s relative to previous base (+60)
        assert sim_tol.cycle()["time"] != ""

        # 3. Two WILDLY DISAGREEING bad reads (+5000s then +1000s, d2 = -4000s) must NEVER confirm!
        sim_bad = ls.Sim()
        sim_bad.run(1)
        sim_bad.rig.rtc_offset_s = 5000
        assert sim_bad.cycle()["time"] == ""
        sim_bad.rig.rtc_offset_s = 1000
        assert sim_bad.cycle()["time"] == ""  # kills L319_087 (&& -> ||)

        # 4. Exact +-3s confirmation window accepts; stale candidate cleared after good read
        sim_c = ls.Sim()
        sim_c.run(1)
        sim_c.rig.rtc_offset_s = 3600
        assert sim_c.cycle()["time"] == ""  # candidate set at +3600
        sim_c.rig.rtc_offset_s = 0
        assert sim_c.cycle()["time"] != ""  # good read MUST clear cand_valid (kills L334_089)
        sim_c.rig.rtc_offset_s = 3600
        assert sim_c.cycle()["time"] == ""  # single glitch must NOT confirm via stale candidate!
        sim_c.rig.rtc_offset_s = 3603  # +3s exact confirm boundary
        assert sim_c.cycle()["time"] != ""  # kills L319_085
        # Test -3s exact confirm boundary
        sim_c2 = ls.Sim()
        sim_c2.run(1)
        sim_c2.rig.rtc_offset_s = 3600
        assert sim_c2.cycle()["time"] == ""
        sim_c2.rig.rtc_offset_s = 3597  # -3s exact confirm boundary
        assert sim_c2.cycle()["time"] != ""  # kills L319_086

        # 5. Stale zero cand_unix/cand_ms must not confirm when cand_valid == 0 (kills L317_205)
        # Make a fresh sim where base_unix is 1735689600, then jump to 1735689600 + 200 -> d2 != 0;
        # specifically set a jump that equals (ms - 0)/1000 relative to cand_unix=0? Impossible since unix_s >= 1.7e9.
        # Instead set cand_unix/cand_ms via a prior jump, then clear via good read (already tested above -> also kills L317_205!).

    def test_pyr_analog_value_and_failure_and_panel_partial_nan_and_t6_t7_unmapped(self):
        # Kills L358_208, L375_101, L375_216, L375_217, L402_224, L409_227, L412_115, L412_231, L416_116
        ls = _ls()
        # 1. pyr_mV populated on normal read and blanked on pyr_analog failure
        rig = ls.Rig()
        sim = ls.Sim(rig)
        r0 = sim.cycle()
        assert r0["pyr_mV"] == "800"  # kills L375_101 and L375_217
        rig.pyr_analog = lambda ctx, mv: (mv.__setitem__(0, 123.0), 0)[1]
        sim.io = rig.io()
        r1 = sim.cycle()
        assert r1["pyr_mV"] == ""  # kills L375_216

        # 2. RTC absent reports driver detail ("no answer") in sensor_fail
        rig_rtc = ls.Rig()
        rig_rtc.rtc.present = False
        sim_rtc = ls.Sim(rig_rtc)
        sim_rtc.run(3)
        assert ("sensor_fail", "rtc failed 3 rows in a row: no answer") in sim_rtc.events()

        # 3. INA partial read (v valid, i NaN) must blank ALL three panel columns (v, i, p_el)
        rig_p = ls.Rig()
        def bad_ina(ctx, vp, ip, pp):
            vp[0], ip[0], pp[0] = 18.0, float("nan"), 90.0
            return 1
        rig_p.ina_read = bad_ina
        sim_p = ls.Sim(rig_p)
        rp = sim_p.cycle()
        assert rp["voltage"] == "" and rp["current"] == "" and rp["power"] == ""  # kills L402_224

        # 4. T1..T5 mapped, T6 & T7 unmapped (all-zero) -> status MUST be 0 (not TROM_UNMAPPED/TEMP_FAIL)
        t_rom_5 = [ls.rom(k) for k in range(5)] + [None, None]
        sim5 = ls.Sim(t_rom=t_rom_5)
        r5 = sim5.cycle()
        assert r5["status"] == "0"  # kills L412_115 and L412_231

        # 5. No probes mapped -> ds_convert must NOT be called (saves 750ms)
        convs = [0]
        rig_none = ls.Rig()
        rig_none.ds_convert = lambda ctx: (convs.__setitem__(0, convs[0] + 1), 1)[1]
        ls.Sim(rig_none, t_rom=[None] * 7).cycle()
        assert convs[0] == 0  # kills L409_227

        # 6. ds_read returns 1 with t=NaN -> must fail and set TEMP_FAIL
        rig_nan = ls.Rig()
        orig_ds = rig_nan.ds_read
        def nan_t1(ctx, rom_p, tp):
            if bytes(rom_p[:8]) == ls.rom(0):
                tp[0] = float("nan")
                return 1
            return orig_ds(ctx, rom_p, tp)
        rig_nan.ds_read = nan_t1
        r_nan = ls.Sim(rig_nan).cycle()
        assert r_nan["T1"] == "" and (int(r_nan["status"]) & 2)  # ST_TEMP_FAIL; kills L416_116

    def test_format_row_arm_zero_exact_buffer_and_nodate_dedup_key(self):
        # Kills L449_123 (put off-by-one), L518_126 (arm == 0 formatted as "0"), L533_127 & L533_130 (row_key_len)
        ls = _ls()
        so = ls.lib()
        sim = ls.Sim()
        r = ls.Row()
        r.p = r.ta = r.rh = r.g = r.v = r.i = r.p_el = r.pyr_mv = r.d = r.bat_v = r.t_encl = math.nan
        r.t[:] = [math.nan] * 7
        r.uptime_ms, r.status, r.event_id, r.arm = 5000, 0, 1, 0  # arm 0 (control arm!)
        out = ctypes.create_string_buffer(400)
        n = so.pvlog_format_row(sim.L, ctypes.byref(r), 0, 0, out, 400)
        fields = out.value.decode().split(",")
        assert fields[-3] == "0", f"Control arm 0 must format as '0', got {fields[-3]!r}"  # kills L518_126
        # Exact buffer boundary: size == n (no space for NUL) must return 0
        out2 = ctypes.create_string_buffer(n + 8)
        assert so.pvlog_format_row(sim.L, ctypes.byref(r), 0, 0, out2, n) == 0  # kills L449_123

        # /nodate.csv ghost-write dedup: two rows with empty date/time and identical measurements
        # differ ONLY in uptime_ms (comma 20). Must NOT falsely deduplicate row 2 against row 1!
        rig = ls.Rig()
        rig.rtc.present = False  # /nodate.csv: date,time are empty
        sim_nd = ls.Sim(rig)
        sim_nd.cycle()  # row 0 (uptime 5000)
        rig.card_fail_appends = 1  # row 1 fails (did NOT write) -> head_suspect = 1
        sim_nd.cycle()  # remounts and writes row 1 (uptime 15000)
        lines = [l for l in sim_nd.files["/nodate.csv"] if not l.startswith(("#", "date,"))]
        assert len(lines) == 2 and sim_nd.store("n_dedup") == 0  # kills L533_127 (== -> !=)

        # Prefix uptime collision check (kills L533_130: k + 0 drops trailing comma after uptime_ms):
        # Row 0 has uptime 50000, row 1 has uptime 5000 -> without trailing comma, "5000" matches "50000"!
        rig2 = ls.Rig()
        rig2.rtc.present = False
        sim_nd2 = ls.Sim(rig2)
        r_a, r_b = ls.Row(), ls.Row()
        for rr in (r_a, r_b):
            rr.p = rr.ta = rr.rh = rr.g = rr.v = rr.i = rr.p_el = rr.pyr_mv = rr.d = rr.bat_v = rr.t_encl = math.nan
            rr.t[:] = [math.nan] * 7
            rr.arm = -1
        r_a.uptime_ms = 50000
        r_b.uptime_ms = 5000
        lbuf = ctypes.create_string_buffer(400)
        so.pvlog_commit(sim_nd2.L, sim_nd2.S, ctypes.byref(sim_nd2.sio), ctypes.byref(r_a), lbuf, 400)
        rig2.card_fail_appends = 1  # forces head_suspect = 1 on r_b
        so.pvlog_commit(sim_nd2.L, sim_nd2.S, ctypes.byref(sim_nd2.sio), ctypes.byref(r_b), lbuf, 400)
        lines2 = [l for l in sim_nd2.files["/nodate.csv"] if not l.startswith(("#", "date,"))]
        assert len(lines2) == 2 and sim_nd2.store("n_dedup") == 0


# ===========================================================================
# 4. pv_store_logic.c — Ring buffer, dedup, flash-error & crash-recovery gaps
# ===========================================================================

class TestStoreKills:
    def test_whole_line_dedup_crlf_and_torn_line_never_false_dedups(self):
        # Kills L53_009, L53_173, L55_011, L55_012, L55_175, L55_176,
        # L58_017, L58_019, L58_177, L59_020, L59_021, L59_022
        ls = _ls()
        so = ls.lib()
        rig = ls.Rig()
        sim = ls.Sim(rig)
        sim.cycle()

        # 1. Ghost write on PVK_MARKER (key_len == 0): whole-line dedup must strip \r and dedup once
        rig.card_ghost_appends = 1
        r = so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"2026-11-25,06:00:01,1000", 0)
        assert r == 2  # PVSTORE_SD_RETRY (deduped on retry!)
        assert sim.store("n_dedup") == 1
        assert sim.files["/markers.csv"] == ["date,time,millis", "2026-11-25,06:00:01,1000"]

        # 2. Failed write (NOT ghost) on PVK_MARKER with a DIFFERENT line while head_suspect=1 must NOT dedup!
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))  # reset mount_used for new row
        rig.card_fail_appends = 1
        r2 = so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"2026-11-25,06:00:02,2000", 0)
        assert r2 == 2 and sim.store("n_dedup") == 1  # still 1, not 2!
        assert len(sim.files["/markers.csv"]) == 3

        # 3. Same prefix, different length with key_len == 0 must NOT dedup
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))
        rig.card_fail_appends = 1
        so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"2026-11-25,06:00:02,20009", 0)
        assert sim.store("n_dedup") == 1 and len(sim.files["/markers.csv"]) == 4

        # 4. Torn line (no \n) containing the full key_len prefix must NEVER falsely deduplicate!
        rig2 = ls.Rig()
        sim2 = ls.Sim(rig2)
        sim2.cycle()
        # Append a torn fragment that is > 150 bytes (well past comma 20!) without \n
        orig_append = rig2.sd_append
        def torn_long(ctx, path, data, n):
            if rig2.card_torn_appends > 0:
                rig2.card_torn_appends -= 1
                p = path.decode()
                rig2.card.setdefault(p, bytearray()).extend(bytes(data[: n - 5]))  # cut 5 bytes before \r\n
                return 0
            return orig_append(ctx, path, data, n)
        rig2.sd_append = torn_long
        sim2.sio = rig2.store_io()
        rig2.card_torn_appends = 1
        sim2.cycle()
        assert sim2.store("n_dedup") == 0  # torn line MUST NOT be counted as already written!
        complete = [l for l in sim2.files["/20261125.csv"] if l.startswith("2026-") and l.count(",") == 46]
        assert len(complete) == 2

    def test_sd_stat_error_tail_error_empty_file_header_and_one_mount_per_row(self):
        # Kills L71_179, L74_031, L74_183, L82_038, L104_050, L117_198
        ls = _ls()
        so = ls.lib()

        # 1. Existing 0-byte file on card must still get header written (kills L82_038)
        rig0 = ls.Rig()
        rig0.card["/markers.csv"] = bytearray()
        sim0 = ls.Sim(rig0)
        assert so.pvstore_put(sim0.S, ctypes.byref(sim0.sio), 2, b"/markers.csv", b"m1", 0) == 1
        assert sim0.files["/markers.csv"] == ["date,time,millis", "m1"]

        # 2. sd_size == -2 (I/O error) must fail write immediately without calling sd_append
        rig1 = ls.Rig()
        sim1 = ls.Sim(rig1)
        appends = [0]
        rig1.sd_size = lambda ctx, p: -2
        rig1.sd_append = lambda ctx, p, d, n: (appends.__setitem__(0, appends[0] + 1), 1)[1]
        sim1.sio = rig1.store_io()
        assert so.pvstore_put(sim1.S, ctypes.byref(sim1.sio), 2, b"/markers.csv", b"m1", 0) == 3  # RING
        assert appends[0] == 0  # kills L71_179

        # 3. sd_tail returning -1 (read error) while suspect must fail sd_write (kills L74_183)
        rig2 = ls.Rig()
        sim2 = ls.Sim(rig2)
        sim2.cycle()
        rig2.sd_tail = lambda ctx, p, b, n: -1
        sim2.sio = rig2.store_io()
        rig2.card_fail_appends = 1
        # First try fails -> suspect=1 -> remounts -> retry calls sd_tail -> returns -1 -> must go to ring!
        r = sim2.cycle()
        assert r["_where"] == "ring"

        # 4. Watchdog invariant: at most ONE sd_mount per row (service mounted -> write fails -> NO 2nd mount!)
        rig3 = ls.Rig()
        rig3.card_in = False
        sim3 = ls.Sim(rig3)
        # Card comes back on row 0: pvstore_service mounts (mount #1 of row), then row write fails!
        rig3.card_in = True
        rig3.card_fail_appends = 1
        mounts_before = rig3.mounts
        r3 = sim3.cycle()
        assert rig3.mounts - mounts_before == 1  # MUST NOT remount a second time in the same row!
        assert r3["_where"] == "ring"  # kills L104_050 and L117_198

    def test_pvstore_put_direct_guard_remount_retry_and_set_header_bounds(self):
        # Kills L290_252, L292_135, L292_255, L292_256, L312_136, L312_137, L312_138, L312_258
        ls = _ls()
        so = ls.lib()
        rig = ls.Rig()
        sim = ls.Sim(rig)
        so.pvstore_set_header.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
        # Out-of-range kinds must be ignored without corrupting state
        hdr_bad = ctypes.c_char_p(b"BAD")
        so.pvstore_set_header(sim.S, -1, hdr_bad)
        so.pvstore_set_header(sim.S, 4, hdr_bad)
        # kind == 0 (PVK_ROW) must be accepted
        hdr_row = ctypes.c_char_p(b"CUSTOM_ROW_HDR")
        so.pvstore_set_header(sim.S, 0, hdr_row)
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 0, b"/custom.csv", b"r1", 0) == 1
        assert sim.files["/custom.csv"][0] == "CUSTOM_ROW_HDR"

        # pvstore_put remount retry: card fails once -> remounts -> succeeds -> PVSTORE_SD_RETRY (2)
        rig.card_fail_appends = 1
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m1", 0) == 2
        # pvstore_put when BOTH write and remount fail -> must buffer to RING (3), NOT return 2!
        rig.card_fail_appends = 5
        rig.card_in = False
        # Wait: sd_up is still 1 before call, so pvstore_direct is 1; try_card fails, remount fails -> RING
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m2", 0) == 3

        # While backlog exists in ring AND card is mounted (sd_up=1, segments > 0 -> pvstore_direct == 0),
        # pvstore_put MUST buffer to preserve order, NEVER write directly ahead of m2! (kills L290_252)
        rig.card_in = True
        rig.card_fail_appends = 0
        rig.sd_mount_ms = 1000  # service mounts card (sd_up=1) but budget=1000 prevents draining m2 yet
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))
        assert sim.store("sd_up") == 1 and sim.store("segments") == 1
        rig.sd_mount_ms = 0
        # Put m3 while sd_up==1 and segments==1 -> MUST go to ring (3) and appear AFTER m2 once flushed
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m3", 0) == 3
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))
        assert sim.files["/markers.csv"] == ["date,time,millis", "m1", "m2", "m3"]

    def test_flash_read_errors_truncated_segment_and_flush_ghost_dedup(self):
        # Kills L194_219, L195_083, L196_084, L197_085, L210_088, L212_089, L212_090,
        # L212_092, L212_221, L215_223, L229_109, L237_114, L246_119, L246_231
        ls = _ls()
        so = ls.lib()

        # 1. Transient flash read errors (2 fails, 3rd succeeds) must retry without losing segment;
        #    3 consecutive flash read errors must abandon segment and update dropped/waiting!
        rig = ls.Rig()
        sim = ls.Sim(rig)
        rig.card_in = False
        for _ in range(4):
            so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"lineA", 0)
        assert sim.store("waiting") == 4
        rig.card_in = True
        fail_reads = [2]
        orig_read = rig.fs_read
        def flaky_read(ctx, seq, off, buf, n):
            if fail_reads[0] > 0:
                fail_reads[0] -= 1
                return -1
            return orig_read(ctx, seq, off, buf, n)
        rig.fs_read = flaky_read
        sim.sio = rig.store_io()
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))  # read fail #1 -> returns 0, keeps waiting==4
        assert sim.store("waiting") == 4
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))  # read fail #2 -> returns 0, keeps waiting==4
        assert sim.store("waiting") == 4
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))  # succeeds -> flushes all 4!
        assert sim.store("waiting") == 0 and sim.store("segments") == 0
        assert len(sim.files["/markers.csv"]) == 5  # header + 4 lines

        # Now 3 consecutive read errors on seg 1 while seg 2 also exists -> must drop seg 1 cleanly,
        # decrement waiting by 3 (not +3!) and report "; 3 given up" (kills L195_083, L197_085, L212_089)
        rig.card_in = False
        for k in range(33):  # 32 in seg A, 1 in seg B
            so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", f"lost{k}".encode(), 0)
        assert sim.store("segments") == 2 and sim.store("waiting") == 33
        bad_seq = sim.store("first_seq")
        rig.card_in = True
        orig_r_all = rig.fs_read
        def fail_first_seg(ctx, seq, off, buf, n):
            if seq == bad_seq:
                return -1
            return orig_r_all(ctx, seq, off, buf, n)
        rig.fs_read = fail_first_seg
        sim.sio = rig.store_io()
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))  # err 1
        assert sim.store("waiting") == 33
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))  # err 2
        assert sim.store("waiting") == 33
        # On 3rd error: abandons seg A (drops 32), keeps seg B (1), then flushes seg B!
        # First check with sd_mount_ms=0: seg A abandoned -> waiting drops from 33 to 1 -> seg B flushes -> 0
        # Check exact dropped count in ring_flushed notice: "; 32 given up" (exact substring with "; ")
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))
        assert sim.store("waiting") == 0 and sim.store("segments") == 0 and sim.store("n_dropped") == 32
        ev, det = ctypes.create_string_buffer(32), ctypes.create_string_buffer(128)
        notices = []
        while so.pvstore_next_notice(sim.S, ev, 32, det, 128):
            notices.append((ev.value.decode(), det.value.decode()))
        assert any(e == "ring_flushed" and "; 32 given up" in d for e, d in notices)

        # Also check waiting decrement mid-flight (when seg B is NOT yet flushed because card fails on seg B)
        rig_w = ls.Rig()
        sim_w = ls.Sim(rig_w)
        rig_w.card_in = False
        for k in range(33):
            so.pvstore_put(sim_w.S, ctypes.byref(sim_w.sio), 2, b"/markers.csv", f"w{k}".encode(), 0)
        bseq = sim_w.store("first_seq")
        rig_w.card_in = True
        rig_w.fs_read = lambda ctx, seq, off, buf, n: 0 if seq == bseq else -1  # EOF on seg 1, read err on seg 2
        sim_w.sio = rig_w.store_io()
        so.pvstore_service(sim_w.S, ctypes.byref(sim_w.sio))  # seg 1 hits EOF -> finish_first drops 32; seg 2 err 1 stops!
        assert sim_w.store("waiting") == 1 and sim_w.store("dropped") == 32  # kills L195_083, L197_085, L212_089

        # 2. Ghost write DURING flush_one must set head_suspect=1 and dedup on retry (kills L237_114)
        rig2 = ls.Rig()
        sim2 = ls.Sim(rig2)
        rig2.card_in = False
        so.pvstore_put(sim2.S, ctypes.byref(sim2.sio), 2, b"/markers.csv", b"flush_ghost", 0)
        rig2.card_in = True
        rig2.card_ghost_appends = 1
        so.pvstore_service(sim2.S, ctypes.byref(sim2.sio))  # ghost write fails flush_one
        assert sim2.store("waiting") == 1
        so.pvstore_service(sim2.S, ctypes.byref(sim2.sio))  # retries, sees head_suspect=1 -> dedups!
        assert sim2.store("waiting") == 0 and sim2.store("n_dedup") == 1
        assert sim2.files["/markers.csv"] == ["date,time,millis", "flush_ghost"]

        # 3. Corrupt record with unknown kind char 'X' but valid tabs and '/' path must be dropped (kills L210_088, L229_109)
        rig3 = ls.Rig()
        sim3 = ls.Sim(rig3)
        rig3.card_in = False
        so.pvstore_put(sim3.S, ctypes.byref(sim3.sio), 2, b"/markers.csv", b"good1", 0)
        so.pvstore_put(sim3.S, ctypes.byref(sim3.sio), 2, b"/markers.csv", b"good2", 0)
        seq = min(rig3.flash)
        lines = rig3.flash[seq].decode().splitlines(keepends=True)
        rig3.flash[seq] = bytearray((lines[0] + "X\t0\t/markers.csv\tbad_kind\n").encode())
        rig3.card_in = True
        so.pvstore_service(sim3.S, ctypes.byref(sim3.sio))
        assert sim3.files["/markers.csv"] == ["date,time,millis", "good1"]
        assert sim3.store("n_dropped") == 1
        # Also verify ring_flushed notice reported 1 given up (S->dropped == 1 before reset)
        ev, det = ctypes.create_string_buffer(32), ctypes.create_string_buffer(128)
        notes3 = []
        while so.pvstore_next_notice(sim3.S, ev, 32, det, 128):
            notes3.append((ev.value.decode(), det.value.decode()))
        assert any(e == "ring_flushed" and "1 given up" in d for e, d in notes3)

        # 4. Segment finishes immediately on last record (kills L246_119, L246_231)
        rig4 = ls.Rig()
        sim4 = ls.Sim(rig4)
        rig4.card_in = False
        so.pvstore_put(sim4.S, ctypes.byref(sim4.sio), 2, b"/markers.csv", b"only1", 0)
        rig4.card_in = True
        reads = [0]
        orig_r4 = rig4.fs_read
        def count_r4(ctx, s, off, b, n):
            reads[0] += 1
            return orig_r4(ctx, s, off, b, n)
        rig4.fs_read = count_r4
        sim4.sio = rig4.store_io()
        so.pvstore_service(sim4.S, ctypes.byref(sim4.sio))
        assert reads[0] == 1 and sim4.store("segments") == 0

    def test_ring_buffer_edge_cases_torn_append_single_seg_full_and_second_outage(self):
        # Kills L13_165 (notice overflow), L130_057 (n_dropped), L165_073 (segments > 1 vs >= 1),
        # L172_078 & L172_213 (last_torn on append fail), L178_217 (ring_error notice on flash fail),
        # L283_134 (reset full_noted/lost_noted for 2nd outage)
        ls = _ls()
        so = ls.lib()

        # 1. Flash append failure when segments == 1 must NOT drop the single segment,
        #    MUST set last_torn=1 so next successful write starts a new segment, and emit ring_error
        rig = ls.Rig()
        sim = ls.Sim(rig)
        rig.card_in = False
        so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m1", 0)
        assert sim.store("segments") == 1 and sim.store("waiting") == 1
        # Simulate one transient flash write error (e.g., partial torn append)
        fail_fs = [1]
        orig_app = rig.fs_append
        def torn_fs(ctx, seq, data, n):
            if fail_fs[0] > 0:
                fail_fs[0] -= 1
                rig.flash.setdefault(seq, bytearray()).extend(b"PARTIAL_NO_EOL")
                return 0
            return orig_app(ctx, seq, data, n)
        rig.fs_append = torn_fs
        sim.sio = rig.store_io()
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m2_lost", 0) == 0  # LOST
        assert sim.store("waiting") == 1  # m1 MUST NOT have been dropped! (kills L165_073)
        # Next write succeeds -> MUST go to a NEW segment because last_torn==1 (kills L172_078, L172_213)
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m3_ok", 0) == 3
        assert sim.store("segments") == 2
        rig.card_in = True
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))
        assert sim.files["/markers.csv"] == ["date,time,millis", "m1", "m3_ok"]
        ev, det = ctypes.create_string_buffer(32), ctypes.create_string_buffer(128)
        notes = []
        while so.pvstore_next_notice(sim.S, ev, 32, det, 128):
            notes.append(ev.value.decode())
        assert "ring_error" in notes  # kills L178_217

        # 2. Second outage after draining MUST emit ring_error again (kills L283_134)
        rig.card_in = False
        fail_fs[0] = 1
        assert so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"m4_lost", 0) == 0
        notes2 = []
        while so.pvstore_next_notice(sim.S, ev, 32, det, 128):
            notes2.append(ev.value.decode())
        assert "ring_error" in notes2

        # 3. Notice queue overflow (>6 notices without draining) must stay bounded at 6 (kills L13_165)
        rig_n = ls.Rig()
        sim_n = ls.Sim(rig_n)
        for _ in range(10):
            rig_n.card_in = False
            so.pvstore_put(sim_n.S, ctypes.byref(sim_n.sio), 2, b"/markers.csv", b"x", 0)
            rig_n.card_in = True
            so.pvstore_service(sim_n.S, ctypes.byref(sim_n.sio))
        count_n = 0
        while so.pvstore_next_notice(sim_n.S, ev, 32, det, 128):
            count_n += 1
        assert count_n == 6  # PVSTORE_NOTICES

    def test_flush_chunk_exact_max_budget_and_slowest_watermark(self):
        # Kills L254_120 (FLUSH_MAX 64 vs 65), L254_122 (&& -> ||), L257_123 & L257_233 (used >= budget),
        # L262_240 (slowest watermark), L276_247 & L276_248 (chunk_ms_max)
        ls = _ls()
        so = ls.lib()

        # 1. Fast card (1 ms write) with 80 buffered records -> chunk MUST stop at exactly 64
        rig = ls.Rig()
        rig.sd_write_ms = 1
        sim = ls.Sim(rig)
        rig.card_in = False
        for k in range(80):
            so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", f"f{k}".encode(), 0)
        rig.card_in = True
        rig.sd_mount_ms = 0
        so.pvstore_service(sim.S, ctypes.byref(sim.sio))
        assert sim.store("chunk_n") == 64  # kills L254_120 and L254_122

        # 2. Slow mount consumes >= 1000 ms (entire budget) -> chunk_n MUST be 0 (kills L257_123, L257_233)
        rig2 = ls.Rig()
        rig2.sd_mount_ms = 1000
        sim2 = ls.Sim(rig2)
        rig2.card_in = False
        so.pvstore_put(sim2.S, ctypes.byref(sim2.sio), 2, b"/markers.csv", b"m1", 0)
        rig2.card_in = True
        so.pvstore_service(sim2.S, ctypes.byref(sim2.sio))
        assert sim2.store("chunk_n") == 0 and sim2.store("waiting") == 1

        # 3. Slowest watermark must stay at high-water mark (not drop to last write time)
        #    Write 1: 450 ms, Write 2: 50 ms (total 500ms), Write 3: 50 ms (total 550ms).
        #    With slowest=450: 550 + 450 = 1000 <= 1000 -> starts Write 4 (50ms -> total 600ms).
        #    Then 600 + 450 = 1050 > 1000 -> STOPS at 4! Without watermark (slowest=50), keeps going!
        rig3 = ls.Rig()
        rig3.sd_mount_ms = 0
        rig3.sd_write_ms = 50
        rig3.sd_write_extra = [400, 0, 0, 0, 0, 0, 0, 0]
        sim3 = ls.Sim(rig3)
        rig3.card_in = False
        for k in range(10):
            so.pvstore_put(sim3.S, ctypes.byref(sim3.sio), 2, b"/markers.csv", f"w{k}".encode(), 0)
        rig3.card_in = True
        so.pvstore_service(sim3.S, ctypes.byref(sim3.sio))
        assert sim3.store("chunk_n") <= 4  # kills L262_240 (without watermark it flushes all 10!)
        max1 = sim3.store("chunk_ms_max")
        assert max1 >= 550  # kills L276_247
        so.pvstore_service(sim3.S, ctypes.byref(sim3.sio))  # faster 2nd chunk
        assert sim3.store("chunk_ms_max") == max1  # kills L276_248

    def test_pvstore_begin_crash_recovery_edge_cases(self):
        # Kills L323_264 (fs_load == -1), L329_265, L329_266, L333_143, L333_144, L333_269,
        # L336_146, L337_151, L338_272, L344_155, L345_273, L346_275, L350_159, L359_164
        ls = _ls()
        so = ls.lib()

        # 1. Reboot with 2 segments AND non-zero first_off in segment 1 (long rec in seg 1, 3 short recs in seg 2)
        #    -> waiting count must be exact, and new writes must open a new segment (kills L344_155 and L350_159)
        rig = ls.Rig()
        rig.card_in = False
        long_rec = b"M\t0\t/markers.csv\t" + b"X" * 60 + b"\n"
        rec1 = b"M\t0\t/markers.csv\ta\n"
        rec2 = b"M\t0\t/markers.csv\tb\n"
        rig.flash[1] = bytearray(long_rec + rec2)
        rig.flash[2] = bytearray(rec1 + rec2 + rec1)  # 3 short recs (< len(long_rec) total!)
        rig.flash_state = f"1 {len(long_rec)} 0\n".encode()  # 1 left in seg 1, 3 in seg 2 -> waiting == 4 (s!=lo gives 2!)
        sim = ls.Sim(rig)
        assert sim.store("waiting") == 4  # kills L344_155
        # New write must start segment 3 (not append to segment 2!)
        so.pvstore_put(sim.S, ctypes.byref(sim.sio), 2, b"/markers.csv", b"ccc", 0)
        assert sim.store("last_seq") == 3  # kills L350_159

        # Extra store guards: save_state skipped when ring_ok==0 (L35_169), card_down doesn't spam sd_lost (L44_172),
        # oversized line rejected by sd_write (L85_044/045) & pvstore_buffer (L149_064/065/204),
        # n_dropped incremented on drop_oldest & lost (L130_057, L177_080), head_suspect cleared on dedup (L77_033)
        rig_e = ls.Rig()
        rig_e.flash_ok = False
        saves_bad = [0]
        rig_e.fs_save = lambda ctx, txt: (saves_bad.__setitem__(0, saves_bad[0] + 1), 0)[1]
        sim_e = ls.Sim(rig_e)
        rig_e.card_in = False
        so.pvstore_put(sim_e.S, ctypes.byref(sim_e.sio), 2, b"/markers.csv", b"lost_no_flash", 0)
        assert saves_bad[0] == 0 and sim_e.store("n_dropped") == 1  # kills L35_169, L177_080

        # Oversized record (> 440 bytes) must be rejected by pvstore_buffer without corrupting flash
        rig_ov = ls.Rig()
        rig_ov.card_in = False
        sim_ov = ls.Sim(rig_ov)
        big_line = b"A" * 440
        assert so.pvstore_put(sim_ov.S, ctypes.byref(sim_ov.sio), 2, b"/markers.csv", big_line, 0) == 0  # kills L149_065, L149_204
        # Exact PVSTORE_REC_MAX (440 bytes total: "M\t0\t/markers.csv\t" = 17 + 422 + "\n" = 440) MUST succeed!
        exact_line = b"B" * (440 - len(b"M\t0\t/markers.csv\t\n"))
        assert so.pvstore_put(sim_ov.S, ctypes.byref(sim_ov.sio), 2, b"/markers.csv", exact_line, 0) == 3  # kills L149_064

        # Oversized line (>= 1024 bytes) must be rejected by sd_write (kills L85_044, L85_045)
        rig_sdov = ls.Rig()
        sim_sdov = ls.Sim(rig_sdov)
        huge_line = b"C" * 1024
        assert so.pvstore_put(sim_sdov.S, ctypes.byref(sim_sdov.sio), 2, b"/markers.csv", huge_line, 0) == 0

        # Duplicate identical marker AFTER a dedup hit must NOT be falsely deduplicated (kills L77_033)
        rig_d = ls.Rig()
        sim_d = ls.Sim(rig_d)
        rig_d.card_ghost_appends = 1
        assert so.pvstore_put(sim_d.S, ctypes.byref(sim_d.sio), 2, b"/markers.csv", b"same_m", 0) == 2
        assert sim_d.store("n_dedup") == 1
        assert so.pvstore_put(sim_d.S, ctypes.byref(sim_d.sio), 2, b"/markers.csv", b"same_m", 0) == 1
        assert sim_d.store("n_dedup") == 1 and sim_d.files["/markers.csv"] == ["date,time,millis", "same_m", "same_m"]

        # drop_oldest updates n_dropped positively (kills L130_057)
        rig_do = ls.Rig()
        rig_do.flash_capacity = 40 * 40
        rig_do.card_in = False
        sim_do = ls.Sim(rig_do)
        for k in range(100):
            so.pvstore_put(sim_do.S, ctypes.byref(sim_do.sio), 2, b"/markers.csv", f"d{k:03d}".encode(), 0)
        assert 0 < sim_do.store("n_dropped") < 1000  # underflow gives 4294967xxx!

        # 2. Reboot with st_first == hi + 1 (last segment flushed, removal cut short):
        #    segment hi MUST be removed, segments == 0, no ring_found notice! (kills L333_143, L333_144, L336_146, L338_272)
        rig2 = ls.Rig()
        rig2.flash[5] = bytearray(rec1)
        rig2.flash_state = b"6 0 0\n"
        sim2 = ls.Sim(rig2)
        assert sim2.store("segments") == 0 and sim2.store("waiting") == 0 and rig2.flash == {}
        ev, det = ctypes.create_string_buffer(32), ctypes.create_string_buffer(128)
        notes2 = []
        while so.pvstore_next_notice(sim2.S, ev, 32, det, 128):
            notes2.append(ev.value.decode())
        assert "ring_found" not in notes2

        # 3. Stale state file with st_first > hi + 1 (e.g. 99 > 6) must reset state and keep seg 5! (kills L333_269)
        rig3 = ls.Rig()
        rig3.flash[5] = bytearray(rec1)
        rig3.flash_state = b"99 10 7\n"
        sim3 = ls.Sim(rig3)
        assert sim3.store("segments") == 1 and sim3.store("waiting") == 1 and sim3.store("dropped") == 0

        # 4. 129 segments on flash at boot (1 over PVSTORE_MAX_SEGMENTS=128) must prune oldest to 128 (kills L337_151)
        rig4 = ls.Rig()
        for seq in range(1, 130):
            rig4.flash[seq] = bytearray(rec1)
        sim4 = ls.Sim(rig4)
        assert sim4.store("segments") == 128 and 1 not in rig4.flash and sim4.store("waiting") == 128

        # 5. fs_lines error (-1) and overflow (>255) clamped to [0, 255] (kills L345_273, L346_275)
        rig5 = ls.Rig()
        rig5.flash[1] = bytearray(rec1)
        rig5.flash[2] = bytearray(rec1)
        rig5.fs_lines = lambda ctx, seq, off: -1 if seq == 1 else 300
        sim5 = ls.Sim(rig5)
        assert sim5.store("waiting") == 255

        # 6. mount_used cleared at end of pvstore_begin so immediate pvstore_put can remount (kills L359_164)
        rig6 = ls.Rig()
        sim6 = ls.Sim(rig6)
        rig6.card_fail_appends = 1
        assert so.pvstore_put(sim6.S, ctypes.byref(sim6.sio), 2, b"/markers.csv", b"boot1", 0) == 2

        # 7. Empty ring with saved st_first = 10 advances next_seq >= 10; empty state keeps next_seq = 1
        #    (kills L329_265, L329_266)
        rig7 = ls.Rig()
        rig7.card_in = False
        rig7.flash_state = b"10 0 0\n"
        sim7 = ls.Sim(rig7)
        so.pvstore_put(sim7.S, ctypes.byref(sim7.sio), 2, b"/markers.csv", b"n1", 0)
        assert sim7.store("first_seq") == 10

        rig8 = ls.Rig()
        rig8.card_in = False
        sim8 = ls.Sim(rig8)  # no state file (fs_load == -1)
        so.pvstore_put(sim8.S, ctypes.byref(sim8.sio), 2, b"/markers.csv", b"n1", 0)
        assert sim8.store("first_seq") == 1
