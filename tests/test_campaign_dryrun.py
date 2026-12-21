"""Campaign 1 readiness dry run (analysis/campaign_dryrun.py): one regression test per bug
the dry run found, then the dry run itself end to end on its five SYNTHETIC days.

Bugs found 2026-12-20 (all data synthetic):
  1. SCADA stored a DS18B20 power-on value (85.0 degC) as a real temperature: module
     temperature 85 degC on the HMI, no alarm (analysis/ingest.py already masked it).
  2. SCADA ignored the logger's own probe cross-check (probe_flag): a stuck probe raised
     no alarm.
  3. A torn SD write cut to the field count of an older format (14/16/21/41.. columns) was
     stored as a row, and then won over the complete copy the logger writes again.
  4. scada.replay crashed (UnicodeDecodeError) on a card with bytes that are not text.
  5. NUL bytes in front of a row (a card cluster after a power cut) lost the row in the
     SCADA and its RTC time in the analysis.
  6. The historian kept no battery, box temperature or probe flag, so the daily report
     made from it could not check them.
"""
import ctypes
import json

import pytest

from analysis import campaign_dryrun as dry
from analysis import daily_report
from analysis import ingest as offline
from data.schema import DS18B20_SENTINELS_C
from scada import historian, model, replay
from scada.ingest import FolderIngest, SerialIngest

V7 = model.FORMAT_V7
HEAD = "# nasim-logger-csv v7\r\n" + ",".join(V7) + "\r\n"


def _row(t, uptime, **cells):
    """One CSV v7 row as the logger writes it (values made up)."""
    v = dict.fromkeys(V7, "0")
    v.update(date="2026-12-22", time=t, T1="45.0000", T2="45.5000", T3="46.0000",
             T4="45.2500", T5="44.8750", T_ambient="29.10", humidity="32.00",
             irradiance="850", voltage="13.8000", current="4.9000", power="67.6200",
             wind="NaN", p="0.100000", D="NaN", load_mode="controller", uptime_ms=str(uptime),
             T6="25.0000", T7="", pyr_mV="850", bat_V="13.412", ctrl_mode="off",
             event_id="", arm="", T_encl="38.25", cycle_ms="900")
    v.update({k: str(x) for k, x in cells.items()})
    return ",".join(v[c] for c in V7)


def _file(tmp_path, rows, name="20261222.csv"):
    (tmp_path / name).write_bytes((HEAD + "".join(r + "\r\n" for r in rows)).encode("latin-1"))


@pytest.fixture
def conn():
    c = historian.connect(":memory:")
    yield c
    c.close()


# --- 1. DS18B20 sentinels --------------------------------------------------------------------

@pytest.mark.parametrize("sentinel", DS18B20_SENTINELS_C)
def test_scada_stores_a_ds18b20_reset_value_as_empty_and_raises_temp_sentinel(tmp_path, conn,
                                                                              sentinel):
    rows = [_row(f"09:00:{s:02d}", 5000 + 1000 * s) for s in (0, 10)]
    rows += [_row(f"09:00:{s:02d}", 5000 + 1000 * s, T3=f"{sentinel:.4f}") for s in (20, 30)]
    rows += [_row(f"09:00:{s:02d}", 5000 + 1000 * s) for s in (40, 50, 59)]
    _file(tmp_path, rows)
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    t3 = [r[0] for r in conn.execute("SELECT T3 FROM samples ORDER BY t_utc")]
    assert t3 == [46.0, 46.0, None, None, 46.0, 46.0, 46.0]
    assert conn.execute("SELECT MAX(ds_sentinel) FROM samples").fetchone()[0] == 1 << 2
    a = conn.execute("SELECT code, detail, cleared FROM alarms WHERE code = 'TEMP_SENTINEL'")\
        .fetchall()
    assert [tuple(x) for x in a] == [("TEMP_SENTINEL", "85 / -127 degC from: T3", 1)]
    row = historian.latest(conn)
    assert model.t_module({**row, "T3": None}) == pytest.approx((45 + 45.5 + 45.25 + 44.875) / 4)


def test_the_whole_bus_at_85_for_one_row_never_reaches_the_module_temperature(tmp_path, conn):
    cells = {f"T{k}": "85.0000" for k in range(1, 6)}
    _file(tmp_path, [_row("09:00:00", 5000), _row("09:00:10", 15000, **cells),
                     _row("09:00:20", 25000)])
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    assert conn.execute("SELECT MAX(T1), MAX(T5) FROM samples").fetchone()[:] == (45.0, 44.875)
    assert conn.execute("SELECT ds_sentinel FROM samples WHERE t_utc = "
                        "(SELECT MIN(t_utc) + 10 FROM samples)").fetchone()[0] == 31


# --- 2. probe_flag ---------------------------------------------------------------------------

def test_scada_raises_probe_fault_from_the_loggers_cross_check_and_clears_it(tmp_path, conn):
    flagged = (1 << 2) | (1 << 7)                       # T3_DEV and T3_STUCK
    rows = [_row(f"09:0{m}:00", 5000 + 60000 * m, probe_flag=flagged if 1 <= m <= 3 else 0)
            for m in range(6)]
    _file(tmp_path, rows)
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    a = conn.execute("SELECT detail, n_rows, cleared FROM alarms WHERE code = 'PROBE_FAULT'")\
        .fetchall()
    assert [tuple(x) for x in a] == [("probe_flag T3_DEV, T3_STUCK", 3, 1)]
    assert model.ALARM_BY_CODE["PROBE_FAULT"].priority <= 2       # goes to the phone


# --- 3. torn line vs older CSV format --------------------------------------------------------

@pytest.mark.parametrize("cut_to", [5, 10, 15, 18, 25, 35, 44])
def test_a_torn_line_not_matching_an_older_format_is_bad_so_the_full_copy_wins(
        tmp_path, conn, cut_to):
    full = _row("09:00:00", 32405000, status=256, sens_fail=4096, f_sd=1, probe_flag=0)
    parts = full.split(",")[:cut_to]
    parts[-1] = parts[-1][:-1]
    torn = ",".join(parts)                            # cut off by a power loss or torn write
    assert len(torn.split(",")) == cut_to and cut_to not in model.FORMATS
    _file(tmp_path, [torn, full, _row("09:00:10", 32415000)])
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    r = conn.execute("SELECT status, sens_fail, f_sd, uptime_ms FROM samples ORDER BY t_utc")\
        .fetchone()
    assert tuple(r) == (256, 4096, 1, 32405000)        # the complete copy is the one stored
    assert json.loads(conn.execute("SELECT state_json FROM ingest_files").fetchone()[0])[
        "bad_lines"] == 1


def test_a_complete_older_format_row_under_a_newer_header_is_accepted(tmp_path, conn):
    """Older complete CSV rows (known model.FORMATS width + valid date/time) under a v7 header."""
    old_21 = ",".join(_row("09:00:00", 5000, status=0).split(",")[:21])
    _file(tmp_path, [old_21, _row("09:00:10", 15000, probe_flag=4)])
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    got = conn.execute("SELECT uptime_ms, probe_flag FROM samples ORDER BY t_utc").fetchall()
    assert [tuple(r) for r in got] == [(5000, None), (15000, 4)]
    assert json.loads(conn.execute("SELECT state_json FROM ingest_files").fetchone()[0])[
        "bad_lines"] == 0


def test_a_row_longer_than_an_old_header_is_still_read_by_its_own_width(tmp_path, conn):
    """Columns are only ever appended: an old 21-column file continued by v7 firmware."""
    (tmp_path / "20261222.csv").write_text(",".join(model.FORMAT_NEW) + "\n"
                                           + _row("09:00:00", 5000, probe_flag=4) + "\n")
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    assert conn.execute("SELECT probe_flag, bat_V FROM samples").fetchone()[:] == (4, 13.412)


# --- 4. replay on a damaged card -------------------------------------------------------------

def test_replay_reads_a_card_with_bytes_that_are_not_text(tmp_path):
    rows = [_row("09:00:00", 5000), _row("09:00:10", 15000)]
    (tmp_path / "20261222.csv").write_bytes(HEAD.encode() + rows[0].encode() + b"\r\n"
                                            + b"\xff\xfe\x00\x13" * 20 + b"\r\n"
                                            + rows[1].encode() + b"\r\n")
    events, _ = replay.load(tmp_path)
    assert [e[2].split(",")[1] for e in events if e[2].startswith("2026")] == \
        ["09:00:00", "09:00:10"]


# --- 5. NUL padding --------------------------------------------------------------------------

def test_nul_bytes_in_front_of_a_row_lose_neither_the_row_nor_its_rtc_time(tmp_path, conn):
    rows = [_row("09:00:00", 5000), "\x00" * 512 + _row("09:00:10", 15000),
            _row("09:00:20", 25000)]
    _file(tmp_path, rows)
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    got = conn.execute("SELECT time_source FROM samples ORDER BY t_utc").fetchall()
    assert [r[0] for r in got] == ["rtc"] * 3
    df = offline.read_logger(tmp_path)
    assert len(df) == 3 and (df["time_source"] == "rtc").all()
    s = SerialIngest(historian.connect(":memory:"), "COMX")
    assert s.handle_line("\x00\x00" + rows[0], wall=1e9) == "row"


def test_interior_nul_bytes_are_rejected_as_bad_in_analysis_and_scada(tmp_path, conn):
    """Interior NULs can join two half-rows into one wrong row (e.g. T3=4.0 from 47.0 + 56.0).
    Only leading NULs may be stripped; any NUL inside a line marks it bad."""
    r1 = _row("09:00:00", 5000, T3="47.0000")
    r2 = _row("09:00:10", 15000, T3="47.0000")
    r3 = _row("09:00:20", 25000, T3="56.0000")
    # Join prefix of r2 ("...,4") + NULs + suffix of r3 (".0000,...") -> would splice T3=4.0000
    cut_a = r2.index("47.0000") + 1
    cut_b = r3.index("56.0000") + 2
    spliced = r2[:cut_a] + "\x00" * 16 + r3[cut_b:]
    assert spliced.replace("\x00", "").split(",")[4] == "4.0000"  # sanity: old code made T3=4.0

    _file(tmp_path, [r1, spliced, "\x00" * 512, "\x00" * 64 + r3])
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    got_t3 = [r[0] for r in conn.execute("SELECT T3 FROM samples ORDER BY t_utc")]
    assert got_t3 == [47.0, 56.0]
    state = json.loads(conn.execute("SELECT state_json FROM ingest_files").fetchone()[0])
    assert state["bad_lines"] == 1

    s = SerialIngest(historian.connect(":memory:"), "COMX")
    assert s.handle_line(spliced, wall=1e9) == "bad"
    assert s.handle_line(r1 + "\x00\x00", wall=1e9) == "bad"
    assert s.handle_line("\x00\x00" + r1, wall=1e9) == "row"

    with pytest.warns(UserWarning, match="1 lines in the logger files are not complete rows"):
        df = offline.read_logger(tmp_path)
    assert list(df["T3"]) == [47.0, 56.0]
    assert df.attrs["rows_malformed"] == 1



# --- 6. historian columns for the daily report -----------------------------------------------

def test_the_historian_keeps_battery_box_temperature_and_probe_flag(tmp_path):
    rows = [_row(f"{h:02d}:{m:02d}:00", 5000 + 60000 * (60 * (h - 3) + m), probe_flag=0)
            for h in range(3, 15) for m in range(0, 60, 5)]
    _file(tmp_path, rows)
    db = tmp_path / "h.sqlite"
    c = historian.connect(db)
    FolderIngest(c, tmp_path).poll(wall=1e9)
    c.close()
    df, _ = daily_report.load_historian(db)
    assert df["bat_V"].notna().all() and df["T_encl"].notna().all()
    assert (df["probe_flag"] == 0).all()


def test_an_old_historian_gets_the_new_columns_empty(tmp_path):
    db = tmp_path / "old.sqlite"
    c = historian.connect(db)
    c.execute("ALTER TABLE samples DROP COLUMN probe_flag")
    c.close()
    c = historian.connect(db)
    assert "probe_flag" in {r[1] for r in c.execute("PRAGMA table_info(samples)")}
    c.close()


# --- the dry run itself (the firmware's C code makes the files: needs gcc) -------------------

needs_gcc = pytest.mark.skipif(dry.ls.find_gcc() is None, reason="no gcc")


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    out, got = tmp_path_factory.mktemp("dryrun"), {}

    def get(scenario):
        if scenario not in got:
            made = dry.make_day(out / scenario / "sd_card", scenario)
            res = dry.run_pipeline(made["folder"], out / scenario / "pipeline", made["serial"],
                                   made["truth"])
            got[scenario] = (made, res)
        return got[scenario]
    return get


@needs_gcc
def test_the_synthetic_day_is_written_by_the_firmware_in_its_own_format(runs):
    made, _ = runs("good")
    folder = made["folder"]
    files = sorted(p.name for p in folder.glob("2*.csv"))
    assert files == ["20261221.csv", "20261222.csv"]                 # UTC rollover at 03:00 local
    header = dry.ls.lib().pvlog_header().decode()
    for name in files:
        data = (folder / name).read_bytes()
        assert data.startswith(b"# nasim-logger-csv v7\r\n" + header.encode() + b"\r\n")
        assert data.count(b"\n") == data.count(b"\r\n")              # CRLF, as println writes
    lines = [x for name in files for x in (folder / name).read_text().splitlines()
             if x[:4] == "2026"]
    assert len(lines) == 8640 and all(x.count(",") == len(V7) - 1 for x in lines)
    assert lines[1079].startswith("2026-12-21,23:59:50") and lines[1080].startswith(
        "2026-12-22,00:00:00")
    assert (folder / "events.csv").read_text().splitlines()[1].split(",")[3] == "boot"
    assert ",1,panel_cleaned" in (folder / "markers.csv").read_text()


@needs_gcc
def test_a_good_day_passes_every_stage_of_the_pipeline(runs):
    _, r = runs("good")
    assert not [k for k, v in r.items() if isinstance(v, dict) and "CRASH" in v]
    for src in ("scada_serial", "scada_folder"):
        assert r[src]["samples"] == 8640 and r[src]["unplaced"] == 0
        assert set(r[src]["alarms"]) <= {"DET_NASIM", "DET_THRESHOLD"}
    assert r["scada_folder"]["bad_lines"] == 0
    assert r["analysis_ingest"]["rows"] == 8640
    assert 0.5 < r["pvlib_baseline"]["p_ratio_median"] < 1.0       # PWM controller: not P_mp
    for rep in ("daily_report_folder", "daily_report_historian"):
        assert r[rep]["verdict"] == "GOOD" and r[rep]["pdf"] and r[rep]["complete"] == 1.0
        assert r[rep]["checks"]["Battery"] == "ok"
        assert r[rep]["spikes"]["by_cause"].get("non_irradiance") == 1   # the 14:20 wind lull


@needs_gcc
def test_a_missing_hour_raises_no_data_live_and_the_report_says_problem(runs, tmp_path):
    made, r = runs("missing_hour")
    assert "NO_DATA" in r["scada_serial"]["alarms"]
    assert r["scada_serial"]["samples"] == r["analysis_ingest"]["rows"] == 8640 - 360
    conn = dry.live_serial(tmp_path / "s.sqlite", made["serial"], 1797886800)
    j = conn.execute("SELECT event, t_wall FROM alarm_journal WHERE code = 'NO_DATA'").fetchall()
    conn.close()
    gap_start, gap_end = 1797928200, 1797931800               # 11:30 and 12:30 local, as UTC s
    assert [e for e, _ in j] == ["RAISED", "CLEARED"]
    assert gap_start + 50 <= j[0][1] <= gap_start + 70 and gap_end <= j[1][1] <= gap_end + 1
    assert r["daily_report_folder"]["verdict"] == "PROBLEM"


@needs_gcc
def test_a_probe_stuck_at_85_is_masked_and_alarmed_everywhere(runs):
    _, r = runs("stuck85")
    for src in ("scada_serial", "scada_folder"):
        assert r[src]["T_back_max"] < 60
        assert {"TEMP_SENTINEL", "PROBE_FAULT"} <= set(r[src]["alarms"])
    assert r["analysis_ingest"]["T_max"] < 60
    assert r["daily_report_folder"]["checks"]["Module back T1-T5"] == "bad"
    assert r["daily_report_historian"]["checks"]["Module back T1-T5"] == "bad"
    # 2026-12-21 rule: T3 out for 90 min -> 540 degraded rows on 4 probes, the detectors go on;
    # the one row with the whole bus at 85 has no good probe -> stopped (bridged, 1 < 5 rows)
    for rep in ("daily_report_folder", "daily_report_historian"):
        assert r[rep]["detector"]["degraded_rows"] == 540
        assert r[rep]["detector"]["probe_stopped_rows"] == 1


@needs_gcc
def test_a_damaged_card_crashes_nothing_and_loses_only_damaged_rows(runs):
    made, r = runs("corrupt")
    assert not [k for k, v in r.items() if isinstance(v, dict) and "CRASH" in v]
    assert r["scada_serial"]["samples"] == 8640                     # the live view was clean
    assert r["analysis_ingest"]["rows"] == 8639                     # only the 0xFF line lost
    # the historian also drops rows with a damaged date or number (by design, counted)
    assert r["scada_folder"]["samples"] == 8637 and r["scada_folder"]["bad_lines"] == 4
    assert "SD_ERROR" in r["scada_folder"]["alarms"]                # the torn write
    assert len(replay.load(made["folder"])[0]) > 8600


@needs_gcc
def test_the_midnight_rollover_with_the_card_out_and_a_reboot_keeps_every_row(runs):
    made, r = runs("midnight")
    for src in ("scada_serial", "scada_folder"):
        assert r[src]["samples"] == 8640 and r[src]["unplaced"] == 0
        assert {"SD_OUTAGE", "SD_ERROR"} <= set(r[src]["alarms"])
    assert r["analysis_ingest"]["rows"] == 8640
    assert r["analysis_ingest"]["attrs"]["rows_duplicate"] == 0
    day1 = (made["folder"] / "20261221.csv").read_text().splitlines()
    assert day1[-1].startswith("2026-12-21,23:59:50")              # ring rows went to their own day
    assert sum(x.startswith("2026-12-22") for x in day1) == 0
    ev = (made["folder"] / "events.csv").read_text()
    assert "reset=TASK_WDT" in ev
