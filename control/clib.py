"""firmware/libraries/PvDaq/src/pv_ctrl_logic.c compiled with gcc into a shared library and
bound with ctypes: the SAME code the ESP32 runs decides here too (tests/test_ctrl_logic.py,
control/sim.py). PROPOSAL pending the supervisor."""
import ctypes
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "firmware/libraries/PvDaq/src"
C_FILES = ["pv_ctrl_logic.c", "pv_pump_logic.c", "pv_float_logic.c", "pv_selftest_logic.c",
           "pv_marker_logic.c", "pv_probe_logic.c", "pv_washout_logic.c", "pv_sched_logic.c",
           "pv_wifi_logic.c"]

u8, u32, i32, f32 = ctypes.c_uint8, ctypes.c_uint32, ctypes.c_int32, ctypes.c_float
_LIB = None
MAX_ARMS = 8


class PumpCfg(ctypes.Structure):        # mirrors pump_cfg_t (pv_pump_logic.h)
    _fields_ = [("ramp_ms", u32), ("max_step_ms", u32), ("d_min", f32),
                ("i_trip_a", f32), ("i_trip_n", u32),
                ("i_dry_a", f32), ("prime_ms", u32), ("dry_ms", u32),
                ("ina_fail_limit", u32)]


class PumpState(ctypes.Structure):      # mirrors pump_t
    _fields_ = [("cfg", PumpCfg), ("state", u32), ("trip_reason", u32), ("d", f32),
                ("d_req", f32), ("i_last", f32), ("t_last_ms", u32), ("t_start_ms", u32),
                ("over_n", u32), ("fail_n", u32), ("dry_active", u32), ("dry_since_ms", u32)]


class Event(ctypes.Structure):          # mirrors ctrl_event_t
    _fields_ = [("id", u32), ("arm", i32), ("pct", u32), ("block", u32), ("pos", u32),
                ("seed", u32), ("start_ms", u32), ("unix_s", u32), ("score", f32),
                ("g", f32), ("bat_v", f32), ("controlled", u32), ("sprayed_ms", u32),
                ("flow_pulses", u32), ("pump_wh", f32), ("pump_j", f32), ("mean_pump_i", f32),
                ("end", u32), ("skip", u32)]


class Saved(ctypes.Structure):          # mirrors ctrl_saved_t (pv_ctrl_logic.h), same order
    _fields_ = [("magic", u32), ("seed", u32), ("block", u32), ("pos", u32),
                ("next_event_id", u32), ("open_event", u32), ("lock_until_s", u32),
                ("last_spray_end_s", u32), ("day", u32), ("events_day", u32),
                ("spray_ms_day", u32), ("litres_day", f32), ("n_arms", u8),
                ("arm_pct", u8 * MAX_ARMS), ("pad", u8 * 3), ("open", Event)]


class Cfg(ctypes.Structure):            # mirrors ctrl_cfg_t
    _fields_ = [("spray_ms", u32), ("d_min", f32), ("has_flow", u32), ("lockout_s", u32),
                ("g_min", f32), ("bat_min_v", f32), ("max_events_day", u32),
                ("max_spray_s_day", u32), ("max_l_day", f32), ("pulses_per_l", f32),
                ("flow_check_ms", u32), ("mark_valid_ms", u32),
                ("enable_washout", u32), ("washout_min_s", u32), ("washout_max_s", u32),
                ("washout_dt_c", f32), ("washout_u_eff", f32)]


class In(ctypes.Structure):             # mirrors ctrl_in_t
    _fields_ = [("now_ms", u32), ("unix_s", u32), ("have_time", i32), ("score", f32),
                ("g", f32), ("bat_v", f32), ("t_mod", f32), ("ta", f32),
                ("pump_fault", i32), ("flow_ok", i32), ("flow_pulses", u32), ("tank_low", i32)]


class Tick(ctypes.Structure):           # mirrors ctrl_tick_t
    _fields_ = [("now_ms", u32), ("pump_on", i32), ("pump_fault", i32), ("flow_pulses", u32),
                ("pump_w", f32), ("pump_v", f32), ("pump_i", f32), ("tank_low", i32)]


class FloatGuard(ctypes.Structure):     # mirrors float_guard_t (pv_float_logic.h)
    _fields_ = [("debounce_ms", u32), ("low_level", i32), ("tank_low", i32), ("raw_low", i32),
                ("pending", u32), ("since_ms", u32)]


SELFTEST_MAX_SAMPLES = 64


class SelfTestCfg(ctypes.Structure):    # mirrors selftest_cfg_t (pv_selftest_logic.h)
    _fields_ = [("enabled", u32), ("utc_min", u32), ("window_min", u32), ("run_ms", u32),
                ("settle_ms", u32), ("i_low_a", f32), ("i_high_a", f32), ("flow_min_lmin", f32),
                ("min_pulses", u32), ("pulses_per_l", f32), ("bat_min_v", f32)]


class SelfTestOut(ctypes.Structure):    # mirrors selftest_out_t
    _fields_ = [("result", u32), ("median_i_a", f32), ("flow_lmin", f32), ("pulses", u32),
                ("run_ms", u32), ("samples", u32), ("trip_reason", u32), ("unix_s", u32)]


class SelfTest(ctypes.Structure):       # mirrors selftest_t
    _fields_ = [("cfg", SelfTestCfg), ("active", u32), ("fault", u32), ("last_day", u32),
                ("start_ms", u32), ("start_unix_s", u32), ("flow_start", u32),
                ("last_result", u32), ("n_samples", u32),
                ("i_samples", f32 * SELFTEST_MAX_SAMPLES)]


class MarkerCfg(ctypes.Structure):      # mirrors marker_cfg_t (pv_marker_logic.h)
    _fields_ = [("debounce_ms", u32), ("min_press_ms", u32), ("window_ms", u32), ("long_ms", u32)]


class MarkerDec(ctypes.Structure):      # mirrors marker_dec_t
    _fields_ = [("cfg", MarkerCfg), ("debounced", i32), ("raw_last", i32), ("raw_pending", u32),
                ("raw_since_ms", u32), ("press_start_ms", u32), ("first_press_ms", u32),
                ("window_start_ms", u32), ("short_count", u32), ("long_emitted", u32)]


PROBE_N_PANEL = 5


class ProbeCfg(ctypes.Structure):       # mirrors probe_cfg_t (pv_probe_logic.h)
    _fields_ = [("enabled", u32), ("check_s", u32), ("fault_checks", u32),
                ("dev_max_c", f32), ("lsb_c", f32), ("median_move_c", f32)]


class ProbeCheck(ctypes.Structure):     # mirrors probe_check_t
    _fields_ = [("cfg", ProbeCfg), ("has_last_check", u32), ("last_check_s", u32),
                ("flags", u32), ("last_median", f32), ("dev_run", u32 * PROBE_N_PANEL),
                ("stuck_run", u32 * PROBE_N_PANEL), ("stuck_ref_t", f32 * PROBE_N_PANEL),
                ("stuck_ref_med", f32 * PROBE_N_PANEL), ("stuck_has_ref", u8 * PROBE_N_PANEL),
                ("pad", u8 * 3)]


PROBE_GATE_RUN = 1 << 0
PROBE_GATE_RESET = 1 << 1
PROBE_GATE_SKIPPED = 1 << 2
PROBE_GATE_RESET_FAILS = 1 << 3
PROBE_GATE_RESET_PROBES = 1 << 4


class DetGateCfg(ctypes.Structure):     # mirrors det_gate_cfg_t (pv_probe_logic.h)
    _fields_ = [("start_min", i32), ("end_min", i32), ("min_good_probes", i32),
                ("reset_after_fails", u8), ("pad", u8 * 3)]


class DetGate(ctypes.Structure):        # mirrors det_gate_t (pv_probe_logic.h)
    _fields_ = [("cfg", DetGateCfg), ("det_doy", i32), ("det_fails", u8),
                ("det_good_mask", u8), ("pad", u8 * 2)]


class WashoutCfg(ctypes.Structure):     # mirrors washout_cfg_t (pv_washout_logic.h)
    _fields_ = [("min_lockout_s", u32), ("max_lockout_s", u32), ("fixed_lockout_s", u32),
                ("dt_c", f32), ("u_eff", f32)]


SCHED_MAX_ENTRIES = 64


class SchedEntry(ctypes.Structure):     # mirrors sched_entry_t (pv_sched_logic.h)
    _fields_ = [("start_unix_s", u32), ("duration_s", u32), ("duty_pct", u8),
                ("fired", u8), ("pad", u8 * 2)]


class SchedTable(ctypes.Structure):     # mirrors sched_table_t
    _fields_ = [("count", u32), ("bad_lines", u32), ("overflow_lines", u32),
                ("entries", SchedEntry * SCHED_MAX_ENTRIES)]


TG_QUEUE_CAP = 12
TG_MSG_MAX = 256


class TgQueue(ctypes.Structure):        # mirrors tg_queue_t (pv_wifi_logic.h)
    _fields_ = [("head", u32), ("count", u32), ("dropped", u32),
                ("msgs", (ctypes.c_char * TG_MSG_MAX) * TG_QUEUE_CAP)]


class WifiStatus(ctypes.Structure):     # mirrors wifi_status_t
    _fields_ = [("t_mod_c", f32), ("irradiance_wm2", f32), ("bat_v", f32),
                ("last_alarm_unix_s", u32), ("last_alarm_bits", i32), ("tank_low", i32),
                ("ctrl_mode", i32), ("events_day", u32), ("spray_s_day", u32),
                ("litres_day", f32), ("probe_flag", u32), ("uptime_s", u32),
                ("ota_enabled", i32)]


class Ctrl(ctypes.Structure):           # mirrors ctrl_t
    _fields_ = [("cfg", Cfg), ("s", Saved), ("dirty", u32), ("interrupted", u32), ("cut", Event),
                ("active", u32), ("active_spray_ms", u32), ("duty", f32), ("last_ms", u32),
                ("flow_fault", u32), ("flow_start", u32), ("flow_last", u32), ("still_ms", u32),
                ("mark_pending", u32), ("mark_ms", u32),
                ("energy_j", ctypes.c_double), ("curr_as", ctypes.c_double),
                ("energy_n", u32), ("curr_ms", u32), ("curr_n", u32), ("ev", Event)]


OFF, MANUAL, AUTO = 0, 1, 2
IGNORED, STARTED, SKIPPED = 0, 1, 2
END = {0: "", 1: "done", 2: "mode_change", 3: "operator_stop", 4: "reboot", 5: "pump_fault",
       6: "no_flow", 7: "tank_low"}
SKIP = {0: "", 1: "busy", 2: "no_time", 3: "lockout", 4: "cap_events", 5: "cap_spray",
        6: "g_low", 7: "bat_low", 8: "pump_fault", 9: "flow", 10: "cap_litres", 11: "tank_low"}

# The defaults of pv_config.h (the control-loop block). Every one is an [ASSUMPTION]; d_min
# here is 0.30, NOT the firmware's assumed 0.50: with 0.50 the 30 % arm refuses AUTO, so the
# simulation stands for the case "the bucket test found that 30 % runs the pump".
DEFAULTS = dict(spray_s=60.0, d_min=0.30, has_flow=1, lockout_min=15.0, g_min=400.0,
                bat_min_v=12.2, max_events_day=12, max_spray_s_day=900, max_l_day=4.0,
                pulses_per_l=0.0, flow_check_s=15.0, mark_valid_min=30.0,
                enable_washout=0, washout_min_min=5.0, washout_max_min=30.0,
                washout_dt_c=1.0, washout_u_eff=38.68)


def find_gcc():
    return shutil.which("gcc")


def lib():
    """The logic as a shared library (once per process), warnings as errors."""
    global _LIB
    if _LIB is not None:
        return _LIB
    out = pathlib.Path(tempfile.mkdtemp(prefix="pvctrl_")) / "pv_ctrl_logic.so"
    subprocess.run([find_gcc(), "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-shared",
                    "-fPIC", *[str(SRC / f) for f in C_FILES], "-o", str(out), "-lm"],
                   check=True)
    so = ctypes.CDLL(str(out))
    so.ctrl_mode_text.argtypes = [ctypes.c_int]
    so.ctrl_mode_text.restype = ctypes.c_char_p
    so.ctrl_mode_parse.argtypes = [ctypes.c_char_p]
    so.ctrl_mode_refusal.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    so.ctrl_mode_refusal.restype = ctypes.c_char_p
    so.ctrl_boot_mode.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    so.ctrl_manual_pump_allowed.argtypes = [ctypes.c_int]
    P, E = ctypes.POINTER(Ctrl), ctypes.POINTER(Event)
    so.ctrl_init.argtypes = [P, ctypes.POINTER(Cfg)]
    so.ctrl_set_arms.argtypes = [P, ctypes.POINTER(u8), ctypes.c_int, u32]
    so.ctrl_arms_error_text.argtypes = [ctypes.c_int]
    so.ctrl_load.argtypes = [P, ctypes.c_void_p, u32]
    so.ctrl_auto_refusal.argtypes = [P]
    so.ctrl_block_order.argtypes = [u32, u32, ctypes.c_int, ctypes.POINTER(u8)]
    so.ctrl_next_arm.argtypes = [P]
    so.ctrl_alarm.argtypes = [P, ctypes.c_int, ctypes.POINTER(In), E]
    so.ctrl_scheduled.argtypes = [P, ctypes.c_int, ctypes.POINTER(In), u8, u32, E]
    so.ctrl_service.argtypes = [P, ctypes.POINTER(Tick), E]
    so.ctrl_mark.argtypes = [P, u32]
    so.ctrl_clear_fault.argtypes = [P]
    so.ctrl_sync_day.argtypes = [P, u32]
    so.ctrl_litres_day.argtypes, so.ctrl_litres_day.restype = [P, u32, ctypes.c_int], f32
    so.ctrl_litre_cap_active.argtypes, so.ctrl_litre_cap_active.restype = [P], ctypes.c_int
    so.ctrl_reset_litres_day.argtypes = [P]
    so.ctrl_abort.argtypes = [P, u32, u32, E]
    F = ctypes.POINTER(FloatGuard)
    so.float_init.argtypes = [F, u32, ctypes.c_int, ctypes.c_int, u32]
    so.float_update.argtypes, so.float_update.restype = [F, ctypes.c_int, u32], ctypes.c_int
    so.float_sizeof.restype = u32
    assert so.float_sizeof() == ctypes.sizeof(FloatGuard)
    ST, STC, STO = ctypes.POINTER(SelfTest), ctypes.POINTER(SelfTestCfg), ctypes.POINTER(SelfTestOut)
    so.selftest_init.argtypes = [ST, STC]
    so.selftest_restore.argtypes = [ST, u32, u32]
    so.selftest_median.argtypes, so.selftest_median.restype = [ctypes.POINTER(f32), u32], f32
    so.selftest_classify.argtypes, so.selftest_classify.restype = [STC, f32, f32, u32, u32], u32
    so.selftest_maybe_start.argtypes = [ST, ctypes.c_int, ctypes.c_int, ctypes.c_int, u32,
                                        ctypes.c_int, f32, ctypes.c_int, ctypes.c_int, u32, u32]
    so.selftest_begin_run.argtypes = [ST, u32, u32]
    so.selftest_sample.argtypes = [ST, u32, f32, ctypes.c_int]
    so.selftest_service.argtypes = [ST, u32, u32, ctypes.c_int, u32, ctypes.c_int, STO]
    so.selftest_abort.argtypes = [ST]
    so.selftest_clear_fault.argtypes = [ST]
    so.selftest_result_text.argtypes, so.selftest_result_text.restype = [u32], ctypes.c_char_p
    for f in (so.selftest_sizeof, so.selftest_cfg_sizeof, so.selftest_out_sizeof):
        f.restype = u32
    assert so.selftest_sizeof() == ctypes.sizeof(SelfTest)
    assert so.selftest_cfg_sizeof() == ctypes.sizeof(SelfTestCfg)
    assert so.selftest_out_sizeof() == ctypes.sizeof(SelfTestOut)
    MK, MKC = ctypes.POINTER(MarkerDec), ctypes.POINTER(MarkerCfg)
    so.marker_init.argtypes = [MK, MKC, ctypes.c_int, u32]
    so.marker_update.argtypes = [MK, ctypes.c_int, u32, ctypes.POINTER(u32)]
    so.marker_code_text.argtypes, so.marker_code_text.restype = [ctypes.c_int], ctypes.c_char_p
    so.marker_sizeof.restype = so.marker_cfg_sizeof.restype = u32
    assert so.marker_sizeof() == ctypes.sizeof(MarkerDec)
    assert so.marker_cfg_sizeof() == ctypes.sizeof(MarkerCfg)
    PR, PRC = ctypes.POINTER(ProbeCheck), ctypes.POINTER(ProbeCfg)
    so.probe_init.argtypes = [PR, PRC]
    so.probe_update.argtypes, so.probe_update.restype = [PR, u32, ctypes.POINTER(f32)], u32
    so.probe_sizeof.restype = so.probe_cfg_sizeof.restype = u32
    so.probe_is_sentinel.argtypes, so.probe_is_sentinel.restype = [f32], ctypes.c_int
    so.probe_detector_inputs.argtypes = [ctypes.POINTER(f32), u32, ctypes.POINTER(ctypes.c_double)]
    so.probe_detector_inputs.restype = ctypes.c_int
    assert so.probe_sizeof() == ctypes.sizeof(ProbeCheck)
    assert so.probe_cfg_sizeof() == ctypes.sizeof(ProbeCfg)
    DG, DGC = ctypes.POINTER(DetGate), ctypes.POINTER(DetGateCfg)
    so.probe_det_gate_init.argtypes = [DG, DGC]
    so.probe_det_gate_step.argtypes = [
        DG, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(f32), u32,
        ctypes.c_double, ctypes.c_double, ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(u8)]
    so.probe_det_gate_step.restype = u32
    so.probe_det_gate_sizeof.restype = so.probe_det_gate_cfg_sizeof.restype = u32
    assert so.probe_det_gate_sizeof() == ctypes.sizeof(DetGate)
    assert so.probe_det_gate_cfg_sizeof() == ctypes.sizeof(DetGateCfg)
    WC = ctypes.POINTER(WashoutCfg)
    so.washout_expected_t.argtypes, so.washout_expected_t.restype = [f32, f32, f32], f32
    so.washout_eval.argtypes = [WC, u32, u32, f32, f32, f32]
    so.washout_is_locked.argtypes = [WC, u32, u32, f32, f32, f32]
    SC, SE = ctypes.POINTER(SchedTable), ctypes.POINTER(SchedEntry)
    so.sched_init.argtypes = [SC]
    so.sched_parse_line.argtypes = [ctypes.c_char_p, u32, SE]
    so.sched_parse_text.argtypes, so.sched_parse_text.restype = [SC, ctypes.c_char_p, u32], u32
    so.sched_due.argtypes = [SC, u32, u32, SE]
    so.sched_sizeof.restype = so.sched_entry_sizeof.restype = u32
    assert so.sched_sizeof() == ctypes.sizeof(SchedTable)
    assert so.sched_entry_sizeof() == ctypes.sizeof(SchedEntry)
    TQ, WS = ctypes.POINTER(TgQueue), ctypes.POINTER(WifiStatus)
    so.wifi_ota_password_ok.argtypes = [ctypes.c_char_p]
    so.wifi_ota_allowed.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p]
    so.tg_queue_init.argtypes = [TQ]
    so.tg_queue_push.argtypes = [TQ, ctypes.c_char_p]
    so.tg_queue_pop.argtypes = [TQ, ctypes.c_char_p, ctypes.c_int]
    so.tg_fmt_event.argtypes = [E, ctypes.c_char_p, f32, ctypes.c_char_p, ctypes.c_int]
    so.tg_fmt_skip.argtypes = [E, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    so.tg_fmt_fault.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                                ctypes.c_char_p, ctypes.c_int]
    so.tg_fmt_summary.argtypes = [ctypes.c_char_p, u32, u32, f32, f32, u32,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    so.wifi_sunset_due.argtypes = [ctypes.POINTER(u32), ctypes.c_int, u32, u32]
    so.wifi_json_escape.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    so.wifi_render_status_html.argtypes = [WS, ctypes.c_char_p, ctypes.c_int]
    so.tg_queue_sizeof.restype = so.wifi_status_sizeof.restype = u32
    assert so.tg_queue_sizeof() == ctypes.sizeof(TgQueue)
    assert so.wifi_status_sizeof() == ctypes.sizeof(WifiStatus)
    for f in (so.ctrl_arms_error_text, so.ctrl_auto_refusal, so.ctrl_end_text, so.ctrl_skip_text):
        f.restype = ctypes.c_char_p
    so.ctrl_end_text.argtypes = so.ctrl_skip_text.argtypes = [u32]
    Q = ctypes.POINTER(PumpState)
    so.pump_init.argtypes = [Q, ctypes.POINTER(PumpCfg), u32]
    so.pump_request.argtypes = [Q, f32]
    so.pump_service.argtypes, so.pump_service.restype = [Q, u32], f32
    so.pump_reading.argtypes = [Q, u32, f32, ctypes.c_int]
    so.pump_clear.argtypes = [Q]
    so.pump_sizeof.restype = u32
    assert so.pump_sizeof() == ctypes.sizeof(PumpState)
    so.ctrl_events_header.restype = ctypes.c_char_p
    so.ctrl_event_line.argtypes = [E, ctypes.c_char_p, ctypes.c_char_p, f32, ctypes.c_char_p,
                                   ctypes.c_int]
    for f in (so.ctrl_sizeof, so.ctrl_saved_sizeof, so.ctrl_event_sizeof):
        f.restype = u32
    assert so.ctrl_sizeof() == ctypes.sizeof(Ctrl)            # the mirrors above are in step
    assert so.ctrl_saved_sizeof() == ctypes.sizeof(Saved)
    assert so.ctrl_event_sizeof() == ctypes.sizeof(Event)
    _LIB = so
    return so


class Controller:
    """One ctrl_t, as the logger holds it. `saved` is the NVS blob (bytes) after the last
    save: the logger writes it whenever the logic sets `dirty`."""

    def __init__(self, arms=(0, 30, 50, 70, 100), seed=1, so=None, **cfg):
        self.so = so or lib()
        k = {**DEFAULTS, **cfg}
        self.kw = k
        self.cfg = Cfg(spray_ms=int(round(k["spray_s"] * 1000)), d_min=k["d_min"],
                       has_flow=k["has_flow"], lockout_s=int(round(k["lockout_min"] * 60)),
                       g_min=k["g_min"], bat_min_v=k["bat_min_v"],
                       max_events_day=k["max_events_day"], max_spray_s_day=k["max_spray_s_day"],
                       max_l_day=k["max_l_day"], pulses_per_l=k["pulses_per_l"],
                       flow_check_ms=int(round(k["flow_check_s"] * 1000)),
                       mark_valid_ms=int(round(k["mark_valid_min"] * 60000)),
                       enable_washout=int(k["enable_washout"]),
                       washout_min_s=int(round(k["washout_min_min"] * 60)),
                       washout_max_s=int(round(k["washout_max_min"] * 60)),
                       washout_dt_c=k["washout_dt_c"], washout_u_eff=k["washout_u_eff"])
        self.C = Ctrl()
        self.so.ctrl_init(ctypes.byref(self.C), ctypes.byref(self.cfg))
        if arms is not None:
            err = self.set_arms(arms, seed)
            assert err == 0, self.so.ctrl_arms_error_text(err)
        self.saved = None
        self.save()

    def set_arms(self, arms, seed):
        a = (u8 * len(arms))(*arms)
        return self.so.ctrl_set_arms(ctypes.byref(self.C), a, len(arms), seed)

    def save(self):
        """What the logger does when dirty is set: the blob goes to NVS."""
        if self.C.dirty:
            self.saved = bytes(self.C.s)
            self.C.dirty = 0

    @classmethod
    def reboot(cls, blob, so=None, **cfg):
        """A board restart: a fresh ctrl_t and the blob read back from NVS."""
        c = cls(arms=None, so=so, **cfg)
        buf = ctypes.create_string_buffer(blob, len(blob))
        assert c.so.ctrl_load(ctypes.byref(c.C), buf, len(blob)) == 1
        c.save()
        return c

    def alarm(self, now_ms, score=0.9, mode=AUTO, unix_s=None, g=800.0, bat_v=12.8,
              t_mod=float("nan"), ta=float("nan"),
              pump_fault=False, flow_ok=True, flow_pulses=0, tank_low=False):
        """unix_s None: a UTC time made from now_ms (day 2026-11-25 06:00 UTC + now_ms)."""
        if unix_s is None:
            unix_s = 1795586400 + now_ms // 1000
        x = In(now_ms=now_ms % 2 ** 32, unix_s=max(unix_s, 0), have_time=int(unix_s > 0),
               score=score, g=g, bat_v=bat_v, t_mod=t_mod, ta=ta,
               pump_fault=int(pump_fault), flow_ok=int(flow_ok),
               flow_pulses=flow_pulses, tank_low=int(tank_low))
        ev = Event()
        r = self.so.ctrl_alarm(ctypes.byref(self.C), mode, ctypes.byref(x), ctypes.byref(ev))
        self.save()
        return r, ev

    def scheduled(self, now_ms, duty_pct, duration_s=60, mode=AUTO, unix_s=None, g=800.0,
                  bat_v=12.8, t_mod=float("nan"), ta=float("nan"),
                  pump_fault=False, flow_ok=True, flow_pulses=0, tank_low=False):
        if unix_s is None:
            unix_s = 1795586400 + now_ms // 1000
        x = In(now_ms=now_ms % 2 ** 32, unix_s=max(unix_s, 0), have_time=int(unix_s > 0),
               score=float("nan"), g=g, bat_v=bat_v, t_mod=t_mod, ta=ta,
               pump_fault=int(pump_fault), flow_ok=int(flow_ok),
               flow_pulses=flow_pulses, tank_low=int(tank_low))
        ev = Event()
        r = self.so.ctrl_scheduled(ctypes.byref(self.C), mode, ctypes.byref(x), int(duty_pct),
                                   int(duration_s * 1000), ctypes.byref(ev))
        self.save()
        return r, ev

    def service(self, now_ms, pump_on, pump_fault=False, flow_pulses=None, pump_w=6.0,
                pump_v=float("nan"), pump_i=float("nan"), tank_low=False):
        """flow_pulses None: water flows (a count that rises with the spray time).
        pump_w: fallback W if pump_v/pump_i are NaN."""
        if flow_pulses is None:
            flow_pulses = now_ms // 100
        t = Tick(now_ms=now_ms % 2 ** 32, pump_on=int(pump_on), pump_fault=int(pump_fault),
                 flow_pulses=flow_pulses % 2 ** 32, pump_w=pump_w, pump_v=pump_v, pump_i=pump_i,
                 tank_low=int(tank_low))
        ev = Event()
        r = self.so.ctrl_service(ctypes.byref(self.C), ctypes.byref(t), ctypes.byref(ev))
        self.save()
        return ev if r else None

    def litres_day(self, unix_s=None):
        if unix_s is None:
            return float(self.so.ctrl_litres_day(ctypes.byref(self.C), 0, 0))
        return float(self.so.ctrl_litres_day(ctypes.byref(self.C), unix_s, 1))

    def reset_litres_day(self):
        self.so.ctrl_reset_litres_day(ctypes.byref(self.C))
        self.save()

    def mark(self, now_ms):
        self.so.ctrl_mark(ctypes.byref(self.C), now_ms % 2 ** 32)

    def clear_fault(self):
        self.so.ctrl_clear_fault(ctypes.byref(self.C))

    def abort(self, now_ms, why):
        ev = Event()
        r = self.so.ctrl_abort(ctypes.byref(self.C), now_ms, why, ctypes.byref(ev))
        self.save()
        return ev if r else None

    def arms(self):
        return list(self.C.s.arm_pct[:self.C.s.n_arms])


def block_order(seed, block, n, so=None):
    """The C function ctrl_block_order, for checking control/design.py against it."""
    so = so or lib()
    out = (u8 * n)()
    so.ctrl_block_order(seed, block, n, out)
    return list(out)


def event_line(ev, utc="", load_mode="controller", pulses_per_l=0.0, so=None):
    """The /ctrl_events.csv line the firmware writes for this record (no line end)."""
    so = so or lib()
    out = ctypes.create_string_buffer(400)
    n = so.ctrl_event_line(ctypes.byref(ev), utc.encode(), load_mode.encode(), pulses_per_l,
                           out, 400)
    assert n > 0
    return out.value.decode()


def events_header(so=None):
    return (so or lib()).ctrl_events_header().decode()


PUMP_TRIP = 3
# pv_config.h pump block (all [ASSUMPTION]); i_dry_a / d_min are changed by the simulation.
PUMP_DEFAULTS = dict(ramp_ms=1000, max_step_ms=20, d_min=0.50, i_trip_a=1.5, i_trip_n=3,
                     i_dry_a=0.20, prime_ms=10000, dry_ms=3000, ina_fail_limit=3)


class Pump:
    """pv_pump_logic.c: soft start, over-current / dry-run / sensor-loss trips (the same code
    as the board). The simulation feeds it the current the twin's pump would draw."""

    def __init__(self, now_ms=0, so=None, **cfg):
        self.so = so or lib()
        self.cfg = PumpCfg(**{**PUMP_DEFAULTS, **cfg})
        self.P = PumpState()
        self.so.pump_init(ctypes.byref(self.P), ctypes.byref(self.cfg), now_ms % 2 ** 32)

    def request(self, duty):
        self.so.pump_request(ctypes.byref(self.P), duty)

    def service(self, now_ms):
        return self.so.pump_service(ctypes.byref(self.P), now_ms % 2 ** 32)

    def reading(self, now_ms, amps, ok=True):
        self.so.pump_reading(ctypes.byref(self.P), now_ms % 2 ** 32, amps, int(ok))

    def off(self, now_ms):
        self.request(0.0)
        return self.service(now_ms)

    def clear(self):
        self.so.pump_clear(ctypes.byref(self.P))

    @property
    def tripped(self):
        return self.P.state == PUMP_TRIP
