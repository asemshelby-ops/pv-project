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
import math
import os
import random
import subprocess
import sys

import pytest

from control import clib
from data.schema import LOGGER_N_COLUMNS, STATUS_BITS
from firmware.tools import logger_sim, pc_board

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

RETRY, BUFFERED = 1 << STATUS_BITS["SD_RETRY"], 1 << STATUS_BITS["SD_BUFFERED"]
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


@pytest.mark.parametrize("fault", ["ring_write", "ring_ok"])
def test_a_flash_that_refuses_a_line_costs_that_line_only(run, fault):
    """The card is out, 100 rows wait, and for 25 s the flash takes nothing or does not answer. Each
    refusal used to delete the 32 oldest waiting rows, as if the flash were full."""
    rows, card, events = run("run 60000", "set sd_ok 0", "run 1000000", f"set {fault} 0", "run 25000",
                             f"set {fault} 1", "run 600000", "set sd_ok 1", "run 600000")
    lost = [r for r in rows if r not in card]
    assert 2 <= len(lost) <= 3 and all(1060000 <= uptime <= 1087000 for _, _, uptime in lost)
    assert [r for r in rows if r not in lost] == card and len(lost) <= given_up(events) <= len(lost) + 2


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
    assert len(made_) - len(on_the_card) == sum(s + 440 > 5000 for s in starts[:-1]) > 0   # PVSTORE_REC_MAX
    assert on_the_card == [t for t in made_ if t in set(on_the_card)]
    assert ("ring_error", "a buffer file could not be counted: copied as far as it can be read") in boots[1].events()
    assert max(int(r["ring_rows"]) for r in boots[1].rows) < 100 and {r["ring_dropped"] for r in boots[1].rows} == {"0"}
    assert ("ring_flushed", "0 given up") in [(e, text.split("; ")[-1]) for e, text in boots[1].events()]


class OneFault(logger_sim.Rig):
    """Storage call number `at` goes wrong, once: it reports a failure with "none", "half" or "all" of its work
    done. With stop=True the board stops there: the calls after it do nothing until the next boot."""

    NO = {"sd_mount": 0, "sd_size": -2, "sd_append": 0, "sd_tail": -1, "fs_range": -1, "fs_size": -1, "fs_append": 0,
          "fs_read": -1, "fs_lines": -1, "fs_remove": 0, "fs_save": 0, "fs_load": -1, "fs_free": -1}
    DONE = {"sd_append": ("none", "half", "all"), "fs_append": ("none", "half", "all"), "fs_remove": ("none", "all"),
            "fs_save": ("none", "all")}

    def __init__(self, at=-1, done="none", stop=False):
        super().__init__()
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


@pytest.mark.parametrize("stop", [False, True], ids=["fails", "the board stops"])
def test_one_fault_at_every_storage_call_of_an_outage(stop):
    healthy = OneFault()
    made_, on_the_card, told, _ = card_outage(healthy)
    assert sorted(made_) == sorted(on_the_card) and not told and set(healthy.calls) >= {"fs_lines", "fs_remove", "fs_load", "sd_tail"}
    wrong = []
    for at, name in enumerate(healthy.calls):
        for done in OneFault.DONE.get(name, ("none",)):
            made_, on_the_card, told, at_the_stop = card_outage(OneFault(at, done, stop))
            lost = set(made_) - set(on_the_card) - {at_the_stop}
            # only a line that the flash refuses while the card is away may be lost, and it is told
            if len(lost) > (name == "fs_append" and not stop) or len(lost) > told or len(on_the_card) > len(set(on_the_card)):
                wrong.append((at, name, done, len(lost), told, len(on_the_card) - len(set(on_the_card))))
    assert not wrong, f"{len(wrong)} of {len(healthy.calls)} calls: {wrong[:5]}"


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


MOUNT = r"""
#include <cstdio>
#include <cstdlib>
#include "pv_flashring.h"
int main(int, char **v) {
  LittleFS.fails = atoi(v[1]);
  PvFlashRing().begin();
  printf("%d", LittleFS.formats);
}
"""
LITTLEFS_H = """
#pragma once
#include <cstddef>
struct FakeLittleFS {
  int fails = 0, formats = 0;
  bool begin(bool format) { return format ? (formats++, true) : fails-- <= 0; }
  size_t totalBytes() { return 0; }
  size_t usedBytes() { return 0; }
};
inline FakeLittleFS LittleFS;
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the driver uses the mkdir() of the ESP32")
def test_one_failed_mount_does_not_format_the_flash(tmp_path):
    """Formatting erases the rows that wait. It is for a flash without a file system (first boot)."""
    (tmp_path / "main.cpp").write_text(MOUNT)
    (tmp_path / "LittleFS.h").write_text(LITTLEFS_H)
    (tmp_path / "Arduino.h").write_text("#include <cmath>\n#include <cstdint>\n#include <cstdio>\n#include <cstring>\n")
    pc_board.run([pc_board.find_gxx(), "-std=c++17", f"-I{tmp_path}", f"-I{pc_board.SRC}",
                  str(tmp_path / "main.cpp"), str(pc_board.SRC / "pv_flashring.cpp"), "-o", str(tmp_path / "mount")])
    formats = [subprocess.run([str(tmp_path / "mount"), str(n)], capture_output=True, text=True).stdout for n in (0, 1, 2)]
    assert formats == ["0", "0", "1"]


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
    """Some boots with random faults of the card and the flash, each ended by a power cut or a reset.
    Returns (rows, what broke the rules)."""
    r = random.Random(seed)
    board, now, left, all_rows, broken = pc_board.Board(exe, folder), T0 + r.randrange(86400), hours * HOUR, [], []
    while left > 0 or not all_rows or all_rows[-1][2]:       # the last boot is a healthy half hour
        length = min(left, math.exp(r.uniform(6, 10.6))) if left > 60 else 1800
        bad = collections.defaultdict(list)
        commands = [f"set utc0 {now}", "set wave 1", f"set seed {seed + 1}", f"set sd_cut {r.randint(0, 1)}",
                    f"set reset_reason {r.choice([1, 6, 9])}", f"set sd_ms {r.choice([5, 20, 80])}"]
        for name in ("sd_ok", "sd_write", "ring_write") if left > 60 else ():
            t = math.exp(r.uniform(1.6, 10))
            while t < length:
                back = t + math.exp(r.uniform(0, 9.3))
                value = r.choice([0, 0, 2, 3]) if name == "sd_write" else 0
                commands += [f"at {t * 1000:.0f} {name} {value}", f"at {back * 1000:.0f} {name} 1"]
                bad[name[:2]].append((t - 0.5, back + 0.5))
                t = back + math.exp(r.uniform(1.6, 10))
        log = board.power_on(*commands, f"lose {length * 1000:.0f}", f"run {length * 1000 + 60000:.0f}")
        for ms, who, t in log:                               # a row is printed when it is stored
            for f in rows([t]) if who == "|" else ():
                both = all(any(a <= ms / 1000 <= b for a, b in bad[x]) for x in ("sd", "ri"))
                all_rows.append((f, both, left > 60))
        left -= length if left > 60 else 60
        now += log[-1][0] // 1000 + r.randrange(1, 600)
    card = collections.defaultdict(set)
    for f in on_card(folder):
        card[key(f)].add(",".join(f))
        minute, second = int(f[1][3:5]), int(f[1][6:])
        for column, (shift, scale) in {10: (10, 0.002), 2: (30, 0.01)}.items():
            off = (float(f[column]) - shift) / scale - 60 * minute - second
            if abs((off + 1800) % 3600 - 1800) > 4:
                broken.append(f"not its value: {key(f)}")
    broken += [f"lost: {key(f)}" for f, may_be, _ in all_rows if key(f) not in card and not may_be]
    broken += [f"twice, not the same: {k}" for k, texts in card.items() if len(texts) > 1]
    broken += [f"never made: {k}" for k in card.keys() - {key(f) for f, _, _ in all_rows}]
    return len(all_rows), broken


def test_random_days_lose_no_row_that_card_or_flash_could_take(exe, tmp_path):
    """Two copies of a row are allowed after a reset while the flash refused writes: analysis/ingest.py
    drops exact copies. PV_RANDOM_DAYS=100 for a longer hunt."""
    days = int(os.environ.get("PV_RANDOM_DAYS", 6))
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        got = list(pool.map(lambda s: storage_day(exe, tmp_path / str(s), s), range(days)))
    assert not {s: b[:5] for s, (_, b) in enumerate(got) if b}
    assert sum(n for n, _ in got) > 4000 * days
