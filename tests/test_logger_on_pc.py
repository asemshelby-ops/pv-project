"""The real logger program (firmware/logger/logger.ino with firmware/libraries/PvDaq/src) run on the
PC on the fake board of firmware/tools/pc_board: a stop of the pump must survive every reset, and
nothing but a person's PUMP RESET may clear it. The currents, the flow and the alarms are made-up
test inputs. Passing here is not "runs on the board" (BRINGUP section 11 has the bench check)."""
import concurrent.futures
import datetime
import os
import random
import re

import pytest

from data.schema import STATUS_BITS
from firmware.tools import pc_board

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

PUMP = ("-DENABLE_PUMP=1", "-DHAS_FLOW=1")
BUILDS = {"pump": PUMP, "default": (), "bucket": ("-DBUCKET_TEST=1",),
          "float": (*PUMP, "-DHAS_FLOAT=1", "-DENABLE_WASHOUT=1", "-DENABLE_BLOCKS=1")}
T0 = 1797670800                                    # 2026-12-19 09:00 UTC
SIX = T0 + 21 * 3600                               # 06:00 UTC next day: the daily self-test
AUTO = ("run 1000", "type PUMP RESET", "type ARMS 50 100", "type CTRL AUTO", "run 2000")
SPRAY = ("set alarm 1", "run 70000")               # one NASIM alarm, and time for a 60 s spray
FAULTS = {"over-current": "set amps 2.5", "dry run": "set amps 0.05",
          "current sensor not readable": "set ina_ok 0"}
HEALTHY = ("set amps -1", "set ina_ok 1", "set water 1")
STOPPED = "still stopped after the reset: "


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    folder = tmp_path_factory.mktemp("logger")
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        jobs = {name: pool.submit(pc_board.build, folder / name, *d) for name, d in BUILDS.items()}
    return {name: job.result() for name, job in jobs.items()}


@pytest.fixture
def boot(exe, tmp_path):
    """boot("pump", command, ...): one power-on. The next one is 20 minutes after its end (the
    lockout after a spray is 15), with the same flash and card."""
    now = T0

    def power_on(build, *commands):
        nonlocal now
        log = pc_board.Board(exe[build], tmp_path).power_on(f"set utc0 {now}", *commands)
        now += log[-1][0] // 1000 + 1200
        return log
    return power_on


def starts(log):
    return len(log.board("pump on"))


# ---- a stop survives a reset -------------------------------------------------------------------------
@pytest.mark.parametrize("reset", [1, 6, 9], ids=["power cut", "watchdog", "brown-out"])
@pytest.mark.parametrize("trip", FAULTS)
def test_a_trip_survives_resets_until_pump_reset(boot, trip, reset):
    log = boot("pump", *AUTO, "set alarm 1", "run 13000", FAULTS[trip], "run 30000")
    assert starts(log) == 1 and log.said(f"TRIP: {trip}") and log.board("latched trip")
    for _ in range(2):                                       # the second reset finds it too
        log = boot("pump", f"set reset_reason {reset}", "run 1000", *SPRAY, "run 1200000", *SPRAY)
        assert starts(log) == 0 and log.said("ctrl mode: auto")
        assert log.said(f"PUMP_FAULT,{STOPPED}{trip}; off until PUMP RESET")
        assert len(log.said("alarm skipped (natural): pump_fault")) == 2              # both alarms were skipped for it
    log = boot("pump", "type PUMP RESET", "run 1000", *SPRAY)
    assert starts(log) == 1 and not log.said("TRIP")
    log = boot("pump", *SPRAY)                               # and PUMP RESET survives a reset as well
    assert starts(log) == 1 and not log.said(STOPPED)


@pytest.mark.parametrize("trip", ["over-current", None])
def test_a_reset_at_any_moment_of_a_spray_is_a_stop(exe, tmp_path, trip):
    """Also just before and after a trip, and when a blocked pump pulls the supply down at once."""
    day = (f"set utc0 {T0}", *AUTO, "set alarm 1", "run 13000", *([FAULTS[trip]] if trip else []), "run 70000")
    whole = pc_board.Board(exe["pump"], tmp_path / "whole").power_on(*day)
    on, off = whole.board("pump on")[0], whole.board("pump off")[0]
    moments = [on, on + 1, on + 20, (on + off) // 2, off - 3, off - 1]
    for ms in moments + ([off, off + 1, off + 2, off + 4, off + 60] if trip else []):
        b = pc_board.Board(exe["pump"], tmp_path / str(ms))
        assert starts(b.power_on(f"lose {ms + 1}", *day)) == 1
        log = b.power_on(f"set utc0 {T0 + 1800}", *SPRAY)
        assert starts(log) == 0 and log.said("reset while the pump ran" if ms < off else STOPPED)
        assert starts(b.power_on(f"set utc0 {T0 + 3600}", "type PUMP RESET", *SPRAY)) == 1
    log = pc_board.Board(exe["pump"], tmp_path / "whole").power_on(f"set utc0 {T0 + 1800}", *SPRAY)
    assert starts(log) == (0 if trip else 1)                 # a spray that ended in peace is not a stop


def test_a_power_cut_while_the_board_starts_does_not_lose_the_trip(exe, tmp_path):
    """Every moment of the start: the record in flash is the trip, before and after setup() renews it."""
    b = pc_board.Board(exe["pump"], tmp_path)
    b.power_on(f"set utc0 {T0}", *AUTO, "set alarm 1", "run 13000", "set amps 2.5", "run 3000")
    for ms in range(300, 400, 4):                            # setup() ends at about 360
        assert b.power_on(f"set utc0 {T0 + 1200}", f"lose {ms}", "run 1000")[-1][2] == "power lost"
        record = int.from_bytes(b.nvs("pump_latch"), "little")
        assert record & 0xF == 1, f"power lost at {ms} ms: {record:#x}"
    assert starts(b.power_on(f"set utc0 {T0 + 1200}", *SPRAY)) == 0


@pytest.mark.parametrize("reset", [False, True])
def test_a_no_flow_stop_holds_back_everything(boot, reset):
    """The daily self-test (06:00 UTC, AUTO) and a typed PUMP used to run the pump although the stop
    waits for PUMP RESET."""
    before_six = f"set utc0 {SIX - 600}"
    by_hand = ("type CTRL MANUAL", "type PUMP 60", "run 5000")
    log = boot("pump", before_six, *AUTO, "set water 0", "set alarm 1", "run 30000",
               *(() if reset else ("run 1200000", *by_hand)))
    assert starts(log) == 1 and log.said("end: no_flow") and log.board("latched no-flow")
    if reset:
        log = boot("pump", before_six, "run 1200000", *SPRAY, *by_hand)
        assert starts(log) == 0 and log.said(STOPPED + "no-flow stop; off until PUMP RESET")
    assert log.said("refused, stopped: no-flow stop")
    log = boot("pump", before_six, "set water 1", "type PUMP RESET", "type CTRL AUTO", "run 1200000")
    assert starts(log) == 1 and log.said("daily self-test started")    # with the stop cleared it runs


def test_a_self_test_fault_survives_a_reset(boot):
    log = boot("pump", f"set utc0 {SIX - 600}", *AUTO, "set water 0", "run 1200000")
    assert starts(log) == 1 and log.said("selftest CLOG") and log.board("latched self-test")
    log = boot("pump", f"set utc0 {SIX + 3600}", "set water 1", *SPRAY, "type CTRL MANUAL", "type PUMP 60", "run 2000")
    assert starts(log) == 0 and log.said(STOPPED + "self-test fault")


@pytest.mark.parametrize("card", [("set sd_ok 0", "set sd_mount_ms 300"), ("set sd_ok 0", "set sd_mount_ms 2000"),
                                  ("set sd_ok 0", "set sd_mount_ms 8000"), ("set sd_ms 1000",), ("set sd_ms 2500",)],
                         ids=["out", "out, slow", "out, until the next row", "slow", "very slow"])
def test_a_slow_or_missing_card_does_not_disturb_the_self_test(exe, tmp_path, card):
    """The pump runs its 2 s and passes, at whatever row the test starts (every sixth one finds the RTC edge)."""
    def run(row):
        log = pc_board.Board(exe["pump"], tmp_path / str(row)).power_on(
            f"set utc0 {SIX - 300 - 10 * row}", *AUTO, *card, "run 420000")
        return log.board("pump on"), log.board("pump off"), log.said("med_I=")
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for on, off, result in pool.map(run, range(7)):
            assert len(on) == len(off) == 1 and 1900 < off[0] - on[0] < 2100, (on, off, result)
            assert result and all("PASS" in t for t in result), result


@pytest.mark.parametrize("ms", [0, 500, 1500])
def test_a_marker_during_the_self_test_waits_for_its_end(boot, tmp_path, ms):
    log = boot("pump", f"set utc0 {SIX - 300}", *AUTO, "run 420000")
    start = log.board("pump on")[0]
    for f in (tmp_path / "nvs").iterdir():
        f.unlink()                                                       # the same morning again
    log = boot("pump", f"set utc0 {SIX - 300}", *AUTO, "set sd_ms 2500", f"at {start + ms - log[0][0] - 3000} button 1",
               f"at {start + ms - 2900} button 0", "run 420000")
    on, off = log.board("pump on"), log.board("pump off")
    assert len(on) == len(off) == 1 and 1900 < off[0] - on[0] < 2100, (on, off)
    assert "PASS" in log.said("med_I=")[0] and len(log.said("# marker")) == 1


def test_roms_typed_just_before_the_self_test_waits(boot):
    log = boot("pump", f"set utc0 {SIX - 300}", *AUTO, "run 297900", "type ROMS", "run 60000")
    on, off = log.board("pump on"), log.board("pump off")
    assert log.said("# roms: refused") and 1900 < off[0] - on[0] < 2100, (on, off)


def test_water_that_runs_out_during_a_spray_stops_the_pump(boot):
    log = boot("pump", *AUTO, "set alarm 1", "run 20000", "set water 0", "run 60000")
    on, off = log.board("pump on")[0], log.board("pump off")[0]
    empty = log.board("set water 0")[0]
    assert on < empty and 14500 < off - empty < 15500 and log.said("end: no_flow")


def test_a_low_tank_stops_a_run_that_was_asked_for_just_before(boot):
    """The float switch counts as low after 2 s; at that moment the PUMP line is being written."""
    for ms in range(1700, 2060, 30):
        log = boot("float", "set sd_ms 150", "run 1000", "type PUMP RESET", "type CTRL MANUAL", "run 3000",
                   "set float_pin 1", f"run {ms}", "type PUMP 60", "run 20000")
        on, off = log.board("pump on"), log.board("pump off")
        assert len(on) == len(off) and all(b - a < 1000 for a, b in zip(on, off)), ms


@pytest.mark.parametrize("typed", ["PUMP OFF ", "  pump off", "\tPump  off\t ", "PUMP\tOFF\r", "PUMP OFF" + 60 * " "],
                         ids=["behind", "before", "tabs", "tab between", "many"])
def test_blanks_around_pump_off_do_not_keep_the_pump_running(boot, typed):
    log = boot("pump", "run 1000", "type PUMP RESET", "type CTRL MANUAL", "run 1000", "type PUMP 60", "run 5000",
               f"type {typed}", "run 5000")
    on, off = log.board("pump on"), log.board("pump off")
    assert len(on) == len(off) == 1 and 4900 < off[0] - on[0] < 5100, log.said("commands:")


@pytest.mark.parametrize("card_ms", [5, 18, 21, 24, 27, 30, 34, 100, 400, 2000])
def test_a_slow_card_neither_delays_an_over_current_trip_nor_hides_it(boot, card_ms):
    log = boot("pump", *AUTO, f"set sd_ms {card_ms}", FAULTS["over-current"], "set alarm 1", "run 60000")
    on, off = log.board("pump on"), log.board("pump off")
    assert len(on) == len(off) == 1 and off[0] - on[0] < 150        # three readings of 35 ms
    assert log.said("TRIP: over-current") and log.said("end: pump_fault")


WIRES = "; minus: the two current wires of the pump's sensor are swapped"


@pytest.mark.parametrize("amps, trip, ms", [(2.5, "over-current", 150), (-1, "dry run", 13500)],
                         ids=["blocked", "healthy"])
def test_swapped_sensor_wires_stop_the_pump_and_are_named(boot, tmp_path, amps, trip, ms):
    log = boot("pump", "set amps_sign -1", *AUTO, f"set amps {amps}", "set alarm 1", "run 60000")
    on, off = log.board("pump on"), log.board("pump off")
    assert len(on) == len(off) == 1 and off[0] - on[0] < ms
    text = log.said("# pump: ")
    assert [t for t in text if f"TRIP: {trip} (last I -" in t and t.endswith(WIRES)], text
    assert WIRES + "\n" in (tmp_path / "sd/pump_log.csv").read_text().replace("\r", "")
    assert not boot("pump", "type PUMP RESET", "set amps 0.05", *AUTO, *SPRAY).said(WIRES)


@pytest.mark.parametrize("card_ms", [5, 24, 100])
def test_a_trip_while_the_start_is_being_logged_is_reported(boot, card_ms):
    for ms in range(0, 400, 20):
        log = boot("pump", "run 1000", "type PUMP RESET", "type CTRL MANUAL", f"set sd_ms {card_ms}", "run 2000",
                   "type PUMP 60", f"at {ms} amps 2.5", "run 5000", "type PUMP RESET", "run 1000")
        assert starts(log) == 1 and len(log.said("TRIP: over-current")) == 1, ms


# ---- nobody knows what was before the reset, or the flash fails ------------------------------------------
@pytest.mark.parametrize("record", [None, b"", b"\0\0\0\0", b"\xff\xff\xff\xff", b"\x06\0LP", b"LP"])
def test_without_a_readable_record_the_pump_waits_for_a_person(boot, tmp_path, record):
    """None = the first start of a pump build: one PUMP RESET, whatever mode is saved."""
    boot("pump", *AUTO)
    if record is None:
        (tmp_path / "nvs/pump_latch").unlink()
    else:
        (tmp_path / "nvs/pump_latch").write_bytes(record)
    log = boot("pump", *SPRAY)
    assert starts(log) == 0 and log.said(STOPPED + "no record from before the reset")
    assert starts(boot("pump", *SPRAY)) == 0
    assert starts(boot("pump", "type PUMP RESET", "run 1000", *SPRAY)) == 1


def test_a_new_board_needs_one_pump_reset(boot):
    by_hand = ("type CTRL MANUAL", "type PUMP 60", "run 5000")
    log = boot("pump", "run 1000", *by_hand, "type PUMP RESET", *by_hand)
    assert log.said("refused, stopped: no record from before the reset") and starts(log) == 1


def test_a_flash_store_that_takes_no_writes_keeps_the_pump_off(boot):
    assert starts(boot("pump", *AUTO, *SPRAY)) == 1
    by_hand = ("type CTRL MANUAL", "type PUMP RESET", "type PUMP 60", "run 2000")
    for broken in ("set nvs_write_ok 0", "set nvs_write_ok -1", "set nvs_ok 0"):
        log = boot("pump", broken, *AUTO, *SPRAY, *by_hand)
        assert starts(log) == 0 and log.said(STOPPED + "no record from before the reset")
        assert log.said("refused, the flash (NVS) takes no writes")
    assert starts(boot("pump", *SPRAY)) == 1                 # the flash works again: as before


@pytest.mark.parametrize("stop", ["set amps 2.5", "set water 0"])
def test_a_stop_that_could_not_be_saved_is_not_forgotten(boot, stop):
    """The flash fails during the spray and works again after the reset."""
    log = boot("pump", *AUTO, "set alarm 1", "run 13000", "set nvs_write_ok 0", stop, "run 60000",
               "type CTRL OFF", "run 1200000")
    assert starts(log) == 1 and log.said("NVS takes no writes")
    log = boot("pump", *SPRAY)
    assert starts(log) == 0 and log.said(STOPPED + "reset while the pump ran")


def test_a_self_test_fault_that_could_not_be_saved_is_not_forgotten(exe, tmp_path):
    day = (f"set utc0 {SIX - 600}", *AUTO, "set water 0")
    at = pc_board.Board(exe["pump"], tmp_path / "at").power_on(*day, "run 1200000").board("pump on")[0]
    b = pc_board.Board(exe["pump"], tmp_path / "b")
    log = b.power_on(*day, f"run {at + 500 - 3000}", "set nvs_write_ok 0", "run 60000")
    assert starts(log) == 1 and log.said("selftest CLOG")
    log = b.power_on(f"set utc0 {SIX + 3600}", *SPRAY)
    assert starts(log) == 0 and log.said(STOPPED + "reset while the pump ran")


def test_nothing_starts_until_the_flash_takes_writes_again(boot):
    log = boot("pump", *AUTO, "set alarm 1", "run 13000", "set nvs_write_ok 0", "set amps 2.5", "run 30000",
               "set amps -1", "type PUMP RESET", "run 1000", *SPRAY, "run 1200000", *SPRAY,
               "type CTRL MANUAL", "run 20000", "set nvs_write_ok 1", "run 20000", "type PUMP 60", "run 5000")
    assert log.said("pump_latch,NVS takes no writes: the pump stays off until it does")
    works = log.board("set nvs_write_ok 1")[0]
    again = [ms for ms in log.board("pump on") if ms > log.board("latched trip")[-1]]
    assert len(again) == 1 and again[0] > works
    assert boot("pump", "run 1000").said("ctrl mode: manual")            # the mode was saved after all


def test_the_longest_texts_arrive_whole(boot, tmp_path):
    """On the serial line and in the event log, which cuts a line after 127 characters."""
    boot("pump", "run 1000")
    (tmp_path / "nvs/pump_latch").write_bytes(b"\x30\0LP")      # a no-flow stop and a self-test fault
    log = boot("pump", "set nvs_write_ok 0", "run 1000", "type LOAD R", "type CTRL MANUAL", "run 12000")
    unsaved = "(command); NOT saved in NVS: back to the saved mode after a reboot"
    for event, line, text in (
            ("PUMP_FAULT,", "# pump: ", STOPPED + "no record from before the reset, no-flow stop, self-test fault; "
             "off until PUMP RESET"),
            ("load_mode,", "# load mode: ", f"controller -> resistor {unsaved}"),
            ("ctrl_mode,", "# ctrl mode: ", f"off -> manual {unsaved}, so cut the pump supply")):
        logged = event + text.replace(",", ";")              # the event log is a CSV file
        assert [t for t in log.said(logged) if t.endswith(logged)], log.said(event)
        assert [t for t in log.said(text) if t.startswith(line) and t.endswith(text)], log.said(line)


def test_a_damaged_pump_file_does_not_disturb_the_rows(boot, tmp_path):
    """The card takes nothing more for /PPYYYYMMDD.csv, written after each row while the pump runs. Every next row used
    to find the card in error, was marked as stored at the second try, and told one more outage."""
    boot("pump", "type CTRL MANUAL", "type PUMP RESET", "run 1000", "type PUMP 60", "run 60000", "set sd_bad 3", "run 600000")
    pump, rows = ([t.split(",") for t in (tmp_path / f"sd/{name}20261219.csv").read_text().splitlines() if t.startswith("2026")]
                  for name in ("PP", ""))
    assert 5 < len(pump) < 9 and len(rows) > 60 and {int(r[20]) >> STATUS_BITS["SD_RETRY"] & 1 for r in rows} == {0}
    assert "sd_lost" not in (tmp_path / "sd/events.csv").read_text()


# ---- a mode that a boot refuses is gone -----------------------------------------------------------------
@pytest.mark.parametrize("saved", ["AUTO", "MANUAL"])
def test_a_refused_mode_does_not_come_back_at_a_later_boot(boot, saved):
    """The pump build with AUTO, then a build without a pump, then the pump build again."""
    boot("pump", *AUTO, f"type CTRL {saved}", "run 1000")
    log = boot("default", "run 1000")
    assert log.said(f"ctrl_mode,off (saved {saved.lower()} refused")
    log = boot("pump", *SPRAY)
    assert log.said("ctrl mode: off") and not log.said("ctrl mode: auto") and starts(log) == 0


def test_auto_refused_for_a_damaged_state_does_not_come_back(boot, tmp_path):
    boot("pump", *AUTO)
    (tmp_path / "nvs/ctrl_state").write_bytes(b"x" * 40)
    assert boot("pump", "run 1000", "type ARMS 50 100", "run 1000").said("ctrl_mode,off (saved auto refused")
    log = boot("pump", *SPRAY)
    assert log.said("ctrl mode: off") and starts(log) == 0


def test_the_normal_build_has_no_pump_and_keeps_no_record(boot, tmp_path):
    log = boot("default", *AUTO, *SPRAY, "type PUMP 60", "run 2000")
    assert starts(log) == 0 and not log.said("PUMP_FAULT") and not log.said("still stopped")
    assert not (tmp_path / "nvs/pump_latch").exists()


# ---- random days -----------------------------------------------------------------------------------------
# What a fault does to a running pump at the latest, in ms: one slow card write (400) and then three
# current readings, the debounce of the float switch, PUMP_PRIME_MS + PUMP_DRY_MS.
WITHIN = {"set amps 2.5": 700, "set ina_ok 0": 700, "set hub_ok 0": 700, "set amps 0.05": 16000,
          "set float_pin 1": 5500}
CURED = {"set amps -1": "set amps", "set ina_ok 1": "set ina_ok", "set hub_ok 1": "set hub_ok",
         "set float_pin 0": "set float_pin"}
ACTIONS = (["set alarm 1"] * 8 + [*WITHIN, *CURED] + ["type PUMP RESET"] * 4 +
           ["set water 0", "set water 1", "set sd_ok 0", "set sd_ok 1", "set sd_ms 400", "set sd_ms 5",
            "set nvs_write_ok 0", "set nvs_write_ok 1", "type PUMP 60", "type PUMP OFF", "type CTRL OFF",
            "type CTRL MANUAL", "type CTRL AUTO", "type ARMS 50 80 100"])


def random_day(exe, folder, seed):
    """Some boots with random faults, commands and power cuts. Returns (pump starts, broken rules)."""
    r = random.Random(seed)
    usual = r.choice(["pump", "float"])
    t0 = T0 + r.randrange(0, 86400) if r.random() < 0.6 else SIX - r.randrange(0, 3000)
    (folder / "sd").mkdir(parents=True)
    blocks = [datetime.datetime.fromtimestamp(t0 // 60 * 60 + 60 * k, datetime.timezone.utc)
              for k in range(7, 1440, 53)]
    (folder / "sd/schedule.csv").write_text(
        "date,start_utc,minutes,duty\n" + "".join(f"{t:%Y-%m-%d,%H:%M},1,100\n" for t in blocks[:60]))
    mode, stops, on_count, broken = "off", {"no record"}, 0, []
    for k in range(r.randint(3, 8)):
        build = usual if k == 0 or r.random() > 0.08 else r.choice(["default", "bucket"])
        flash = "nvs_write_ok 0" if r.random() < 0.05 else "nvs_ok 0" if r.random() < 0.05 else "nvs_ok 1"
        script = [f"set utc0 {t0}", f"set seed {r.randrange(1, 10**6)}", f"set {flash}",
                  f"set reset_reason {r.choice([1, 4, 6, 9])}"]
        if r.random() < 0.6:
            script.append(f"lose {r.randrange(1, 400000)}")
        script += AUTO if k == 0 else ()
        for _ in range(r.randint(1, 7)):
            action, span = r.choice(ACTIONS), r.choice([3000, 12000, 30000, 70000, 1000000])
            if action.startswith("set "):                      # at any moment, not only between two passes
                action = f"at {r.randrange(min(span, 30000))} {action[4:]}"
            script += [action, f"run {span}"]
        log = pc_board.Board(exe[build], folder).power_on(*script)
        broken += [f"boot {k} ({build}) {b}" for b in check_boot(log, build, mode, stops)]
        on_count += starts(log)
        mode = mode_after(log, mode)
        t0 += log[-1][0] // 1000 + r.choice([5, 60, 1200, 40000])
    return on_count, broken


def mode_after(log, mode):
    """The mode the next boot may start with; "any" = perhaps this boot could not write it to the flash."""
    said = [t for _, who, t in log if who == "|" and t.startswith("# ctrl mode: ")]
    typed = [m[1] for t in said if (m := re.search(r" -> (\w+) \(command\)", t))]
    refused = any(t.startswith("# ctrl mode: off (") for t in said) and mode != "off"
    if (typed or refused) and (log.board("set nvs_write_ok 0") or log.board("set nvs_ok 0")):
        return "any"
    return typed[-1] if typed else mode if log.board("set nvs_ok 0") or not said else "off" if refused else mode


def check_boot(log, build, mode, stops):
    """The rules. `stops`: the stops nobody has cleared yet, kept from boot to boot."""
    on_since, by_hand, faults, broken = None, False, {}, []
    before = set(stops)
    for ms, who, t in log:
        for name, (since, limit) in faults.items():
            if on_since is not None and ms - max(since, on_since) > limit:
                broken.append(f"{ms} ms: still on, {name}")
        if who == "|":
            if m := re.search(r"# ctrl mode: \w+ -> (\w+) \(command\)", t):
                mode = m[1]
            elif m := re.match(r"# ctrl mode: (\w+) \(", t):
                if m[1] not in ("off", mode) and mode != "any":
                    broken.append(f"{ms} ms: boots in {m[1]}, a person had chosen {mode}")
                mode = m[1]
            elif "command PUMP RESET" in t:
                stops.clear()
            elif "command PUMP 60" in t:
                by_hand = True
            elif "command PUMP OFF" in t or "pump stopped: ctrl mode change" in t:
                by_hand = False
        elif t in WITHIN and (t != "set float_pin 1" or build == "float"):
            faults[t.rsplit(" ", 1)[0]] = (ms, WITHIN[t])
        elif t in CURED:
            faults.pop(CURED[t], None)
        elif t.startswith("latched "):
            stops.add(t[8:])
        elif t == "pump on":
            on_since = ms
            if build == "default" or stops:
                broken.append(f"{ms} ms: starts, stopped for {sorted(stops)}")
            if not by_hand and mode != "auto":
                broken.append(f"{ms} ms: starts by itself in {mode}")
        elif t == "pump off":
            if on_since is not None and not by_hand and ms - on_since > 62500:   # CTRL_SPRAY_S + a slow card
                broken.append(f"{ms} ms: ran {ms - on_since} ms")
            on_since = None
        elif t in ("power lost", "watchdog reset") and on_since is not None:
            stops.add("reset while it ran")
    if log.said("no record from before the reset") and stops == before | {"trip"}:
        stops -= {"trip"} - before    # the flash failed at this boot: that stop may end with it
    return broken


def test_random_days_with_faults_and_power_cuts(exe, tmp_path):
    """PV_RANDOM_DAYS=1000 for a longer hunt."""
    days = int(os.environ.get("PV_RANDOM_DAYS", 60))
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        got = list(pool.map(lambda s: random_day(exe, tmp_path / str(s), s), range(days)))
    assert not {s: b for s, (_, b) in enumerate(got) if b}
    assert sum(n for n, _ in got) > days / 2                   # the pump did run on these days
