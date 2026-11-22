"""LOAD C | LOAD R (decision 2026-11-21): the module feeds the PWM charge controller (daily)
or a fixed ~3 ohm resistor. Since MAIN 2026-11-22 the daily mode is the only one; LOAD R is
kept in the firmware but unused. The sketch cannot run on the PC, so these are
text checks of logger.ino: where the mode comes from, where it is kept, where it is written."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKETCH = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8").replace("\r\n", "\n")


def test_every_row_carries_the_mode_in_the_load_mode_column():
    assert 'const char *loadModeText(char m) { return m == \'R\' ? "resistor" : "controller"; }' in SKETCH
    sample = SKETCH.split("void sample(uint32_t n) {")[1].split("\n}\n")[0]
    assert "row.load_mode = loadModeText(load_mode);" in sample


def test_the_mode_is_kept_in_nvs_and_defaults_to_the_controller():
    assert "char load_mode = 'C';" in SKETCH
    setup = SKETCH.split("void setup() {")[1]
    assert 'nvs.begin("pvdaq", false)' in setup and 'nvs.getChar("load_mode", \'C\')' in setup
    assert "load_mode = (m == 'R') ? 'R' : 'C';" in setup           # anything else = controller
    assert 'nvs.putChar("load_mode", want)' in SKETCH


def test_the_command_logs_an_event_and_is_read_in_every_build():
    cmd = SKETCH.split("void loadCommand(const char *c) {")[1].split("\n}\n")[0]
    assert 'pvlog_event(&plog, "load_mode", text);' in cmd
    assert "(!strcmp(c, \"C\")) ? 'C' : (!strcmp(c, \"R\")) ? 'R' : 0" in cmd
    command = SKETCH.split("void command(const char *c) {")[1].split("\n}\n")[0]
    assert 'else if (!strncmp(c, "LOAD", 4)) loadCommand(c + 4);' in command
    assert "#if" not in command                                      # no build switch around it


def test_r_is_marked_unused_and_c_stays_the_default():
    """MAIN 2026-11-22: the resistor test mode is dropped; the command stays, R is unused."""
    assert "char load_mode = 'C';" in SKETCH
    cmd = SKETCH.split("void loadCommand(const char *c) {")[1].split("\n}\n")[0]
    assert "LOAD R = resistor, unused" in cmd and "LOAD R (fixed resistor, unused)" in cmd
