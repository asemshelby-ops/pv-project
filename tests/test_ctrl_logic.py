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
