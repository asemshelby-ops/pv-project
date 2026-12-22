"""Control loop's "decide" step (firmware/libraries/PvDaq/src/pv_ctrl_logic.c), compiled on
the PC, plus text checks of logger.ino where the sketch cannot run here. PROPOSAL pending the
supervisor: everything is OFF by default. Every number fed in is a made-up test input."""
import importlib.util
import pathlib

import pytest

from control import clib
from data.schema import CTRL_MODES, LOGGER_V4_COLUMNS

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKETCH = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")
OFF, MANUAL, AUTO = 0, 1, 2

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


@pytest.fixture(scope="module")
def lib():
    return clib.lib()


def _body(name):
    return SKETCH.split(name)[1].split("\n}\n")[0]


# --- STEP 1: modes ------------------------------------------------------------------------------

def test_mode_names_match_the_schema_and_parse_back(lib):
    assert tuple(lib.ctrl_mode_text(m).decode() for m in range(3)) == CTRL_MODES
    assert lib.ctrl_mode_text(7) == b"?"
    for m, word in enumerate([b"OFF", b"MANUAL", b"AUTO"]):
        assert lib.ctrl_mode_parse(word) == m and lib.ctrl_mode_parse(b"  " + word + b" ") == m
    for bad in (b"", b"AUT", b"AUTOX", b"ON", b"off"):         # the reader passes upper case
        assert lib.ctrl_mode_parse(bad) == -1


@pytest.mark.parametrize("pump,bucket,allowed", [
    (0, 0, {OFF}),                       # the normal logger as flashed: pump off for good
    (1, 0, {OFF, MANUAL, AUTO}),         # logger_pump
    (1, 1, {OFF, MANUAL}),               # logger_bucket: lowered protections, never AUTO
])
def test_which_build_may_run_which_mode(lib, pump, bucket, allowed):
    for m in (OFF, MANUAL, AUTO):
        assert (lib.ctrl_mode_refusal(m, pump, bucket) is None) == (m in allowed)
    assert lib.ctrl_mode_refusal(5, 1, 0) is not None


@pytest.mark.parametrize("saved,pump,bucket,boot", [
    (AUTO, 1, 0, AUTO),                  # a watchdog reset in the field resumes AUTO
    (AUTO, 0, 0, OFF),                   # AUTO saved, then the normal logger flashed
    (AUTO, 1, 1, OFF),                   # AUTO saved, then the bucket build flashed
    (MANUAL, 0, 0, OFF),
    (255, 1, 0, OFF), (-1, 1, 0, OFF),   # NVS empty or damaged
])
def test_the_boot_mode_is_the_saved_one_only_if_this_build_may_run_it(lib, saved, pump, bucket, boot):
    assert lib.ctrl_boot_mode(saved, pump, bucket) == boot


def test_typed_pump_duty_runs_only_in_manual(lib):
    assert [lib.ctrl_manual_pump_allowed(m) for m in (OFF, MANUAL, AUTO)] == [0, 1, 0]


def test_the_default_is_off_and_the_mode_is_kept_in_nvs():
    assert "int ctrl_mode = CTRL_OFF;" in SKETCH
    setup = SKETCH.split("void setup() {")[1]
    assert 'nvs.getUChar("ctrl_mode", CTRL_OFF)' in setup
    assert "ctrl_mode = ctrl_boot_mode(saved, ENABLE_PUMP, BUCKET_TEST);" in setup
    assert 'pvlog_event(&plog, "ctrl_mode", ctext);' in setup         # one event per boot


def test_the_command_saves_logs_and_stops_the_pump_on_a_change():
    cmd = _body("void ctrlCommand(const char *c) {")
    assert 'nvs.putUChar("ctrl_mode", (uint8_t)want)' in cmd
    assert 'pvlog_event(&plog, "ctrl_mode", text);' in cmd
    assert "ctrl_mode_refusal(want, ENABLE_PUMP, BUCKET_TEST)" in cmd
    assert cmd.index("pump.off();") < cmd.index("ctrl_mode = want;")   # stop first
    command = _body("void command(const char *c) {")
    assert 'else if (!strncmp(c, "CTRL", 4)) ctrlCommand(c + 4);' in command
    assert "#if" not in command                                         # read in every build


def test_typed_pump_duty_is_refused_outside_manual():
    cmd = _body("void pumpCommand(const char *c) {")
    assert "if (d > 0.0f && !ctrl_manual_pump_allowed(ctrl_mode)) {" in cmd
    assert cmd.index("ctrl_manual_pump_allowed") < cmd.index("pump.request(d);")


def test_every_row_carries_the_mode_in_its_column():
    spec = importlib.util.spec_from_file_location("logger_sim", ROOT / "firmware/tools/logger_sim.py")
    ls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ls)
    sim = ls.Sim()
    header = sim.header().split(",")
    assert header[-5:] == LOGGER_V4_COLUMNS + ["event_id", "arm", "T_encl", "probe_flag"]
    assert sim.cycle()["ctrl_mode"] == "off"                          # the default
    assert "row.ctrl_mode = ctrl_mode_text(ctrl_mode);" in _body("void sample(uint32_t n) {")


# --- STEP 2: arms and block randomization ---------------------------------------------------------

ARMS = [0, 30, 50, 70, 100]
NO_CAPS = dict(max_events_day=10 ** 6, max_spray_s_day=10 ** 9)   # step 2: balance only


def _run_events(c, n, t0=0, spray_ms=60000, gap_ms=900000, pump_on=True):
    """n alarms, each followed by a whole event (serviced every 100 ms). Returns the events."""
    out, t = [], t0
    for _ in range(n):
        r, ev = c.alarm(t)
        assert r == clib.STARTED
        while True:
            t += 100
            done = c.service(t, pump_on and ev.pct > 0)
            if done:
                out.append(done)
                break
        t += gap_ms
    return out, t


def test_the_pc_copy_of_the_order_is_the_firmware_order(lib):
    from control import design
    for seed in (0, 1, 12345, 2 ** 32 - 1):
        for block in range(40):
            for n in range(2, 9):
                assert clib.block_order(seed, block, n) == design.block_order(seed, block, n)


def test_every_block_is_a_permutation_and_the_orders_are_uniform(lib):
    from collections import Counter
    orders = Counter(tuple(clib.block_order(7, b, 5)) for b in range(6000))
    assert all(sorted(o) == list(range(5)) for o in orders)
    assert len(orders) == 120                                   # every order occurs
    first = Counter(o[0] for o, k in orders.items() for _ in range(k))
    assert all(abs(first[a] / 6000 - 0.2) < 0.03 for a in range(5))


def test_each_block_uses_every_arm_once_and_50_events_are_balanced(lib):
    c = clib.Controller(ARMS, seed=4242, **NO_CAPS)
    events, _ = _run_events(c, 50)
    duties = [e.pct for e in events]
    for b in range(10):
        assert sorted(duties[5 * b:5 * b + 5]) == ARMS          # block b: every arm once
    assert {a: duties.count(a) for a in ARMS} == {a: 10 for a in ARMS}
    assert [e.id for e in events] == list(range(1, 51))
    assert [(e.block, e.pos) for e in events] == [divmod(k, 5) for k in range(50)]
    assert all(e.seed == 4242 and e.end == 1 for e in events)


def test_the_logged_seed_reproduces_the_arm_sequence(lib):
    from control import design
    c = clib.Controller(ARMS, seed=99, **NO_CAPS)
    events, _ = _run_events(c, 12)
    assert [e.pct for e in events] == [d for _, _, d in design.sequence(99, ARMS, 12)]


def test_arm_0_is_an_event_without_the_pump(lib):
    c = clib.Controller(ARMS, seed=3, **NO_CAPS)
    events, _ = _run_events(c, 15)
    zero = [e for e in events if e.pct == 0]
    assert len(zero) == 3 and all(e.sprayed_ms == 0 and e.end == 1 for e in zero)
    assert all(abs(e.sprayed_ms - 60000) <= 100 for e in events if e.pct > 0)


def test_an_event_asks_for_its_duty_and_ends_after_spray_s(lib):
    c = clib.Controller(ARMS, seed=11, spray_s=60)
    r, ev = c.alarm(1000)
    assert r == clib.STARTED and abs(c.C.duty - ev.pct / 100) < 1e-6 and c.C.active
    assert c.service(60999, True) is None                       # 59.999 s: still running
    done = c.service(61000, True)
    assert done.id == ev.id and done.end == 1 and c.C.duty == 0 and not c.C.active


def test_a_second_alarm_during_an_event_is_skipped_and_uses_no_arm(lib):
    c = clib.Controller(ARMS, seed=11)
    _, first = c.alarm(0)
    pos = (c.C.s.block, c.C.s.pos)
    r, ev = c.alarm(20000, score=0.7)
    assert r == clib.SKIPPED and ev.id == 0 and ev.arm == -1 and ev.skip == 1
    assert (c.C.s.block, c.C.s.pos) == pos and c.C.s.next_event_id == 2


def test_nothing_happens_outside_auto(lib):
    c = clib.Controller(ARMS, seed=11)
    for mode in (clib.OFF, clib.MANUAL):
        r, _ = c.alarm(0, mode=mode)
        assert r == clib.IGNORED and not c.C.active and c.C.s.next_event_id == 1


def test_a_reboot_mid_block_keeps_the_balance_and_reports_the_cut_event(lib):
    c = clib.Controller(ARMS, seed=2024, **NO_CAPS)
    events, t = _run_events(c, 7)                               # block 1, position 2 next
    r, cut = c.alarm(t)                                         # event 8 starts ...
    c.service(t + 5000, True)
    blob = c.saved                                              # ... and the board resets
    c2 = clib.Controller.reboot(blob, **NO_CAPS)
    assert c2.C.interrupted == cut.id and c2.C.s.open_event == 0 and not c2.C.active
    r, ev = c2.alarm(t + 30000)                                 # the lockout survived the reset
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == "lockout"
    more, _ = _run_events(c2, 50 - 8, t0=t + 17 * 60000)
    duties = [e.pct for e in events] + [cut.pct] + [e.pct for e in more]
    assert {a: duties.count(a) for a in ARMS} == {a: 10 for a in ARMS}   # nothing repeated
    assert [e.id for e in more] == list(range(9, 51))


def test_the_arm_is_saved_before_the_pump_runs(lib):
    c = clib.Controller(ARMS, seed=5)
    r, ev = c.alarm(0)
    s = clib.Saved.from_buffer_copy(c.saved)                   # NVS right after the start
    assert s.open_event == ev.id and (s.block, s.pos) == (0, 1) and s.next_event_id == 2


def test_arms_are_checked_and_a_new_design_restarts_the_blocks(lib):
    c = clib.Controller(ARMS, seed=5)
    _run_events(c, 3)
    assert c.set_arms([0, 50, 100], 77) == 0
    assert (c.C.s.block, c.C.s.pos, c.C.s.seed) == (0, 0, 77) and c.C.s.next_event_id == 4
    assert c.set_arms([50], 1) == 1 and c.set_arms(list(range(9)), 1) == 1
    assert c.set_arms([0, 101], 1) == 2 and c.set_arms([0, 50, 50], 1) == 3
    c.alarm(10 ** 7)
    assert c.set_arms(ARMS, 1) == 4                             # not while an event runs


def test_auto_is_refused_while_an_arm_is_below_the_pump_minimum(lib):
    low = clib.Controller(ARMS, d_min=0.50)                     # 30 % < the assumed 0.50
    assert lib.ctrl_auto_refusal(low.C) is not None
    assert low.alarm(0)[0] == clib.IGNORED
    assert lib.ctrl_auto_refusal(clib.Controller(ARMS, d_min=0.30).C) is None


def test_a_damaged_or_old_blob_is_not_taken(lib):
    import ctypes
    c = clib.Controller(ARMS, seed=5)
    good = bytearray(c.saved)
    fresh = clib.Controller(None)
    buf = lambda b: ctypes.create_string_buffer(bytes(b), len(b))
    assert lib.ctrl_load(ctypes.byref(fresh.C), buf(good[:-1]), len(good) - 1) == 0
    bad = bytearray(good)
    bad[0] ^= 1                                                 # magic
    assert lib.ctrl_load(ctypes.byref(fresh.C), buf(bad), len(bad)) == 0
    assert lib.ctrl_load(ctypes.byref(fresh.C), buf(good), len(good)) == 1


def test_the_sketch_wires_the_alarm_the_clock_and_the_nvs_blob():
    sample = _body("void sample(uint32_t n) {")
    assert "if (alarm & NASIM_ALARM_NASIM) ctrlAlarm(row, (float)p);" in sample
    alarm = _body("void ctrlAlarm(const pvlog_row_t &row, float score) {")
    assert alarm.index("saveCtrl();") < alarm.index("pump.request(ctrl.duty)")   # NVS first
    assert 'nvs.putBytes("ctrl_state", &ctrl.s, sizeof(ctrl.s))' in SKETCH
    loop = _body("void loop() {")
    assert "ctrlLoop();" in loop
    arms = _body("void armsCommand(const char *c) {")
    assert "if (ctrl_mode == CTRL_AUTO) {" in arms and "esp_random()" in arms
    cmd = _body("void ctrlCommand(const char *c) {")
    assert "if (!why && want == CTRL_AUTO) why = ctrl_auto_refusal(&ctrl);" in cmd
    assert "constexpr uint8_t CTRL_ARMS[] = {0, 30, 50, 70, 100};" in (
        ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text()


# --- STEP 3: gates, lockout, caps, safety, the marker ------------------------------------------------

MIN = 60000


def _one_event(c, t, **alarm):
    r, ev = c.alarm(t, **alarm)
    assert r == clib.STARTED, clib.SKIP[ev.skip]
    while True:
        t += 100
        done = c.service(t, ev.pct > 0)
        if done:
            return done, t


def test_lockout_ignores_alarms_after_an_event_and_lets_one_through_after_it(lib):
    c = clib.Controller(ARMS, seed=1)
    ev, t_end = _one_event(c, 0)
    for t in (t_end + 1 * MIN, t_end + 10 * MIN, 15 * MIN):      # the re-heat: ignored
        r, s = c.alarm(t)
        assert r == clib.SKIPPED and clib.SKIP[s.skip] == "lockout" and s.id == 0
    assert c.C.s.next_event_id == 2 and (c.C.s.block, c.C.s.pos) == (0, 1)   # no arm used
    r, _ = c.alarm(60 * 1000 + 15 * MIN)                        # planned spray end + 15 min
    assert r == clib.STARTED


def test_arm_0_starts_a_lockout_and_counts_in_the_caps_like_every_arm(lib):
    c = _first_arm_zero(lib)
    ev, t = _one_event(c, 0)
    assert ev.pct == 0 and c.C.s.events_day == 1 and c.C.s.spray_ms_day == 0
    r, s = c.alarm(t + MIN)
    assert r == clib.SKIPPED and clib.SKIP[s.skip] == "lockout"


def ctypes_ref(c):
    import ctypes
    return ctypes.byref(c.C)


def _first_arm_zero(lib, **cfg):
    """A two-arm design {0, 50} whose first event gets arm 0 (the seed is searched)."""
    seed = 1
    while clib.block_order(seed, 0, 2)[0] != 0:
        seed += 1
    c = clib.Controller([0, 50], seed=seed, **cfg)
    assert c.arms()[lib.ctrl_next_arm(ctypes_ref(c))] == 0
    return c


@pytest.mark.parametrize("change,reason", [
    (dict(g=399.0), "g_low"), (dict(g=float("nan")), "g_low"),
    (dict(bat_v=12.1), "bat_low"), (dict(bat_v=float("nan")), "bat_low"),
    (dict(pump_fault=True), "pump_fault"), (dict(flow_ok=False), "flow"),
    (dict(unix_s=0), "no_time"),
])
def test_each_gate_skips_the_alarm_and_uses_no_arm(lib, change, reason):
    c = clib.Controller(ARMS, seed=1)
    r, ev = c.alarm(0, **change)
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == reason
    assert c.C.s.next_event_id == 1 and (c.C.s.block, c.C.s.pos) == (0, 0) and c.C.duty == 0
    assert c.alarm(10000)[0] == clib.STARTED                    # all gates hold again


def test_the_gates_do_not_look_at_the_arm(lib):
    """The same alarm conditions give the same decision whichever arm is next."""
    for seed in range(20):
        c = clib.Controller(ARMS, seed=seed)
        r, ev = c.alarm(0, g=399.0)
        assert r == clib.SKIPPED and ev.arm == -1


def test_daily_event_cap(lib):
    c = clib.Controller(ARMS, seed=1, max_events_day=3, max_spray_s_day=10 ** 6, lockout_min=0)
    t, got = 0, []
    for _ in range(5):
        r, ev = c.alarm(t)
        if r == clib.STARTED:
            _, t = _one_event_after(c, t, ev)
        got.append(clib.SKIP[ev.skip] if r == clib.SKIPPED else "started")
        t += MIN
    assert got == ["started"] * 3 + ["cap_events"] * 2
    assert c.alarm(24 * 3600 * 1000)[0] == clib.STARTED         # the next UTC day


def _one_event_after(c, t, ev):
    while True:
        t += 100
        done = c.service(t, ev.pct > 0)
        if done:
            return done, t


def test_daily_spray_cap_counts_what_ran_and_blocks_before_the_arm_is_known(lib):
    c = clib.Controller([50, 100], seed=1, max_spray_s_day=150, lockout_min=0)
    t = 0
    for _ in range(2):                                          # 2 x 60 s = 120 s sprayed
        ev, t = _one_event(c, t)
        t += MIN
    assert abs(c.C.s.spray_ms_day - 120000) <= 200
    r, ev = c.alarm(t)                                          # 120 + 60 > 150
    assert r == clib.SKIPPED and clib.SKIP[ev.skip] == "cap_spray"


def test_a_pump_trip_ends_the_event_and_blocks_the_next(lib):
    c = clib.Controller([50, 100], seed=1, lockout_min=0)
    r, ev = c.alarm(0)
    c.service(5000, True)
    done = c.service(5100, False, pump_fault=True)              # the protection tripped
    assert clib.END[done.end] == "pump_fault" and c.C.duty == 0 and not c.C.active
    assert abs(done.sprayed_ms - 5000) <= 100
    r, s = c.alarm(10 * MIN, pump_fault=True)
    assert r == clib.SKIPPED and clib.SKIP[s.skip] == "pump_fault"


def test_no_flow_ends_the_event_and_latches_until_pump_reset(lib):
    c = clib.Controller([50, 100], seed=1, lockout_min=0)
    c.alarm(0, flow_pulses=500)
    t, done = 0, None
    while done is None:
        t += 100
        done = c.service(t, True, flow_pulses=500)              # no pulse arrives
    assert clib.END[done.end] == "no_flow" and abs(t - 15000) <= 100 and c.C.flow_fault
    r, s = c.alarm(10 * MIN)
    assert r == clib.SKIPPED and clib.SKIP[s.skip] == "flow"
    c.clear_fault()                                             # PUMP RESET
    assert c.alarm(11 * MIN)[0] == clib.STARTED


def test_water_that_runs_out_later_in_the_event_is_a_no_flow_stop_too(lib):
    c = clib.Controller([50, 100], seed=1, lockout_min=0)
    c.alarm(0, flow_pulses=500)
    t, pulses, done = 0, 500, None
    while done is None:
        t += 100
        if t <= 20000 or t == 30000:                            # one drop at 30 s starts the 15 s again
            pulses += 3
        done = c.service(t, True, flow_pulses=pulses)
    assert clib.END[done.end] == "no_flow" and t == 45000 and c.C.flow_fault


def test_a_no_flow_stop_from_before_a_reset_still_blocks(lib):
    import ctypes
    c = clib.Controller([50, 100], seed=1, lockout_min=0)
    lib.ctrl_restore_fault(ctypes.byref(c.C), 1)
    r, s = c.alarm(0)
    assert r == clib.SKIPPED and clib.SKIP[s.skip] == "flow"
    c.clear_fault()                                             # PUMP RESET
    assert c.alarm(MIN)[0] == clib.STARTED
    lib.ctrl_restore_fault(ctypes.byref(c.C), 0)
    assert not c.C.flow_fault


def test_arm_0_needs_no_flow_and_is_not_stopped_by_it(lib):
    c = _first_arm_zero(lib)
    c.alarm(0, flow_pulses=7)
    t, done = 0, None
    while done is None:
        t += 100
        done = c.service(t, False, flow_pulses=7)
    assert clib.END[done.end] == "done" and done.pct == 0 and not c.C.flow_fault


def test_auto_needs_the_flow_sensor(lib):
    assert lib.ctrl_auto_refusal(clib.Controller(ARMS, has_flow=0).C) is not None


def test_the_marker_tags_the_next_alarm_only_and_expires(lib):
    c = clib.Controller(ARMS, seed=1, lockout_min=0)
    c.mark(0)
    r, ev = c.alarm(10 * MIN)
    assert r == clib.STARTED and ev.controlled == 1
    _, t = _one_event_after(c, 10 * MIN, ev)
    r, ev = c.alarm(t + MIN)
    assert ev.controlled == 0                                   # one alarm per press
    c.mark(t + 2 * MIN)
    r, ev = c.alarm(t + 2 * MIN + 31 * MIN)                     # > CTRL_MARK_VALID_MIN later
    assert ev.controlled == 0
    c2 = clib.Controller(ARMS, seed=1)
    c2.mark(0)
    r, ev = c2.alarm(MIN, g=100.0)                              # a skipped alarm keeps the tag
    assert r == clib.SKIPPED and ev.controlled == 1
    assert c2.alarm(2 * MIN)[1].controlled == 0                 # and uses it up


def test_the_sketch_feeds_the_gates_and_never_clears_a_pump_trip():
    alarm = _body("void ctrlAlarm(const pvlog_row_t &row, float score) {")
    for field in ("in.g = row.g;", "in.bat_v = row.bat_v;", "in.unix_s = row.unix_s;",
                  "in.pump_fault = ENABLE_PUMP ? pumpFault() : 1;", "in.flow_ok = HAS_FLOW && flow.ok();"):
        assert field in alarm
    loop = _body("void ctrlLoop() {")
    assert "t.pump_fault = pump.P.state == PUMP_TRIP;" in loop and "clear" not in loop
    assert SKETCH.count("pump.clear();") == 1                   # PUMP RESET only, by a person
    reset = _body("void pumpCommand(const char *c) {")
    assert "ctrl_clear_fault(&ctrl);" in reset
    loopfn = _body("void loop() {")
    assert loopfn.index("pumpLoop();") < loopfn.index("ctrlLoop();")   # protection first
    marker = _body("void logMarker() {")
    assert "if (ctrl_mode == CTRL_AUTO) {" in marker and "ctrl_mark(&ctrl, ms);" in marker
    config = (ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text()
    for line in ("CTRL_LOCKOUT_MIN = 15;", "CTRL_G_MIN = 400.0f;", "CTRL_BAT_MIN_V = 12.2f;",
                 "CTRL_MAX_EVENTS_DAY = 12;", "CTRL_MAX_SPRAY_S_DAY = 900;"):
        assert line in config


# --- STEP 4: event_id / arm on every row, the events file ---------------------------------------------

def _sim():
    spec = importlib.util.spec_from_file_location("logger_sim", ROOT / "firmware/tools/logger_sim.py")
    ls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ls)
    return ls


def test_rows_carry_event_id_and_arm_only_during_an_event():
    from data.schema import LOGGER_CSV_VERSION, LOGGER_V5_COLUMNS
    assert LOGGER_CSV_VERSION == 7 and LOGGER_V5_COLUMNS == ["event_id", "arm"]
    ls = _sim()
    sim = ls.Sim()
    assert sim.header().split(",")[-4:-2] == LOGGER_V5_COLUMNS
    row = sim.cycle()
    assert row["event_id"] == "" and row["arm"] == ""                 # outside an event
    sample = _body("void sample(uint32_t n) {")
    assert "row.event_id = ctrl.active ? ctrl.ev.id : 0;" in sample
    assert "row.arm = ctrl.active ? ctrl.ev.arm : -1;" in sample
    assert sample.index("ctrlAlarm(row, (float)p)") < sample.index("row.event_id =")   # trigger row


def test_the_events_file_header_is_the_schema():
    from data.schema import CTRL_END_CODES, CTRL_EVENTS_COLUMNS, CTRL_SKIP_CODES
    assert clib.events_header().split(",") == CTRL_EVENTS_COLUMNS
    assert tuple(clib.END[k] for k in range(1, 8)) == CTRL_END_CODES
    assert tuple(clib.SKIP[k] for k in range(1, 12)) == CTRL_SKIP_CODES
    so = clib.lib()
    assert [so.ctrl_end_text(k).decode() for k in range(1, 8)] == list(CTRL_END_CODES)
    assert [so.ctrl_skip_text(k).decode() for k in range(1, 12)] == list(CTRL_SKIP_CODES)


def test_a_finished_event_line_has_every_figure(lib):
    from data.schema import CTRL_EVENTS_COLUMNS
    c = clib.Controller([50, 100], seed=1, lockout_min=0)
    c.mark(0)
    r, ev = c.alarm(1000, score=0.875, g=812.0, bat_v=12.71, flow_pulses=1000)
    t, done = 1000, None
    while done is None:
        t += 100
        done = c.service(t, True, flow_pulses=1000 + (t - 1000) // 50, pump_w=6.0)
    line = clib.event_line(done, "2026-11-25,09:00:01", "controller", pulses_per_l=5000.0)
    f = dict(zip(CTRL_EVENTS_COLUMNS, line.split(",")))
    assert f["event_id"] == "1" and f["date"] == "2026-11-25" and f["time"] == "09:00:01"
    assert f["origin"] == "controlled" and f["duty_pct"] in ("50", "100") and f["block"] == "0"
    assert f["score"] == "0.8750" and f["G"] == "812" and f["bat_V"] == "12.710"
    assert f["load_mode"] == "controller" and f["sprayed_s"] == "60.0"
    assert f["flow_pulses"] == "1200" and f["litres"] == "0.240"     # 1200 / 5000
    assert abs(float(f["pump_Wh"]) - 6.0 * 60 / 3600) < 0.001        # 6 W x 60 s = 0.1 Wh
    assert f["end"] == "done" and f["skip"] == "" and f["seed"] == "1"


def test_litres_stay_empty_until_the_flow_sensor_is_calibrated(lib):
    from data.schema import CTRL_EVENTS_COLUMNS
    c = clib.Controller([50, 100], seed=1)
    c.alarm(0)
    done = c.service(60000, True)
    f = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(done, pulses_per_l=0.0).split(",")))
    assert f["litres"] == "" and f["flow_pulses"] != ""


def test_a_skipped_alarm_line_has_no_event_and_names_the_gate(lib):
    from data.schema import CTRL_EVENTS_COLUMNS
    c = clib.Controller(ARMS, seed=1)
    r, ev = c.alarm(0, g=250.0, score=0.66)
    f = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(ev, "2026-11-25,08:00:00").split(",")))
    assert r == clib.SKIPPED and f["event_id"] == "" and f["arm"] == "" and f["duty_pct"] == ""
    assert f["skip"] == "g_low" and f["end"] == "" and f["G"] == "250" and f["score"] == "0.6600"
    assert f["sprayed_s"] == "" and f["pump_Wh"] == ""


def test_an_event_cut_by_a_reboot_gets_its_line_at_the_next_boot(lib):
    from data.schema import CTRL_EVENTS_COLUMNS
    c = clib.Controller(ARMS, seed=8)
    r, ev = c.alarm(0, score=0.9, g=900.0)
    c.service(20000, ev.pct > 0)
    c2 = clib.Controller.reboot(c.saved)
    cut = c2.C.cut
    f = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(cut, "2026-11-25,06:00:00").split(",")))
    assert f["event_id"] == str(ev.id) and f["duty_pct"] == str(ev.pct) and f["end"] == "reboot"
    assert f["G"] == "900" and f["sprayed_s"] == "" and f["pump_Wh"] == ""   # not known


def test_arm_0_line_has_zero_spray_and_zero_energy(lib):
    from data.schema import CTRL_EVENTS_COLUMNS
    c = _first_arm_zero(lib)
    c.alarm(0)
    done = c.service(60000, False)
    f = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(done).split(",")))
    assert f["duty_pct"] == "0" and f["sprayed_s"] == "0.0" and f["pump_Wh"] == "0.0000"


def test_the_events_file_goes_through_the_store_like_the_rows():
    line = _body("void ctrlEventsLine(const ctrl_event_t &e) {")
    assert "pvstore_put(&store, &SIO, PVK_CTRL, CTRL_EVENTS_PATH, line, 0);" in line
    setup = SKETCH.split("void setup() {")[1]
    assert "pvstore_set_header(&store, PVK_CTRL, ctrl_events_header());" in setup
    assert setup.index("pvstore_begin(&store, &SIO);") < setup.index("ctrlEventsLine(ctrl.cut);")
    assert "ctrlEventsLine(e);" in _body("void ctrlEndEvent(const ctrl_event_t &e) {")
    assert "ctrlEventsLine(e);" in _body("void ctrlAlarm(const pvlog_row_t &row, float score) {")


def test_a_ctrl_line_waits_in_the_ring_while_the_card_is_out():
    """The store's fourth kind: /ctrl_events.csv gets its header once and keeps order."""
    import ctypes
    ls = _sim()
    rig = ls.Rig()
    sim = ls.Sim(rig)
    so = sim.so
    so.pvstore_set_header.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
    hdr = ctypes.c_char_p(clib.events_header().encode())       # kept alive: not copied
    so.pvstore_set_header(sim.S, 3, hdr)
    put = lambda text: so.pvstore_put(sim.S, ctypes.byref(sim.sio), 3, b"/ctrl_events.csv",
                                      text.encode(), 0)
    sim.cycle()
    assert put("1,line one") == 1                              # straight to the card
    rig.card_in = False
    sim.cycle()
    assert put("2,line two") == 3                              # into the ring
    rig.card_in = True
    sim.cycle()
    sim.cycle()
    assert sim.files["/ctrl_events.csv"] == [clib.events_header(), "1,line one", "2,line two"]
