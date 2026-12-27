"""What the logger loses or mislabels when the card, the internal flash, the clock chip or a sensor
fails: the real logger program on the fake board of firmware/tools/pc_board, like
tests/test_logger_on_pc.py. The moments and lengths of the faults are made up. With "set wave 1" every
sensor value tells the second it was read, so a value in the wrong row or column shows. Passing here is
not "runs on the board": the bench checks are in firmware/BRINGUP.md section 9 and in docs/paper/13 section 9."""
import collections
import concurrent.futures
import ctypes
import datetime
import functools
import itertools
import math
import os
import random
import subprocess
import sys

import pytest

from analysis import ingest
from control import analyze, clib
from data.schema import LOGGER_APPENDED_COLUMNS, LOGGER_N_COLUMNS, STATUS_BITS
from firmware.tools import logger_sim, pc_board
from scada import historian
from scada import ingest as scada_ingest

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

RETRY, BUFFERED = 1 << STATUS_BITS["SD_RETRY"], 1 << STATUS_BITS["SD_BUFFERED"]
STORAGE = {20, *(21 + LOGGER_APPENDED_COLUMNS.index(c) for c in ("sens_fail", "f_sd", "ring_rows", "ring_dropped"))}
T0 = 1797670800                                    # 2026-12-19 09:00 UTC
HOUR = 3600
CODES = {"1": "panel_cleaned", "2": "tank_refilled", "3": "shade_cloth_on", "long": "shade_cloth_off"}


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    return pc_board.build(tmp_path_factory.mktemp("logger"))


@pytest.fixture
def run(exe, tmp_path):
    """run(command, ...): one power-on. Returns the rows it made and the rows on the card, each as
    (date, time, uptime), and the events on the card as (name, detail)."""
    def power_on(*commands):
        log = pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", "set wave 1", *commands)
        events = (tmp_path / "sd/events.csv").read_text().splitlines()[1:]
        return [key(f) for f in made(log)], [key(f) for f in on_card(tmp_path)], [tuple(t.split(",")[3:5]) for t in events]
    return power_on


def rows(lines):
    split = [t.split(",") for t in lines]
    return [f for f in split if len(f) == LOGGER_N_COLUMNS and f[0] != "date"]


def made(log):
    return rows(t for _, who, t in log if who == "|")


def on_card(folder):
    return rows(t for p in sorted((folder / "sd").glob("2*.csv")) for t in p.read_text().splitlines())


def key(fields):
    return fields[0], fields[1], int(fields[19])


def given_up(events):
    """What the last ring_flushed event says: lines (rows and events) that were lost."""
    return int([detail for name, detail in events if name == "ring_flushed"][-1].split()[-3])


# ---- the card is away, or refuses writes -------------------------------------------------------------
@pytest.mark.parametrize("fault", ["sd_ok 0", "sd_write 0", "sd_write 2", "sd_write 3"])
def test_an_outage_of_the_card_costs_no_row_and_is_told_once(run, fault):
    """Pulled out, or still answering but refusing every write (nothing, half or all of it written).
    The second kind used to lose the oldest rows after a few hours and to report 360 outages an hour."""
    rows, card, events = run("run 600000", f"set {fault}", "run 10800000", f"set {fault[:-1]}1", "run 1800000")
    assert card == rows and len(rows) > 1300                 # each row once, in order
    assert [e for e, _ in events if e.startswith(("sd_", "ring_e"))] == ["sd_lost", "sd_back"]


def test_a_card_that_comes_after_the_start(run):
    rows, card, events = run("set sd_ok 0", "run 1200000", "set sd_ok 1", "run 600000")
    assert card == rows and [e for e, _ in events if e.startswith("sd_")] == ["sd_lost", "sd_back"]


def test_the_scan_at_the_start_asks_a_refusing_card_once(run, tmp_path):
    """It writes eight lines to the card. With 3 s for each refusal the first row came half a minute late."""
    run("run 1000")
    assert len((tmp_path / "sd/rom_scan.txt").read_text().splitlines()) == 8
    first = run("set sd_write 0", "set sd_ms 3000", "run 30000")[0][0]
    assert first[2] < 12000


@pytest.mark.parametrize("fault", ["sd_ok 0", "sd_write 0"])
def test_a_full_flash_gives_up_the_oldest_rows_only(run, fault):
    """The Wi-Fi build has 128 KB for the buffer, about 1.2 h of rows; the card is away for 2 h."""
    rows, card, events = run("set ring_kb 128", "run 600000", f"set {fault}", "run 7200000",
                             f"set {fault[:-1]}1", "run 1800000")
    first = next(k for k, r in enumerate(rows) if r not in card)
    lost = len(rows) - len(card)
    assert card == rows[:first] + rows[first + lost:]        # one piece, from the start of the outage
    assert 59 <= first <= 62 and 720 - lost > 400 and lost <= given_up(events) <= lost + 10
    assert "ring_error" not in [e for e, _ in events]


@pytest.mark.parametrize("ring_kb, waiting", [(1408, 100), (128, 405)])
@pytest.mark.parametrize("fault", ["ring_write", "ring_ok"])
def test_a_flash_that_refuses_a_line_costs_that_line_only(run, fault, ring_kb, waiting):
    """The card is out, rows wait (405 of them nearly fill the flash of the Wi-Fi build), and for 25 s the flash takes
    nothing or does not answer. Each refusal used to give up the 32 oldest waiting rows, as if room were needed."""
    start = 60000 + waiting * 10000
    rows, card, events = run(f"set ring_kb {ring_kb}", "run 60000", "set sd_ok 0", f"run {start - 60000}", f"set {fault} 0",
                             "run 25000", f"set {fault} 1", "run 100000", "set sd_ok 1", "run 600000")
    lost = [r for r in rows if r not in card]
    assert 2 <= len(lost) <= 3 and all(start <= uptime <= start + 27000 for _, _, uptime in lost)
    assert [r for r in rows if r not in lost] == card and len(lost) <= given_up(events) <= len(lost) + 2


@pytest.mark.parametrize("quiet", [20, 40, 300])
def test_a_flash_that_does_not_answer_for_a_while_costs_nothing(run, quiet):
    """100 rows wait and the card is back. After three rows the oldest file used to be given up as unreadable, then
    the next one, although they could be read a little later."""
    rows, card, events = run("run 60000", "set sd_ok 0", "run 1000000", "set ring_ok 0", "set sd_ok 1",
                             f"run {quiet}000", "set ring_ok 1", "run 600000")
    assert sorted(card) == rows and given_up(events) == 0


@pytest.mark.parametrize("before", [(), ("set ring_ok 0", "run 100000", "set ring_ok 1")])
def test_a_format_of_the_flash_is_told_once(run, before):
    """At the start, or when the flash answers again later: what waited in it is gone. The later one was not told. (Files
    that cannot be removed have the logger look at the list of files at every row.)"""
    _, _, events = run(*before, "set ring_format 1", "run 100000", "set sd_ok 0", "run 400000", "set ring_write 0",
                       "set sd_ok 1", "run 100000")
    assert [e for e in events if e[0] == "ring_formatted"] == [("ring_formatted", "internal flash formatted: the reason")]


def test_files_that_could_not_be_removed_leave_the_room_later(run):
    """The rows are copied to the card, but the flash, nearly full, takes no change in that time. The files stayed for
    good, and in the next outage there was no room for a single row."""
    rows, card, events = run("set ring_kb 128", "run 60000", "set sd_ok 0", "run 4000000", "set ring_write 0", "set sd_ok 1",
                             "run 600000", "set ring_write 1", "run 60000", "set sd_ok 0", "run 1000000", "set sd_ok 1", "run 600000")
    assert sorted(card) == rows and given_up(events) == 0


def test_a_new_row_passes_the_waiting_ones_when_the_flash_takes_nothing(run, tmp_path):
    """300 rows wait, the card comes back, and now the flash refuses: new rows go to the card at once."""
    rows, card, events = run("run 60000", "set sd_ok 0", "run 3000000", "set ring_write 0", "set sd_ok 1",
                             "run 600000", "set ring_write 1", "run 600000")
    assert sorted(card) == rows and given_up(events) == 0
    passed = [f for k, f in enumerate(on_card(tmp_path)) if min(card[k:]) < card[k]]
    assert len(passed) > 3 and {int(f[20]) & (RETRY | BUFFERED) for f in passed} == {RETRY}


# ---- the numbers of the ring's files --------------------------------------------------------------------
@pytest.mark.parametrize("saves_fail_at_boot", [False, True])
def test_old_files_that_the_saved_place_is_far_past(saves_fail_at_boot):
    """Two files are still there (they could not be removed), but the saved place says 32. The next file must
    follow these two, or nobody finds it; and the place must be saved anew, or the boot after that takes the
    files up to 31 for old ones and removes them."""
    rig = logger_sim.Rig()
    rig.card_in = False
    boots = [logger_sim.Sim(rig)]
    boots[0].run(40)                                         # two files
    rig.flash_state = b"32 0 0"
    rig.reboot()
    save = rig.fs_save
    rig.fs_save = (lambda ctx, text: 0) if saves_fail_at_boot else save
    boots.append(logger_sim.Sim(rig))
    rig.fs_save = save
    boots[1].sio = rig.store_io()
    boots[1].run(35 * 32)
    assert sorted(rig.flash) == list(range(min(rig.flash), max(rig.flash) + 1))
    rig.reboot()
    boots.append(logger_sim.Sim(rig))
    rig.card_in = True
    boots[2].run(300)
    times = [r["time"] for r in boots[2].data_rows("/20261125.csv")]
    assert times == [r["time"] for b in boots for r in b.rows]


def test_a_copied_file_that_a_restart_finds_goes_when_it_can():
    """Two of three files are on the card already, but at the restart the flash takes no change."""
    rig = logger_sim.Rig()
    rig.card_in = False
    logger_sim.Sim(rig).run(70)
    rig.flash_state, remove = b"3 0 0", rig.fs_remove
    rig.reboot()
    rig.fs_remove = lambda ctx, seq: 0
    sim = logger_sim.Sim(rig)
    rig.fs_remove = remove
    sim.sio = rig.store_io()
    sim.run(1)
    assert sorted(rig.flash) == [3, 4]


def test_a_buffer_file_with_a_bad_place_is_copied_as_far_as_it_can_be_read():
    """The second of three files cannot be read from byte 5000 on, so nobody can count its lines at boot
    either. The lines before that place, and the other two files, still go to the card."""
    rig = logger_sim.Rig()
    rig.card_in = False
    boots = [logger_sim.Sim(rig)]
    boots[0].run(80)
    starts = [0]
    for line in bytes(rig.flash[2]).splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    read, lines = rig.fs_read, rig.fs_lines
    rig.fs_read = lambda ctx, seq, off, buf, n: -1 if seq == 2 and off + n > 5000 else read(ctx, seq, off, buf, n)
    rig.fs_lines = lambda ctx, seq, off: -1 if seq == 2 else lines(ctx, seq, off)
    rig.reboot()
    boots.append(logger_sim.Sim(rig))
    rig.card_in = True
    boots[1].run(60)
    on_the_card = [r["time"] for r in boots[1].data_rows("/20261125.csv")]
    made_ = [r["time"] for b in boots for r in b.rows]
    lost = sum(s + 440 > 5000 for s in starts[:-1])          # PVSTORE_REC_MAX
    assert len(made_) - len(on_the_card) == lost > 0 and on_the_card == [t for t in made_ if t in set(on_the_card)]
    assert ("ring_error", "a buffer file could not be counted: copied as far as it can be read") in boots[1].events()
    assert max(int(r["ring_rows"]) for r in boots[1].rows) < 100 and lost <= given_up(boots[1].events()) <= 32


class OneFault(logger_sim.Rig):
    """Storage call number `at` goes wrong, once: it reports a failure with "none", "half" or "all" of its work
    done. With stop=True the board stops there: the calls after it do nothing until the next boot."""

    NO = {"sd_mount": 0, "sd_size": -2, "sd_append": 0, "sd_tail": -1, "fs_range": -1, "fs_size": -2, "fs_append": 0,
          "fs_read": -1, "fs_lines": -1, "fs_remove": 0, "fs_save": 0, "fs_load": -1}
    DONE = {"sd_append": ("none", "half", "all"), "fs_append": ("none", "half", "all"), "fs_remove": ("none", "all"),
            "fs_save": ("none", "all")}

    def __init__(self, at=-1, done="none", stop=False, room=1 << 30):
        super().__init__()
        self.flash_capacity = room
        self.at, self.done, self.stop, self.calls, self.stopped = at, done, stop, [], False

    def store_io(self):
        io = logger_sim.StoreIo()
        for name, kind in io._fields_[1:]:
            setattr(io, name, kind(functools.partial(self.call, name) if name in self.NO else getattr(self, name)))
        return io

    def call(self, name, ctx, *args):
        if self.stopped:
            return self.NO[name]
        self.calls.append(name)
        if len(self.calls) - 1 != self.at:
            return getattr(self, name)(ctx, *args)
        if self.done == "half":
            args = *args[:-1], args[-1] // 2
        if self.done != "none":
            getattr(self, name)(ctx, *args)
        self.card_mounted = self.card_mounted and not name.startswith("sd_")
        self.stopped = self.stop
        return self.NO[name]


def card_outage(rig):
    """The card is out for rows 3 to 39 and the board restarts before row 36, then rows until the buffer is
    empty, with a marker after every ninth row. Returns the times of all lines, of those on the card, the lost
    lines it told, and the line that was being stored when the board stopped."""
    boots, made_, at_the_stop = [], [], None

    def boot():
        rig.stopped = False
        rig.reboot()
        boots.append(logger_sim.Sim(rig))
        boots[-1]._find = lambda text: None               # slow, and not used here
        if rig.stopped:
            boot()

    for k in range(150):
        rig.card_in = not 3 <= k < 40
        if k in (0, 36):
            boot()
        for kind in ("row", "marker") if k % 9 == 8 else ("row",):
            if kind == "row":
                made_.append(boots[-1].cycle()["time"])
            else:
                made_.append(f"marker {k}")
                boots[-1].marker(f"2026-11-25,marker {k},{k}")
            if rig.stopped:
                at_the_stop = made_[-1]
                boot()
        if k > 44 and not boots[-1].store("segments") and not boots[-1].store("dropped"):
            break
    told = [int(e[1].split(";")[1].split()[0]) for e in boots[-1].events()
            if e[0] == "ring_flushed" and ";" in e[-1]]    # not a line that was cut off
    whole = [r["time"] for r in boots[-1].data_rows("/20261125.csv") if len(r) == LOGGER_N_COLUMNS]
    whole += [t.split(",")[1] for t in rig.card_lines("/markers.csv") if t.startswith("2026") and t.count(",") == 2]
    return made_, whole, sum(told), at_the_stop


@pytest.mark.parametrize("room, given_up_", [(1 << 30, 0), (9000, 0), (8000, 32)],
                         ids=["room for all", "full when the card is back", "full before"])
@pytest.mark.parametrize("stop", [False, True], ids=["fails", "the board stops"])
def test_one_fault_at_every_storage_call_of_an_outage(stop, room, given_up_):
    healthy = OneFault(room=room)
    made_, on_the_card, told, _ = card_outage(healthy)
    assert told == given_up_ and (len(on_the_card) < len(made_)) == (told > 0) and len(set(on_the_card)) == len(on_the_card)
    assert set(healthy.calls) >= {"fs_lines", "fs_remove", "fs_load", "sd_tail"}
    wrong = []
    for at, name in enumerate(healthy.calls):
        for done in OneFault.DONE.get(name, ("none",)):
            made_, on_the_card, told, at_the_stop = card_outage(OneFault(at, done, stop, room))
            lost = set(made_) - set(on_the_card) - {at_the_stop}
            # Only a line that the flash refuses while the card is away may be lost, or a file or two if the flash
            # is full; and all of it is told.
            may = 40 if room < 1 << 30 else name == "fs_append" and not stop
            if len(lost) > min(may, told) or len(on_the_card) > len(set(on_the_card)):
                wrong.append((at, name, done, len(lost), told, len(on_the_card) - len(set(on_the_card))))
    assert not wrong, f"{len(wrong)} of {len(healthy.calls)} calls: {wrong[:5]}"


# ---- one damaged file on a good card ---------------------------------------------------------------------
class BadFile(OneFault):
    """The card takes nothing for the files in `bad`, or half of each line; with `unreadable` it does not give
    their end back. stores = (file, n): the n-th line that is refused there is stored all the same."""
    bad, half, unreadable, stores = (), False, False, (None, 0)

    def sd_append(self, ctx, path, data, n):
        name = path.decode()
        if name not in self.bad:
            return super().sd_append(ctx, path, data, n)
        if name == self.stores[0]:
            self.stores = name, self.stores[1] - 1
        if self.half or self.stores == (name, 0):
            super().sd_append(ctx, path, data, n if self.stores == (name, 0) else n // 2)
        self.card_mounted = False                            # like the driver: mounted again at the next row
        return 0

    def sd_tail(self, ctx, path, buf, n):
        return -1 if self.unreadable and path.decode() in self.bad else super().sd_tail(ctx, path, buf, n)

    def events(self):
        lines = self.card_lines("/events.csv") + self.card_lines("/events_2.csv")
        return [tuple(t.split(",")[3:5]) for t in lines if not t.startswith("date,")]

    def copy(self, folder):
        for path, data in self.card.items():
            (folder / path[1:]).write_bytes(data)


def with_presses(sim, n):
    """n rows, the button pressed after every fifth. Returns the times of the presses."""
    times = []
    for _ in range(n):
        time = sim.cycle()["time"]
        if sim.n % 5 == 0:
            times.append(f"{time}.500")
            sim.marker(f"2026-11-25,{times[-1]},{sim.rig.ms},1,panel_cleaned")
    return times


@pytest.mark.parametrize("unreadable", [False, True])
@pytest.mark.parametrize("name", ["/20261125", "/events", "/markers"])
def test_one_damaged_file_does_not_hold_up_the_others(tmp_path, name, unreadable):
    """A bad spot under the end of one file: the card is fine, but this file takes nothing more. The logger
    took the whole card for broken and waited for good, and once the buffer was full the rows were lost."""
    rig = BadFile()
    sim = logger_sim.Sim(rig)
    presses = with_presses(sim, 20)
    rig.unreadable, rig.bad = unreadable, {name + ".csv"}
    rig.env.present = False                                  # so that there are events too
    was = bytes(rig.card.get(name + ".csv", b""))
    presses += with_presses(sim, 100)
    assert [r["_where"] for r in sim.rows].count("ring") < 15 and sim.rows[-1]["_where"] == "sd"
    assert bytes(rig.card.get(name + ".csv", b"")) == was and [p for p in rig.card if "_2" in p] == [name + "_2.csv"]
    assert [d for e, d in rig.events() if e == "file_bad"] == [
        f"{name}.csv refused every line: they go to {name}_2.csv now"]
    # and the programs on the PC read both files
    rig.copy(tmp_path)
    df = ingest.read_logger(tmp_path)
    assert list(df["time_utc"]) == [r["time"] for r in sim.rows] and df.attrs["rows_duplicate"] == 0
    m, no_time = ingest.read_markers(tmp_path / "markers.csv")
    assert [f"{t:%H:%M:%S}.500" for t in m["t_utc"]] == presses and no_time == 0
    conn = historian.connect(":memory:")
    assert scada_ingest.FolderIngest(conn, tmp_path).poll(wall=0) == {
        "rows": 120, "markers": len(presses), "events": len(rig.events())}
    conn.close()


@pytest.mark.parametrize("refusals", range(80, 87))
def test_a_card_that_refuses_every_file_is_not_a_damaged_file(refusals):
    """The second file is tried now and then, so the first line may go there when the card works again.
    Nothing is lost or doubled, whenever that is."""
    rig = BadFile()
    sim = logger_sim.Sim(rig)
    sim.run(5)
    rig.card_fail_appends = refusals
    sim.run(150)
    assert [r["time"] for p in sorted(rig.card) if p[1] == "2" for r in sim.data_rows(p)] == [r["time"] for r in sim.rows]
    assert not rig.card_fail_appends and sim.rows[-1]["_where"] == "sd"
    assert [e for e, _ in rig.events() if e.startswith("sd_")] == ["sd_lost", "sd_back"]


@pytest.mark.parametrize("name, n", [("/20261125.csv", 6), ("/20261125_2.csv", 1)])
def test_a_line_that_is_there_although_it_was_refused_is_not_in_both_files(name, n):
    """The next try is at the other file: from the first to the second, and from the second back to the first."""
    rig = BadFile()
    sim = logger_sim.Sim(rig)
    sim.run(5)
    rig.bad, rig.half, rig.stores = {"/20261125.csv", name}, n == 1, (name, n)
    for _ in range(9):
        sim.run(rig.stores[1] > 0)
    assert rig.stores[1] == 0
    rig.bad = {"/20261125.csv"} if n == 6 else ()
    sim.run(10)
    times = [r["time"] for p in rig.card if p[1] == "2" for r in sim.data_rows(p) if len(r) == LOGGER_N_COLUMNS]
    assert sorted(times) == [r["time"] for r in sim.rows] and sim.rows[-1]["_where"] == "sd"


def test_a_press_between_two_rows_does_not_hide_the_half_line_of_the_first():
    """Half of a row is on the card, the flash takes nothing, and the press after it is stored. The next row
    must still start on a new line."""
    rig = BadFile()
    rig.flash_ok = False
    sim = logger_sim.Sim(rig)
    sim.run(3)
    rig.bad, rig.half = {"/20261125.csv"}, True
    sim.run(1)
    assert sim.marker() == 2
    rig.bad = ()
    sim.run(3)
    times = [r["time"] for r in sim.data_rows("/20261125.csv") if len(r) == LOGGER_N_COLUMNS]
    assert times == [r["time"] for r in sim.rows if r["_where"] != "LOST"] and len(times) == 6


def test_a_damaged_file_costs_five_rows_when_there_is_no_buffer():
    """The first row is tried twice, then one try per row: the sixth refusal is the last one."""
    rig = BadFile()
    rig.flash_ok = False
    sim = logger_sim.Sim(rig)
    sim.run(5)
    rig.bad = {"/20261125.csv"}
    sim.run(20)
    assert [r["_where"] for r in sim.rows] == ["sd"] * 5 + ["LOST"] * 5 + ["sd"] * 15


def test_the_refusals_of_yesterdays_file_do_not_hide_those_of_todays():
    """The sixth refusal is the last row before midnight, and the file of the new day is damaged too."""
    rig = BadFile()
    rig.flash_ok, rig.rtc_offset_s = False, 18 * 3600 - 60   # 23:59:00 UTC at row 0
    sim = logger_sim.Sim(rig)
    sim.run(1)
    rig.bad = {"/20261125.csv", "/20261126.csv"}
    sim.run(12)
    assert [r["_where"] for r in sim.rows] == ["sd"] + ["LOST"] * 6 + ["sd"] * 6


def test_the_second_file_is_left_when_it_is_refused_too():
    rig = BadFile()
    sim = logger_sim.Sim(rig)
    sim.run(5)
    rig.bad = {"/20261125.csv", "/events.csv"}
    sim.run(40)
    rig.bad = {"/20261125_2.csv"}
    sim.run(40)
    first, second = ([r["time"] for r in sim.data_rows(p)] for p in ("/20261125.csv", "/20261125_2.csv"))
    made_ = [r["time"] for r in sim.rows]
    assert first == made_[:5] + made_[45:] and second == made_[5:45]


# ---- a part of a line ----------------------------------------------------------------------------------------------
ROW = "2026-11-25,06:00:00," + ",".join(str(k) for k in range(2, 45))
KEY = len(",".join(ROW.split(",")[:20])) + 1                 # what says which row it is


def put_after_a_refusal(kind, path, line, key_len, left):
    """The card refuses this line and has `left` in the file. Returns the lines of the file after the next try."""
    sim = logger_sim.Sim()
    rig, append = sim.rig, sim.rig.sd_append

    def refuse(ctx, path_, data, n):
        rig.card[path], rig.card_mounted, rig.sd_append = bytearray(left.encode()), False, append
        sim.sio.sd_append = type(sim.sio.sd_append)(append)
        return 0
    sim.sio.sd_append = type(sim.sio.sd_append)(refuse)
    assert sim.so.pvstore_put(sim.S, ctypes.byref(sim.sio), kind, path.encode(), line.encode(), key_len) == 2
    return rig.card_lines(path)


@pytest.mark.parametrize("end", ["", "\r", "\r\n"])
def test_a_part_of_a_row_is_not_the_row(end):
    """The first n characters of a refused row are on the card, and perhaps the line end that the next try begins with.
    It counted as the row from the 20th comma on. The whole row without its line end is the row."""
    for n in range(len(ROW) + 1):
        lines = put_after_a_refusal(0, "/20261125.csv", ROW, KEY, "head\r\n" + ROW[:n] + end)
        assert lines.count(ROW) == 1, n


def test_a_row_that_was_stored_in_another_way_is_the_row():
    other = ROW.replace(",20,21,", ",4116,99,")              # status and more: how this try was stored
    lines = put_after_a_refusal(0, "/20261125.csv", ROW, KEY, f"head\r\n{other}\r\n")
    assert other != ROW and lines == ["head", other]


@pytest.mark.parametrize("kind, path, header", [(1, "/events.csv", "date,time,uptime_ms,event,detail"),
                                                (2, "/markers.csv", "date,time,millis")])
def test_a_header_that_was_cut_off_is_written_again(kind, path, header):
    for n in range(len(header)):
        lines = put_after_a_refusal(kind, path, "2026-11-25,06:00:00,5000", 0, header[:n])
        assert lines[-2:] == [header, "2026-11-25,06:00:00,5000"], n


# ---- lines that are there twice after a restart ---------------------------------------------------------------
@pytest.mark.parametrize("quiet", [0, 1, 6])
def test_a_buffer_file_that_could_not_be_removed_is_not_copied_again(quiet):
    """At the end of an outage the flash takes no change for some rows, so copied files stay and the saved place is
    old. After a restart they looked like files that nobody had copied, and their rows went to the card again."""
    rig = logger_sim.Rig()
    boots = [logger_sim.Sim(rig)]
    boots[0].run(3)
    rig.card_in = False
    with_presses(boots[0], 300)
    rig.card_in = True
    changes = rig.fs_remove, rig.fs_save, rig.fs_append
    rig.fs_remove = rig.fs_save = rig.fs_append = lambda *call: 0
    boots[0].sio = rig.store_io()
    boots[0].run(20)
    assert not boots[0].store("waiting") and len(rig.flash) == 12
    rig.fs_remove, rig.fs_save, rig.fs_append = changes
    boots[0].sio = rig.store_io()
    boots[0].run(quiet)
    rig.reboot()
    boots.append(logger_sim.Sim(rig))
    boots[1].run(20)
    times = [r["time"] for r in boots[1].data_rows("/20261125.csv")]
    assert not rig.flash and sorted(set(times)) == [r["time"] for b in boots for r in b.rows]
    assert len(times) == len(set(times)) or not quiet


def test_the_saved_place_is_read_twice():
    rig = logger_sim.Rig()
    boots = [logger_sim.Sim(rig)]
    rig.card_in = False
    boots[0].run(30)
    rig.sd_write_extra, rig.card_in = [0] * 10 + [2000] * 50, True     # a slow card: a part of the file is copied
    boots[0].run(1)
    copied = 30 - boots[0].store("waiting")
    rig.reboot()
    load, fail = rig.fs_load, [True]
    rig.fs_load = lambda ctx, buf, n: -1 if fail and fail.pop() else load(ctx, buf, n)
    boots.append(logger_sim.Sim(rig))
    boots[1].run(60)
    times = [r["time"] for r in boots[1].data_rows("/20261125.csv")]
    assert copied > 5 and times == [r["time"] for b in boots for r in b.rows]


@pytest.mark.parametrize("half, whole", [("markers", "markers_2"), ("markers_2", "markers")])
def test_a_marker_that_is_there_twice_counts_once(tmp_path, half, whole):
    """The log sheet belongs to the presses by their number, so one marker too many moves every later line of that
    day to the wrong press. Of a half line and a whole one the whole one counts, whichever file it is in."""
    lines = ["date,time,millis,code,meaning", "2026-11-25,06:00:00.100,500,3,shade_cloth_on",
             "2026-11-25,06:10:00.100,600500,4,shade_cloth_off", "2026-11-25,06:10:00.100,600500,4,shade_cloth_off",
             "2026-11-25,07:00:00.1", "2026-11-25,07:00:00.100,3600", "2026-11-25,07:00:00.100,3600500,1,panel_cleaned",
             ",,77,1,panel_cleaned", ",,77,1,panel_cleaned"]
    (tmp_path / f"{half}.csv").write_text("\r\n".join(lines[:6]) + "\r\n" + lines[6][:-4] + "\r\n")
    (tmp_path / f"{whole}.csv").write_text("\r\n".join(lines[:1] + lines[5:]) + "\r\n")
    (tmp_path / "logsheets").mkdir()
    (tmp_path / "logsheets/2026-11-25.csv").write_text("marker,local_time,event,notes\n1,09:00,mesh on,\n"
                                                       "2,09:10,mesh off,\n3,10:00,cleaning start,\n")
    m, no_time = ingest.read_markers(tmp_path / "markers.csv")
    joined, problems = ingest.join_logsheets(m, tmp_path / "logsheets")
    assert no_time == 1 and not problems
    assert list(zip(joined["meaning"], joined["event"])) == [
        ("shade_cloth_on", "mesh on"), ("shade_cloth_off", "mesh off"), ("panel_cleaned", "cleaning start")]
    conn = historian.connect(":memory:")
    scada_ingest.FolderIngest(conn, tmp_path).poll(wall=0)
    assert [tuple(r) for r in conn.execute("SELECT millis, note FROM markers WHERE t_utc_ms IS NOT NULL ORDER BY t_utc_ms")] == [
        (500, "shade_cloth_on"), (600500, "shade_cloth_off"), (3600500, "panel_cleaned")]
    conn.close()


@pytest.mark.parametrize("half, whole", [("ctrl_events", "ctrl_events_2"), ("ctrl_events_2", "ctrl_events")])
def test_a_control_event_that_is_there_twice_counts_once(tmp_path, half, whole):
    """A line can also end anywhere, or have no time: an alarm that was skipped because the clock was dead."""
    head = clib.events_header()
    first, skipped, last = (",".join(f + ["1"] * (head.count(",") + 1 - len(f))) for f in (
        ["1", "2026-11-25", "09:00:00", "1000", "natural", "1", "60"], ["", "2026-11-25", "09:20:00", "1201000", "natural", ""],
        ["12", "2026-11-25", "09:40:00", "2401000", "natural", "1", "50"]))
    no_clock = [",,,77000,natural,,,,,,0.9,,,,,,,,,no_time,,", ",,,99000,natural,,,,,,0.9,,,,,,,,,no_time,,"]
    (tmp_path / f"{whole}.csv").write_text("\n".join([head, skipped, last, *no_clock]) + "\n")
    for n in range(1, len(last)):
        (tmp_path / f"{half}.csv").write_text("\n".join([head, first, first, skipped, no_clock[0], no_clock[1][:n], last[:n]]) + "\n")
        e = analyze.read_events(tmp_path)
        started = e[e["event_id"] != ""]
        assert sorted(zip(started["event_id"], started["duty_pct"])) == [("1", 60), ("12", 50)], n
        assert sorted(e.loc[e["event_id"] == "", "uptime_ms"]) == ["1201000", "77000", "99000"], n
        assert started["t0"].notna().all() and set(started["mean_pump_I"]) == {1}, n


# ---- lines that nothing takes ---------------------------------------------------------------------------------
def test_a_file_that_was_never_written_holds_nothing_up():
    """Card and flash refuse one row. It is lost, but the next ones go straight to the card. They say how
    many lines were lost in all; then the count goes back to 0, or every later day counts as one with lost
    rows."""
    sim = logger_sim.Sim()
    sim.run(3)
    append, card = sim.rig.sd_append, iter([0, 0, 1, 0])     # refused: the row, twice, and an event after the next row
    sim.rig.sd_append = lambda *line: append(*line) if next(card, 1) else 0
    sim.rig.flash_fail_appends = 1000
    sim.sio = sim.rig.store_io()
    sim.run(6)
    assert [r["_where"] for r in sim.rows] == ["sd"] * 3 + ["LOST"] + ["sd"] * 5
    assert sim.store("segments") == 0 and not sim.rig.flash
    told = [int(r["ring_dropped"]) for r in sim.data_rows("/20261125.csv")]
    assert 0 < told[3] < told[4] == given_up(sim.events()) and told[:3] + told[5:] == [0] * 6


def test_a_line_that_the_flash_refuses_gets_one_more_try_at_the_card():
    """While older rows go to the card one write fails, and in the same row the flash takes nothing: the card
    is mounted once more for the new row and for the press after it."""
    for press in False, True:
        sim = logger_sim.Sim()
        sim.rig.card_in = False
        sim.run(200)
        sim.rig.card_in = True
        sim.rig.sd_write_ms = 200                            # slow: a few rows at a time, so some still wait
        sim.run(2)
        assert sim.store("sd_up") and sim.store("waiting")
        sim.rig.card_fail_appends, sim.rig.flash_fail_appends = 1, 1 + press
        if press:
            sim.so.pvstore_service(sim.S, ctypes.byref(sim.sio))
            assert sim.marker() == 2                         # PVSTORE_SD_RETRY
        else:
            sim.run(1)
            assert sim.rows[-1]["_where"] == "sd_retry"
        assert not sim.rig.card_fail_appends and not sim.store("n_dropped")


def test_a_press_is_kept_when_the_card_comes_back_after_the_last_row():
    """Card and flash are both dead at the row. The card is back when the button is pressed, before the next row,
    which still tells how many lines are lost."""
    sim = logger_sim.Sim()
    sim.rig.card_in = sim.rig.flash_ok = False
    sim.run(3)
    sim.rig.card_in = True
    assert sim.marker() == 2 and len(sim.rig.card_lines("/markers.csv")) == 2      # the header and the press
    lost = sim.store("dropped")                              # three rows and their events
    sim.run(2)
    assert lost > 3 and [int(r["ring_dropped"]) for r in sim.data_rows("/20261125.csv")] == [lost, 0]


@pytest.mark.parametrize("rows_, answer, lost", [(70, -1, 32), (70, 0, 1), (10, -1, 1)])
def test_only_a_full_flash_gives_up_the_oldest_file(rows_, answer, lost):
    """-1 = refused because the flash is full: the oldest file makes room, unless it is the only one. 0 = refused for
    another reason: only that line is lost."""
    sim = logger_sim.Sim()
    sim.rig.card_in = False
    sim.run(rows_)
    append, answers = sim.rig.fs_append, [answer]
    sim.rig.fs_append = lambda *line: answers.pop() if answers else append(*line)
    sim.sio = sim.rig.store_io()
    sim.run(1)
    assert sim.store("n_dropped") == lost and [r["_where"] for r in sim.rows].count("LOST") == (lost == 1)


def test_a_file_that_cannot_be_removed_does_not_stop_the_buffer():
    """The flash is full and works, but its oldest file stays. Its rows are given up, the next file makes room, and it
    goes as soon as it can be removed, while the card is still away."""
    sim = logger_sim.Sim()
    rig, remove = sim.rig, sim.rig.fs_remove
    rig.card_in = False
    sim.run(200)
    rig.flash_capacity, stays = sum(map(len, rig.flash.values())), min(rig.flash)
    rig.fs_remove = lambda ctx, seq: 0 if seq == stays else remove(ctx, seq)
    sim.sio = rig.store_io()
    sim.run(40)
    assert {r["_where"] for r in sim.rows} == {"ring"} and sim.store("waiting") > 130 and stays in rig.flash
    rig.fs_remove = remove
    sim.sio = rig.store_io()
    sim.run(1)
    assert sim.store("waiting") > 130 and stays not in rig.flash


def test_a_full_buffer_on_a_silent_flash_still_knows_what_waits():
    """All 128 files are in use and the flash does not answer for three rows."""
    rig = logger_sim.Rig()
    rig.card_in, rig.convert_ms = False, 0                   # 0: only to make the rows run fast
    sim = logger_sim.Sim(rig, scan_every=10 ** 6)
    sim.run(4110)
    rig.flash_ok = False
    sim.run(3)
    rig.flash_ok = True
    sim.run(1)
    assert sim.store("segments") == len(rig.flash) == 128
    assert sim.store("waiting") == sum(f.count(b"\n") for f in rig.flash.values())
    # The card is back and takes one waiting row at a time. A new row that would need a 129th file goes straight to it.
    lost, rig.card_in, rig.sd_write_ms = sim.store("n_dropped"), True, 900
    sim.run(31)
    assert sim.store("segments") == 128 and sim.store("n_dropped") == lost
    assert {r["_where"] for r in sim.rows[-31:]} == {"ring", "sd_retry"}


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("saves", [True, False])
def test_a_full_flash_that_removes_nothing_gives_up_one_file(saves, restart):
    """A second one would make no room either. If it cannot even save the place behind the file, none is given up."""
    rig = logger_sim.Rig()
    boots, rig.card_in = [logger_sim.Sim(rig)], False
    boots[0].run(200)
    waiting, remove, save = boots[0].store("waiting"), rig.fs_remove, rig.fs_save
    rig.flash_capacity, rig.fs_remove = sum(map(len, rig.flash.values())), lambda ctx, seq: 0
    if not saves:
        rig.fs_save = lambda ctx, text: 0
    boots[0].sio = rig.store_io()
    boots[0].run(40)
    refused = [r["time"] for r in boots[0].rows if r["_where"] == "LOST"]
    assert len(refused) == 40 and boots[0].store("waiting") == waiting - 32 * saves
    rig.card_in = True
    assert boots[0].marker() == 2                            # the card is back since the last row and takes a press
    rig.fs_remove, rig.fs_save = remove, save
    boots[0].sio = rig.store_io()
    if restart:
        rig.reboot()
        boots.append(logger_sim.Sim(rig))
    boots[-1].run(30)
    on_the_card = {r["time"] for r in boots[-1].data_rows("/20261125.csv")}
    missing = len({r["time"] for b in boots for r in b.rows} - on_the_card)
    assert (40 < missing <= 32 + 40 if saves else missing == 40) and not rig.flash


def test_the_place_is_saved_as_soon_as_a_full_flash_has_room():
    """It has no room for the saved place either until the oldest file is gone. If the board stops right after that, the
    count of the lines given up must be on the flash."""
    sim = logger_sim.Sim()
    rig, save = sim.rig, sim.rig.fs_save
    rig.card_in = False
    sim.run(200)
    rig.flash_capacity = sum(map(len, rig.flash.values()))
    rig.fs_save = lambda ctx, text: sum(map(len, rig.flash.values())) < rig.flash_capacity - 100 and save(ctx, text)
    sim.sio = rig.store_io()
    sim.run(1)
    assert sim.store("n_dropped") == 32 and rig.flash_state.split()[2] in ("32", b"32")


def test_a_flash_that_refuses_every_third_read_costs_no_row():
    sim = logger_sim.Sim()
    rig, read, calls = sim.rig, sim.rig.fs_read, itertools.count()
    rig.card_in = False
    sim.run(40)
    rig.card_in, rig.fs_read = True, lambda *call: -1 if next(calls) % 3 == 2 else read(*call)
    sim.sio = rig.store_io()
    sim.run(60)
    assert [r["time"] for r in sim.data_rows("/20261125.csv")] == [r["time"] for r in sim.rows] and not sim.store("n_dropped")


def test_restarts_while_the_card_is_away_do_not_use_up_the_files():
    """200 starts with one row each. Every start took one of the 128 files, and then the oldest rows were given up. Now
    the last file goes on, unless its lines cannot be counted (every 20th start) or it ends in a piece of a line."""
    rig, boots = logger_sim.Rig(), []
    rig.card_in, count = False, rig.fs_lines
    for k in range(200):
        newest = max(rig.flash, default=0)
        rig.fs_lines = lambda ctx, seq, off: -1 if k % 20 == 19 and seq == newest else count(ctx, seq, off)
        boots.append(logger_sim.Sim(rig))
        boots[-1].run(1)
        rig.reboot()
        if k % 20 == 9:
            rig.flash[max(rig.flash)] += b"R\t134\t/20261125.csv\t2026-11-25,06:"
    assert len(rig.flash) < 60
    rig.card_in, rig.fs_lines = True, count
    boots.append(logger_sim.Sim(rig))
    boots[-1].run(40)
    assert [r["time"] for r in boots[-1].data_rows("/20261125.csv")] == [r["time"] for b in boots for r in b.rows]


def test_a_refused_line_that_left_nothing_takes_no_new_file():
    sim = logger_sim.Sim()
    sim.rig.card_in = False
    sim.run(5)
    for _ in range(60):
        sim.rig.flash_fail_appends = 1
        sim.run(2)
    assert [r["_where"] for r in sim.rows].count("LOST") == 60 and len(sim.rig.flash) <= 3


def test_a_silent_flash_takes_no_file_number():
    """A file without a number in the row would hide the ones behind it at the next start."""
    sim = logger_sim.Sim()
    sim.rig.card_in = False
    sim.run(5)
    while sim.store("waiting") < 32:
        sim.marker()
    sim.rig.flash_ok = False
    sim.run(3)
    sim.rig.flash_ok = True
    sim.run(1)
    assert sorted(sim.rig.flash) == [1, 2]


def test_the_buffer_works_as_soon_as_the_flash_answers():
    """At a start the flash gave no answer, and there was no buffer until the next start: neither for the rows that
    waited nor for new ones."""
    rig = logger_sim.Rig()
    rig.card_in = False
    boots = [logger_sim.Sim(rig)]
    boots[0].run(40)
    rig.reboot()
    rig.flash_ok = False
    boots.append(logger_sim.Sim(rig))
    boots[1].run(3)
    rig.flash_ok = True
    boots[1].run(40)
    rig.card_in = True
    boots[1].run(10)
    assert [r["time"] for r in boots[1].data_rows("/20261125.csv")] == [r["time"] for r in boots[0].rows + boots[1].rows[3:]]
    lost = given_up(boots[1].events())
    assert 3 <= lost < 10 and max(int(r["ring_dropped"]) for r in boots[1].rows) == lost     # three rows and their events


@pytest.mark.parametrize("files", [2, 11])
def test_a_file_that_the_start_could_not_count_is_counted_later(files):
    """The last one is a short one. No new row goes into it."""
    rig = logger_sim.Rig()
    rig.card_in = False
    boots = [logger_sim.Sim(rig)]
    boots[0].run(32 * files - 22)
    assert len(rig.flash) == files
    rig.reboot()
    count, rig.fs_lines = rig.fs_lines, lambda ctx, seq, off: -1
    boots.append(logger_sim.Sim(rig))
    rig.fs_lines = count
    boots[1].sio = rig.store_io()
    boots[1].run(1)
    rig.card_in = True
    boots[1].run(20)
    assert [r["time"] for r in boots[1].data_rows("/20261125.csv")] == [r["time"] for b in boots for r in b.rows]
    assert given_up(boots[1].events()) == 0 and boots[1].store("waiting") == 0


def test_the_count_of_lost_lines_survives_a_restart():
    """Card and flash refuse two rows, and the board restarts before another row can say so."""
    rig = logger_sim.Rig()
    boots = [logger_sim.Sim(rig)]
    boots[0].run(3)
    rig.card_in, rig.flash_fail_appends = False, 1000
    boots[0].run(2)
    lost = boots[0].store("dropped")
    rig.card_in, rig.flash_fail_appends = True, 0
    rig.reboot()
    boots.append(logger_sim.Sim(rig))
    boots[1].run(3)
    assert lost >= 2 and [int(r["ring_dropped"]) for r in boots[1].data_rows("/20261125.csv")] == [0] * 3 + [lost, 0, 0]
    rig.reboot()                                             # it has been said: not again
    boots.append(logger_sim.Sim(rig))
    boots[2].run(3)
    assert [int(r["ring_dropped"]) for r in boots[2].data_rows("/20261125.csv")][6:] == [0] * 3


@pytest.mark.parametrize("refusals, stuck", [(150, False), (3, True)])
def test_the_half_lines_of_a_refusing_flash_cost_no_other_row(refusals, stuck):
    """A refused line may leave a piece in a new file. The file goes, or 128 of them would push out the good
    ones; if it cannot be removed, nothing is written behind the piece."""
    sim = logger_sim.Sim()
    rig, append, remove = sim.rig, sim.rig.fs_append, sim.rig.fs_remove
    rig.card_in = False
    sim.run(40)                                              # one full file and a second one

    def torn(ctx, seq, data, n):
        rig.flash.setdefault(seq, bytearray()).extend(bytes(data[:n // 2]))
        return 0
    rig.fs_append, rig.fs_remove = torn, (lambda ctx, seq: 0) if stuck else remove
    sim.sio = rig.store_io()
    sim.run(refusals)
    rig.fs_append, rig.fs_remove = append, remove
    sim.sio = rig.store_io()
    sim.run(5)
    rig.card_in = True
    sim.run(10)
    kept = [r for r in sim.rows if r["_where"] != "LOST"]
    assert len(kept) == 55
    assert [r["time"] for r in sim.data_rows("/20261125.csv")] == [r["time"] for r in kept]


# ---- the marker button ------------------------------------------------------------------------------------
def presses(r, t, kind):
    """The edges of one code from t (ms) on, with contact bounce: [(ms, level)]."""
    edges = []
    for _ in range(1 if kind == "long" else int(kind)):
        hold = r.uniform(2300, 3500) if kind == "long" else r.uniform(120, 250)
        for at, level in (t, 1), (t + hold, 0):
            for _ in range(r.randint(0, 3)):
                edges += [(at, level), (at := at + r.uniform(0.1, 0.8), 1 - level)]
                at += r.uniform(0.1, 0.8)
            edges.append((at, level))
        t += hold + r.uniform(150, 300)
    return edges


@pytest.mark.parametrize("trouble", ["none", "the clock comes and goes", "a card that takes 3 s for a line"])
def test_every_press_is_the_right_marker_at_the_right_time(exe, tmp_path, trouble):
    """Hundreds of codes at any moment of a row, some right after another one. The logger looked at the
    button between two jobs only: 3 % of the codes were lost and 6 % became another one."""
    r, t, commands, wanted = random.Random(trouble), 60000, [], []
    slow = trouble.startswith("a card")
    if slow:
        commands.append("set sd_ms 3000")
    while t < 2 * HOUR * 1000:
        kind = r.choice(list(CODES))
        edges = presses(r, t, kind)
        commands += [f"at {ms:.2f} button {level}" for ms, level in edges]
        wanted.append((t, CODES[kind]))
        t = int(edges[-1][0] + r.choice([2200, r.uniform(4000, 16000), 60000 if slow else 9000]))
    if trouble.startswith("the clock"):
        for at in range(60000, 2 * HOUR * 1000, 300000):
            commands += [f"at {at} rtc_ok 0", f"at {at + r.randrange(150000)} rtc_ok 1"]
    pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", *commands, f"run {2 * HOUR * 1000 + 60000}")
    got = [t.split(",") for t in (tmp_path / "sd/markers.csv").read_text().splitlines()[1:]]
    assert [f[4] for f in got] == [code for _, code in wanted] and len(got) > (200 if slow else 600)
    for (ms, code), f in zip(wanted, got):
        utc = datetime.datetime.fromisoformat(f"{f[0]} {f[1]}+00:00").timestamp()
        assert abs(utc - T0 - ms / 1000) < 0.15 and abs(int(f[2]) - ms) < 10, (ms, code, f)


def test_the_shortest_press_that_counts(exe, tmp_path):
    """Contacts closed for 50 ms or more, by the times the interrupt saw; shorter is a knock against the box."""
    held = [30, 45, 48, 52, 55, 60, 80, 100]
    presses_ = [f"at {20000 + 7000 * k + edge} button {level}" for k, ms in enumerate(held) for edge, level in ((0, 1), (ms, 0))]
    pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", *presses_, "run 100000")
    got = [t.split(",") for t in (tmp_path / "sd/markers.csv").read_text().splitlines()[1:]]
    assert [int(f[2]) // 1000 for f in got] == [20 + 7 * k for k, ms in enumerate(held) if ms > 50]
    assert {f[4] for f in got} == {"panel_cleaned"}


def test_without_the_codes_every_press_is_the_same_marker(tmp_path):
    exe = pc_board.build(tmp_path / "build", "-DENABLE_MARKER_CODES=0")
    pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", "at 14000 button 1", "at 14100 button 0", "at 14500 button 1",
                                           "at 17000 button 0", "at 25000 button 1", "at 25100 button 0", "run 40000")
    got = [t.split(",") for t in (tmp_path / "sd/markers.csv").read_text().splitlines()[1:]]
    assert [(int(f[2]) // 100, f[4]) for f in got] == [(140, "shade_cloth_on"), (145, "shade_cloth_on"), (250, "shade_cloth_on")]


def test_a_press_counts_even_if_its_interrupt_does_not_come(exe, tmp_path):
    pc_board.Board(exe, tmp_path).power_on("set button_irq 0", "at 14000 button 1", "at 17000 button 0", "run 30000")
    assert (tmp_path / "sd/markers.csv").read_text().splitlines()[-1].endswith(",shade_cloth_off")


LOOK = None


@pytest.mark.parametrize("steps, codes", [
    pytest.param([(5, 1), (105, 0), (3000, LOOK)], [(1, 5)], id="right after the start"),
    pytest.param([(1000 + k, 1 - k % 2) for k in range(41)] + [(1200, 0), (4000, LOOK)], [(1, 1040)],
                 id="40 bounces take no room"),
    pytest.param([(1000, 1), (999, LOOK), (1002, 0), (5000, LOOK)], [], id="bounce just after the clock was read"),
    pytest.param([(1000, 1), (1100, 0), (3100, 1), (3200, 0), (6000, LOOK)], [(1, 1000), (1, 3100)],
                 id="two codes in one busy spell"),
    pytest.param([e for t in range(10000, 13200, 200) for e in ((t, 1), (t + 100, 0))]
                 + [(15000, 1), (15100, LOOK), (15110, LOOK), (15500, 0), (20000, LOOK)],
                 [(3, 10000), (3, 12000), (1, 15110)], id="17 presses, room for 16"),
])
def test_the_edges_of_a_busy_spell(steps, codes):
    """(ms, level) as the interrupt notes them; LOOK = the loop has time again. The board above does not
    reach these cases."""
    so, dec, cfg, waiting = clib.lib(), clib.MarkerDec(), clib.MarkerCfg(0, 50, 2000, 2000), ctypes.create_string_buffer(512)
    so.marker_init(ctypes.byref(dec), ctypes.byref(cfg), 0, 0)
    so.marker_edges_init(waiting, 40, 0)
    got, level, at = [], 0, ctypes.c_uint32()
    for ms, what in steps:
        level = level if what is LOOK else what
        so.marker_edge(waiting, level, ms)
        while what is LOOK and (code := so.marker_decode(ctypes.byref(dec), waiting, ms, ctypes.byref(at))):
            got.append((code, at.value))
    assert got == codes


# ---- sensors and the clock chip ----------------------------------------------------------------------------
def test_a_clock_that_comes_and_goes_does_not_make_a_good_sensor_stuck(exe, tmp_path):
    """T1 stands still at 55.0 while the others move: "stuck" after three checks of 10 minutes. With the
    checks timed by a clock that says "not set" now and then, it was called stuck after 2 minutes."""
    flicker = [f"at {100000 + 10000 * k} rtc_valid {k % 2}" for k in range(120)]
    log = pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", "set t1 55", "at 90000 t_mod 55.1",
                                                 "at 200000 t_mod 55.2", *flicker, "run 3600000")
    stuck = [ms for ms, who, t in log if who == "|" and "probe_fault" in t and "T1 stuck" in t]
    assert stuck and stuck[0] > 1700000


def test_a_clock_chip_that_is_dead_for_two_months(exe, tmp_path):
    """millis() starts again after 49.7 days, and a difference of two values is only good for 24.8. A marker goes on
    with the old second of the clock chip. A row has no time then: it must not have a wrong one."""
    day, commands = 86400000, []
    for _ in range(12):                                      # a press 60 s after every jump of 5 days
        commands += [f"skip {5 * day - 120000}", "at 60000 button 1", "at 60150 button 0", "run 120000"]
    log = pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", "run 120000", "set rtc_ok 0", *commands)

    def off(date, time, ms):
        return datetime.datetime.fromisoformat(f"{date} {time}+00:00").timestamp() - T0 - ms / 1000
    markers = [t.split(",") for t in (tmp_path / "sd/markers.csv").read_text().splitlines()[1:]]
    assert len(markers) == 12
    for k, f in enumerate(markers, 1):                       # its millis, counted on over the restart of millis()
        ms = int(f[2]) + 5 * day * k // 2 ** 32 * 2 ** 32
        assert abs(off(f[0], f[1], ms)) < 0.15 and abs(ms - 5 * day * k - 60000) < 20000, f
    dated = [(ms, f) for ms, who, t in log if who == "|" for f in rows([t]) if f[0]]
    assert all(abs(off(f[0], f[1], ms)) < 3 for ms, f in dated)
    assert 20 * day < dated[-1][0] < 25 * day and log[-1][0] > 59 * day


def test_sync_rtc_edge_rejects_bad_reads_and_keeps_good_anchor(exe, tmp_path):
    """syncRtcEdge() must only move anchor_s/anchor_ms on a believable, confirmed +1 s edge
    that agrees with plog's accepted time: out-of-range, invalid-mid-loop, jumped, unconfirmed,
    and single-read +1 s glitches keep the older good anchor; a confirmed jump updates it."""
    def marker_rows(folder):
        return [t.split(",") for t in (folder / "sd/markers.csv").read_text().splitlines()[1:]]

    def marker_err_s(row, base_utc):
        utc = datetime.datetime.fromisoformat(f"{row[0]} {row[1]}+00:00").timestamp()
        return utc - (base_utc + int(row[2]) / 1000.0)

    # 1. Unset RTC (year 2000, OSF=0): must never anchor /markers.csv to 2000-01-01
    d1 = tmp_path / "y2k"
    pc_board.Board(exe, d1).power_on("set utc0 946684800", "set rtc_valid 1",
                                     "at 15000 button 1", "at 15150 button 0", "run 25000")
    m1 = marker_rows(d1)
    assert len(m1) == 1 and m1[0][0] == "" and m1[0][1] == "", m1

    # 2. rtc.timeValid drops mid-loop while RTC ticks +1 s early: old anchor must stay
    d2 = tmp_path / "invalid_mid"
    pc_board.Board(exe, d2).power_on(f"set utc0 {T0}",
                                     "at 61400 rtc_valid 0", f"at 61450 utc0 {T0 + 1}",
                                     f"at 63000 utc0 {T0}", "at 63000 rtc_valid 1",
                                     "at 65000 button 1", "at 65150 button 0", "run 75000")
    m2 = marker_rows(d2)
    assert len(m2) == 1 and abs(marker_err_s(m2[0], T0)) < 0.15, m2

    # 3. Jump inside syncRtcEdge() poll loop while rtc_valid=1: old anchor must stay
    d3 = tmp_path / "jump_mid"
    pc_board.Board(exe, d3).power_on(f"set utc0 {T0}",
                                     f"at 61400 utc0 {T0 + 3600}", f"at 63000 utc0 {T0}",
                                     "at 65000 button 1", "at 65150 button 0", "run 75000")
    m3 = marker_rows(d3)
    assert len(m3) == 1 and abs(marker_err_s(m3[0], T0)) < 0.15, m3

    # 4. Unconfirmed +3600 s jump before row 6 (real +1 s edge at jumped time): old anchor stays
    d4 = tmp_path / "unconfirmed"
    pc_board.Board(exe, d4).power_on(f"set utc0 {T0}",
                                     f"at 60000 utc0 {T0 + 3600}", f"at 64000 utc0 {T0}",
                                     "at 65000 button 1", "at 65150 button 0", "run 75000")
    m4 = marker_rows(d4)
    assert len(m4) == 1 and abs(marker_err_s(m4[0], T0)) < 0.15, m4

    # 5. Single-read +1 s glitch mid-second inside syncRtcEdge(): old anchor must stay accurate
    d5 = tmp_path / "glitch_1s"
    pc_board.Board(exe, d5).power_on(f"set utc0 {T0}",
                                     f"at 61400 utc0 {T0 + 1}", f"at 61400.54 utc0 {T0}",
                                     "at 65000 button 1", "at 65150 button 0", "run 75000")
    m5 = marker_rows(d5)
    assert len(m5) == 1 and abs(marker_err_s(m5[0], T0)) < 0.15, m5

    # 6. Real confirmed +3600 s clock correction: anchor moves to confirmed time
    d6 = tmp_path / "confirmed"
    pc_board.Board(exe, d6).power_on(f"set utc0 {T0}",
                                     f"at 25000 utc0 {T0 + 3600}",
                                     "at 45000 button 1", "at 45150 button 0", "run 60000")
    m6 = marker_rows(d6)
    assert len(m6) == 1 and abs(marker_err_s(m6[0], T0 + 3600)) < 0.15, m6


def test_rtc_jump_then_freeze_reports_stopped_and_never_accepts(exe, tmp_path):
    """Real logger.ino on pc_board: RTC jumps +90 s and freezes for 15 rows -> no frozen row
    is ever dated, ST_RTC_STOPPED and rtc_stopped appear, marker keeps old anchor, and a
    subsequent real +3600 s clock correction is still confirmed and accepted."""
    st_stopped = 1 << STATUS_BITS["RTC_STOPPED"]
    st_invalid = 1 << STATUS_BITS["RTC_INVALID"]
    frozen_utc = T0 + 10 + 90  # +90 s ahead of row 1 (T0+10)
    # Hold board.utc() constant at frozen_utc from 18 s to 168 s (rows 2..16)
    freeze_cmds = [f"at {ms} utc0 {frozen_utc - ms / 1000.0:.3f}" for ms in range(18000, 168500, 500)]
    log = pc_board.Board(exe, tmp_path).power_on(
        f"set utc0 {T0}",
        *freeze_cmds,
        "at 85000 button 1", "at 85150 button 0",
        f"at 168500 utc0 {T0 + 3600}",  # real advancing clock correction (+3600 s)
        "at 195000 button 1", "at 195150 button 0",
        "run 210000",
    )
    all_rows = made(log)
    frozen_rows = [f for f in all_rows if 20000 <= int(f[19]) <= 165000]
    assert len(frozen_rows) >= 14
    assert all(f[0] == "" and f[1] == "" for f in frozen_rows), frozen_rows
    assert all(int(f[20]) & st_invalid for f in frozen_rows)
    assert all(int(f[20]) & st_stopped for f in frozen_rows[2:])
    events = [tuple(t.split(",")[3:5]) for t in (tmp_path / "sd/events.csv").read_text().splitlines()[1:]]
    assert [e for e, _ in events if e == "rtc_stopped"] == ["rtc_stopped"]
    assert any(e == "rtc_jump" for e, _ in events)
    # After real +3600 s correction: confirmed by row 18 (~180 s) and clean thereafter
    after = [f for f in all_rows if int(f[19]) >= 180000]
    assert len(after) >= 2 and all(f[0] != "" and int(f[20]) == 0 for f in after), after
    # Markers: first (during jump+freeze) kept old good anchor; second (after confirm) moved +3600 s
    markers = [t.split(",") for t in (tmp_path / "sd/markers.csv").read_text().splitlines()[1:]]
    assert len(markers) == 2, markers
    for m, base in zip(markers, (T0, T0 + 3600)):
        utc = datetime.datetime.fromisoformat(f"{m[0]} {m[1]}+00:00").timestamp()
        assert abs(utc - (base + int(m[2]) / 1000.0)) < 0.2, (m, base)


def test_slow_card_event_burst_does_not_trip_the_watchdog(exe, tmp_path):
    """Real logger.ino on pc_board with 3 s card writes and 9 simultaneous sensor failures:
    must not trip the 30 s watchdog; queued events drain in FIFO order across later rows."""
    d_run = tmp_path / "burst"
    log = pc_board.Board(exe, d_run).power_on(
        f"set utc0 {T0}", "set sd_ms 3000",
        "set probes 0", "set env_ok 0", "set pyr_ok 0", "set hub_ok 0", "set rtc_valid 0",
        "run 220000",
    )
    assert not log.board("watchdog reset"), "slow event burst tripped the 30 s loop watchdog"
    ev_lines = (d_run / "sd/events.csv").read_text().splitlines()[1:]
    ev_pairs = [tuple(t.split(",")[3:5]) for t in ev_lines]
    names = [e for e, _ in ev_pairs]
    # All 6 boot events came first, in exact setup() order, followed by all 9 sensor_fail events
    assert names[:6] == ["boot", "load_mode", "ctrl_design", "ctrl_mode", "rtc_boot", "water_guard"]
    fail_sensors = [d.split()[0] for e, d in ev_pairs[6:] if e == "sensor_fail"]
    assert fail_sensors == ["rtc", "pyr", "env", "hub", "T1", "T2", "T3", "T4", "T5"]

    # Power cut while events still wait in RAM: only already-drained events are on the card,
    # and the next boot starts cleanly without losing its own events.
    # (At sd_ms=3000, setup() takes ~24 s for /rom_scan.txt, row 0 writes row + 1 event by ~31 s.)
    d_cut = tmp_path / "cut"
    b = pc_board.Board(exe, d_cut)
    log1 = b.power_on(f"set utc0 {T0}", "set sd_ms 3000", "lose 33000", "run 45000")
    assert log1.board("power lost") and not log1.board("watchdog reset")
    first_boot_evs = [t.split(",")[3] for t in (d_cut / "sd/events.csv").read_text().splitlines()[1:]]
    assert first_boot_evs == ["boot"]  # 1 drained before cut; remaining 5 waited in RAM and were lost
    log2 = b.power_on(f"set utc0 {T0 + 60}", "set sd_ms 5", "run 15000")
    assert not log2.board("watchdog reset")
    all_evs = [t.split(",")[3] for t in (d_cut / "sd/events.csv").read_text().splitlines()[1:]]
    assert all_evs == ["boot", "boot", "load_mode", "ctrl_design", "ctrl_mode", "rtc_boot", "water_guard"]


def test_event_drain_is_bounded_per_row_and_keeps_order():
    """pvlog_commit() bounds event writes per row so a 3 s slow card never approaches the 30 s
    watchdog; waiting events drain in FIFO order on later rows, queue overflow reports
    events_missed once drained, and pvstore notices are not lost when the queue is full."""
    # Config limit exists in pv_config.h, tagged [ASSUMPTION], matching pv_log_logic.h default
    cfg_text = (logger_sim.SRC / "pv_config.h").read_text(encoding="utf-8")
    hdr_text = (logger_sim.SRC / "pv_log_logic.h").read_text(encoding="utf-8")
    assert "constexpr uint32_t EVENT_FLUSH_BUDGET_MS = 1000;" in cfg_text
    assert "[ASSUMPTION]" in cfg_text.split("EVENT_FLUSH_BUDGET_MS")[1].splitlines()[0]
    assert "#define PVLOG_EVENT_BUDGET_MS 1000u" in hdr_text

    # 1. Very slow card (3 s/write): 21 queued events (16 kept + 5 missed) drain 1 per row
    rig = logger_sim.Rig()
    rig.sd_write_ms = 3000
    sim = logger_sim.Sim(rig)
    for k in range(21):
        sim.so.pvlog_event(sim.L, b"note", f"item {k}".encode())
    sim.run(1)
    assert sim.cycle_ms[0] < 10000  # sensors + 1 row (3 s) + 1 event (3 s), far below 30 s WDT
    assert sim.get("events") == 15  # 15 still waiting in RAM
    sim.run(17)
    assert max(sim.cycle_ms) < 10000
    assert sim.get("events") == 0
    events = sim.events()
    assert [d for e, d in events if e == "note"] == [f"item {k}" for k in range(16)]
    assert events[-1] == ("events_missed", "5 events not listed (queue full)")

    # 2. Moderately slow card (300 ms/write, 1000 ms budget): writes <= 3 events/row (<= 900 ms)
    rig2 = logger_sim.Rig()
    rig2.sd_write_ms = 300
    sim2 = logger_sim.Sim(rig2)
    for k in range(10):
        sim2.so.pvlog_event(sim2.L, b"note", f"m{k}".encode())
    sim2.run(1)
    assert sim2.get("events") == 7  # 3 drained (900 ms <= 1000 ms); 4th (1200 ms) deferred
    sim2.run(3)
    assert sim2.get("events") == 0
    assert [d for e, d in sim2.events() if e == "note"] == [f"m{k}" for k in range(10)]

    # 3. Store notices wait in S->notice while L->events is full, instead of being dropped
    rig3 = logger_sim.Rig()
    rig3.card_in = False
    sim3 = logger_sim.Sim(rig3)
    sim3.run(1)  # triggers sd_lost and buffers row 0 + sd_lost (2 records in ring)
    rig3.card_in = True
    rig3.sd_write_ms = 300  # flush_chunk drains the 2 records in one row -> emits sd_back + ring_flushed
    for k in range(16):
        sim3.so.pvlog_event(sim3.L, b"pad", f"p{k}".encode())
    sim3.run(8)
    ev_names = [e for e, _ in sim3.events()]
    assert "sd_back" in ev_names and "ring_flushed" in ev_names
    assert "events_missed" not in ev_names


@pytest.mark.parametrize("sd_ms", [400, 3000])
def test_waiting_events_keep_the_time_of_the_row_they_came_from(exe, tmp_path, sd_ms):
    """Events deferred to later rows on a slow card keep the uptime and UTC date/time of the
    row they came from (within 2 s), in unchanged FIFO order; boot events still get a date."""
    log = pc_board.Board(exe, tmp_path / f"sd_{sd_ms}").power_on(
        f"set utc0 {T0}",
        f"at 60500 sd_ms {sd_ms}",
        "at 60500 probes 0", "at 60500 env_ok 0", "at 60500 pyr_ok 0", "at 60500 hub_ok 0",
        "run 220000",
    )
    assert not log.board("watchdog reset")
    # Map each sensor to the commit start (~uptime + 800 ms sensors + sd_ms row write) of the
    # 3rd consecutive row where it failed (FAIL_REPORT_AFTER=3):
    # T1..T5 first fail at row 6 (during ds_convert after 60.5 s) -> reported at row 8;
    # pyr, env, hub first fail at row 7 -> reported at row 9.
    row_up = [int(f[19]) for f in made(log)]
    ev_row8, ev_row9 = row_up[8] + 800 + sd_ms, row_up[9] + 800 + sd_ms
    expected_row = {"T1": ev_row8, "T2": ev_row8, "T3": ev_row8, "T4": ev_row8, "T5": ev_row8,
                    "pyr": ev_row9, "env": ev_row9, "hub": ev_row9}
    ev_rows = [t.split(",", 4) for t in (tmp_path / f"sd_{sd_ms}" / "sd/events.csv").read_text().splitlines()[1:]]
    # Boot events all have a valid UTC date/time
    for ev in ev_rows[:6]:
        assert ev[0] == "2026-12-19" and ev[1] != "", ev
    fails = [ev for ev in ev_rows if ev[3] == "sensor_fail"]
    got_order = [ev[4].split()[0] for ev in fails]
    assert got_order == ["T1", "T2", "T3", "T4", "T5", "pyr", "env", "hub"]
    for ev in fails:
        sensor = ev[4].split()[0]
        ev_ms = int(ev[2])
        assert abs(ev_ms - expected_row[sensor]) <= 2000, (sd_ms, sensor, ev_ms, expected_row[sensor], ev)
        ev_utc = datetime.datetime.fromisoformat(f"{ev[0]} {ev[1]}+00:00").timestamp()
        assert abs(ev_utc - (T0 + ev_ms / 1000.0)) < 2.0, (sd_ms, sensor, ev)


def test_waiting_event_time_handles_millis_zero_and_reused_slots():
    """millis() == 0 is preserved as a valid deferred uptime (not overwritten by a later row),
    and a reused queue slot does not inherit the old slot's deferred timestamp."""
    rig = logger_sim.Rig()
    rig.convert_ms = 0
    rig.sd_write_ms = 3000
    sim = logger_sim.Sim(rig, scan_every=10 ** 6)
    sim.run(1)  # establish base_valid at BOOT_MS
    # Queue 2 events and run a commit where ev_start == 0 (49.7-day millis() rollover)
    sim.so.pvlog_event(sim.L, b"zero", b"first")
    sim.so.pvlog_event(sim.L, b"zero", b"second")
    rig.ms = (1 << 32) - rig.sd_write_ms  # after 3000 ms row write, ev_start wraps to 0
    row = logger_sim.Row()
    row.uptime_ms = rig.ms & 0xFFFFFFFF
    row.have_time, row.unix_s = 1, logger_sim.T0_UNIX + 10
    line = ctypes.create_string_buffer(400)
    sim.so.pvlog_commit(sim.L, sim.S, ctypes.byref(sim.sio), ctypes.byref(row), line, 400)
    assert sim.get("events") == 1  # "second" waited with ev_start == 0
    # Drain "second" 20 s later: must keep uptime_ms == 0, NOT 20000
    rig.ms = 20000
    row.uptime_ms = 20000
    sim.so.pvlog_commit(sim.L, sim.S, ctypes.byref(sim.sio), ctypes.byref(row), line, 400)
    zero_lines = [l.split(",", 4) for l in rig.card_lines("/events.csv")[1:] if ",zero," in l]
    assert [l[4] for l in zero_lines] == ["first", "second"]
    assert zero_lines[0][2] == "0" and zero_lines[1][2] == "0", zero_lines

    # Reuse all 16 slots on a fast card: a fresh event in a reused slot uses its own row's time
    rig.sd_write_ms = 5
    for k in range(18):
        sim.so.pvlog_event(sim.L, b"reuse", f"r{k}".encode())
        rig.ms = 50000 + k * 10000
        row.uptime_ms = rig.ms
        sim.so.pvlog_commit(sim.L, sim.S, ctypes.byref(sim.sio), ctypes.byref(row), line, 400)
    reuse_lines = [l.split(",", 4) for l in rig.card_lines("/events.csv")[1:] if ",reuse," in l]
    assert len(reuse_lines) == 18
    for k, l in enumerate(reuse_lines):
        assert abs(int(l[2]) - (50000 + k * 10000)) < 100, (k, l)


SENSORS = {"env_ok": {7: (20, 0.01)}, "pyr_ok": {9: (100, 0.2)}, "hub_ok": {10: (10, 0.002), 11: (1, 0.001)},
           "probes": {2: (30, 0.01), 6: (30.4, 0.01)}}       # column: (shift, scale) of the wave


@pytest.mark.parametrize("seed", range(4))
def test_a_row_shows_the_right_value_or_none(exe, tmp_path, seed):
    """Sensors and the clock chip fail at random for 6 h."""
    r, end, commands, bad = random.Random(seed), 6 * HOUR, [], collections.defaultdict(list)
    for name in [*SENSORS, "rtc_ok", "rtc_valid"]:
        t = r.uniform(60, 1800)
        while t < end:
            back = t + math.exp(r.uniform(1, 8))
            commands += [f"at {t * 1000:.0f} {name} 0", f"at {back * 1000:.0f} {name} {5 if name == 'probes' else 1}"]
            bad[name].append((t, back))
            t = back + r.uniform(60, 3600)

    def works(name, s):                                      # None = it changes during this row
        if any(a - 1.5 < s < a + 0.1 or b - 1.5 < s < b + 0.1 for a, b in bad[name]):
            return None
        return not any(a <= s <= b for a, b in bad[name])
    log = pc_board.Board(exe, tmp_path).power_on(f"set utc0 {T0}", "set wave 1", *commands, f"run {end * 1000}")
    shown = collections.Counter()
    for f in made(log):
        s = int(f[19]) / 1000                                # since the start, which was at a full hour
        estimated = int(f[20]) >> STATUS_BITS["TIME_ESTIMATED"] & 1
        if f[0]:
            assert abs(datetime.datetime.fromisoformat(f"{f[0]} {f[1]}+00:00").timestamp() - T0 - s) < 2.1, f
        if works("rtc_ok", s) is not None and works("rtc_valid", s) is not None:
            assert bool(f[0]) == (works("rtc_valid", s) or not works("rtc_ok", s)), f
            assert estimated == (not works("rtc_ok", s)), f
        for name, columns in SENSORS.items():
            for column, (shift, scale) in columns.items():
                shown[name, bool(f[column])] += 1
                if works(name, s) is not None:
                    assert bool(f[column]) == works(name, s), (name, f)
                if f[column]:
                    off = (float(f[column]) - shift) / scale - s
                    assert abs((off + 1800) % 3600 - 1800) < 5, (name, f)
    assert len(shown) == 2 * len(SENSORS)                    # each was seen working and failing


# ---- random faults of the card, the flash and the supply ------------------------------------------------------
def storage_day(exe, folder, seed, hours=12):
    """Some boots with random faults of the card, one of its files, and the flash, each ended by a power cut or a
    reset, with a press of the button now and then. Returns (rows, presses, what broke the rules)."""
    r = random.Random(seed)
    board, now, left, lines, broken, cuts = pc_board.Board(exe, folder), T0 + r.randrange(86400), hours * HOUR, [], [], []
    ring_kb, room = r.choice([(1408, 4000), (128, 350)])     # the lines that the flash holds at least
    faulty = True
    while left > 0 or faulty:                                # the last boot is a healthy half hour
        faulty = left > 60
        length = min(left, math.exp(r.uniform(6, 10.6))) if faulty else 1800
        bad = collections.defaultdict(list)
        commands = [f"set utc0 {now}", "set wave 1", f"set seed {seed + 1}", f"set sd_cut {r.randint(0, 1)}",
                    f"set reset_reason {r.choice([1, 6, 9])}", f"set sd_ms {r.choice([5, 20, 80])}", f"set ring_kb {ring_kb}"]
        for name in ("sd_ok", "sd_write", "sd_bad", "ring_write", "ring_ok") if faulty else ():
            t = math.exp(r.uniform(1.6, 10))
            while t < length:
                back = t + math.exp(r.uniform(0, 9.3))
                day_file = f"{datetime.datetime.fromtimestamp(now + t, datetime.timezone.utc):%Y%m%d}"
                value = {"sd_write": r.choice([0, 0, 2, 3]), "sd_bad": r.choice([1, 2, day_file, day_file])}.get(name, 0)
                commands += [f"at {t * 1000:.0f} {name} {value}", f"at {back * 1000:.0f} {name} {int(name != 'sd_bad')}"]
                bad[name[:2]].append((t - 0.5, back + 0.5))
                t = back + math.exp(r.uniform(1.6, 10))
        t = r.uniform(5, 2000)
        while t < length - 5:
            commands += [f"at {t * 1000:.0f} button 1", f"at {t * 1000 + 150:.0f} button 0"]
            t += r.uniform(5, 2000)
        log = board.power_on(*commands, f"lose {length * 1000:.0f}", f"run {length * 1000 + 60000:.0f}")
        for ms, who, t in log:                               # a row is printed when it is stored
            sd, ring = (any(a <= ms / 1000 <= b for a, b in bad[x]) for x in ("sd", "ri"))
            if who == "|" and t.startswith(("# marker (", "# event: ")):     # these are printed just before
                lines.append((t.split(": ", 1)[1], None, sd and ring or ms / 1000 > length - 5, sd, ring, len(cuts)))
            for f in rows([t]) if who == "|" else ():
                lines.append((key(f), f, sd and ring, sd, ring, len(cuts)))
        cuts.append(now + length)
        left -= length if faulty else 60
        now += log[-1][0] // 1000 + r.randrange(1, 600)

    def pushed_out(k):
        """Did so many newer lines come, before ten good minutes in all, that the flash was full?"""
        left, good = room, 0
        for (*_, was_bad, boot), (*_, sd, ring, next_boot) in itertools.pairwise(lines[k:]):
            left -= 33 if was_bad or boot != next_boot else 1                # the next line starts a new file
            good += not (sd or ring)
            if left < 0 or good == 60:
                break
        return left < 0
    card = collections.defaultdict(set)
    for f in on_card(folder):                                # a second copy may say that it was stored in another way
        card[key(f)].add(",".join(x for k, x in enumerate(f) if k not in STORAGE))
        minute, second = int(f[1][3:5]), int(f[1][6:])
        for column, (shift, scale) in {10: (10, 0.002), 2: (30, 0.01)}.items():
            off = (float(f[column]) - shift) / scale - 60 * minute - second
            if abs((off + 1800) % 3600 - 1800) > 4:
                broken.append(f"not its value: {key(f)}")
    there = {t for p in (folder / "sd").glob("[em]*.csv") for t in p.read_text(errors="replace").splitlines()}
    broken += [f"lost: {line}" for k, (line, _, may_be, *_) in enumerate(lines)
               if line not in card and line not in there and not may_be and not pushed_out(k)]
    broken += [f"twice, not the same: {k}" for k, texts in card.items() if len(texts) > 1]
    broken += [f"never made: {k}" for k in card.keys() - {line[0] for line in lines} if not any(
        abs(datetime.datetime.fromisoformat(f"{k[0]} {k[1]}+00:00").timestamp() - t) < 4 for t in cuts)]   # not yet printed
    # and the analysis counts each line once
    df = ingest.read_logger(folder / "sd")
    if sorted(zip(df["date_utc"], df["time_utc"])) != sorted(k[:2] for k in card):
        broken.append("rows in the analysis")
    whole = {t[:23] for t in there if t.count(",") == 4 and t.endswith(",panel_cleaned") and ",marker_code," not in t}
    counted = [f"{t:%Y-%m-%d,%H:%M:%S.%f}"[:23] for t in ingest.read_markers(folder / "sd/markers.csv")[0]["t_utc"]]
    pressed = {line[0][:23] for line in lines if line[1] is None}
    if len(set(counted)) < len(counted) or not whole <= set(counted) <= pressed:
        broken.append("presses in the analysis")             # one of which only the first part was written counts too
    return sum(line[1] is not None for line in lines), len(whole), broken


@pytest.mark.filterwarnings("ignore:.*not complete rows")    # half lines of refused writes
def test_random_days_lose_no_line_that_card_or_flash_could_take(exe, tmp_path):
    """Two copies of a line are allowed after a reset while the flash refused writes: the analysis
    counts it once. PV_RANDOM_DAYS=100 for a longer hunt."""
    days = int(os.environ.get("PV_RANDOM_DAYS", 6))
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        got = list(pool.map(lambda s: storage_day(exe, tmp_path / str(s), s), range(days)))
    assert not {s: b[:5] for s, (*_, b) in enumerate(got) if b}
    assert sum(n for n, *_ in got) > 4000 * days and sum(n for _, n, _ in got) > 20 * days
