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


def test_every_row_carries_the_mode_in_the_last_column():
    spec = importlib.util.spec_from_file_location("logger_sim", ROOT / "firmware/tools/logger_sim.py")
    ls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ls)
    sim = ls.Sim()
    header = sim.header().split(",")
    assert header[-len(LOGGER_V4_COLUMNS):] == LOGGER_V4_COLUMNS
    assert sim.cycle()["ctrl_mode"] == "off"                          # the default
    assert "row.ctrl_mode = ctrl_mode_text(ctrl_mode);" in _body("void sample(uint32_t n) {")


# --- STEP 2: arms and block randomization ---------------------------------------------------------

ARMS = [0, 30, 50, 70, 100]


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
    c = clib.Controller(ARMS, seed=4242)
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
    c = clib.Controller(ARMS, seed=99)
    events, _ = _run_events(c, 12)
    assert [e.pct for e in events] == [d for _, _, d in design.sequence(99, ARMS, 12)]


def test_arm_0_is_an_event_without_the_pump(lib):
    c = clib.Controller(ARMS, seed=3)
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
    c = clib.Controller(ARMS, seed=2024)
    events, t = _run_events(c, 7)                               # block 1, position 2 next
    r, cut = c.alarm(t)                                         # event 8 starts ...
    c.service(t + 5000, True)
    blob = c.saved                                              # ... and the board resets
    c2 = clib.Controller.reboot(blob)
    assert c2.C.interrupted == cut.id and c2.C.s.open_event == 0 and not c2.C.active
    more, _ = _run_events(c2, 50 - 8, t0=t + 30000)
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
    assert "if (alarm & NASIM_ALARM_NASIM) ctrlAlarm((float)p);" in sample
    alarm = _body("void ctrlAlarm(float score) {")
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
