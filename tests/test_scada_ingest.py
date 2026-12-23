"""SCADA ingest: logger files -> historian. Old and new row formats, files that grow,
restarts, rows without RTC time, markers, serial lines. All data is synthetic
(analysis/fake_logger.py writes the files exactly as the logger does)."""
import calendar

import pytest

from analysis import fake_logger
from analysis import ingest as offline
from data import synth
from data.schema import STATUS_BITS
from scada import historian, model, notify, replay
from scada.ingest import FolderIngest, RowParser, SerialIngest

BIT = {name: 1 << bit for name, bit in STATUS_BITS.items()}
NEW_HEADER = ",".join(model.FORMAT_NEW)


@pytest.fixture(scope="module")
def days():
    return synth.generate(seed=3, n_days=2, hard=False)[0]


@pytest.fixture
def conn():
    c = historian.connect(":memory:")
    yield c
    c.close()


HEAD = 2      # lines before the first row of a CSV v2 day file: version line + header


def _edit(folder, row, **cells):
    """Overwrite cells of data row `row` (0 = first row) in the first day file."""
    f = sorted(folder.glob("2*.csv"))[0]
    lines = f.read_text().splitlines()
    h = next(k for k, line in enumerate(lines) if line.startswith("date,"))   # the header line
    header = lines[h].split(",")
    values = lines[h + 1 + row].split(",")
    for name, value in cells.items():
        values[header.index(name)] = str(value)
    lines[h + 1 + row] = ",".join(values)
    f.write_text("\n".join(lines) + "\n")


def _count(conn, table="samples"):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _times(conn):
    return [r[0] for r in conn.execute("SELECT t_utc FROM samples ORDER BY t_utc")]


def _offline_times(folder):
    return [int(t.timestamp()) for t in offline.read_logger(folder)["t_utc"]]


# --- formats ----------------------------------------------------------------------------------

def test_new_format_gives_the_rows_of_the_offline_loader(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path)
    assert FolderIngest(conn, tmp_path).poll()["rows"] == len(days)
    assert _times(conn) == _offline_times(tmp_path)
    r = dict(conn.execute("SELECT * FROM samples ORDER BY t_utc LIMIT 1").fetchone())
    first = days.iloc[0]
    assert r["T1"] == first["T1"] and r["irradiance"] == first["irradiance"]
    assert r["time_source"] == "rtc" and r["source"].endswith(".csv")
    assert r["wind"] is None and r["D"] is None and r["p"] is None   # "NaN" / empty -> NULL
    assert (r["alarm"], r["load_mode"], r["sweep_id"], r["uptime_ms"], r["status"]) == \
        (0, "none", 0, 5000, 0)


def test_old_format_loads_with_the_five_columns_not_recorded(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path, extra_columns=False)
    assert FolderIngest(conn, tmp_path).poll()["rows"] == len(days)
    r = conn.execute("SELECT COUNT(status), COUNT(load_mode), COUNT(uptime_ms), COUNT(alarm), "
                     "COUNT(T1) FROM samples").fetchone()
    assert tuple(r) == (0, 0, 0, len(days), len(days))


def test_old_and_new_files_in_one_folder_give_the_same_measurements(days, tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    fake_logger.write_logger_files(days, old, extra_columns=False)
    fake_logger.write_logger_files(days, new)
    got = []
    for folder in (old, new):
        c = historian.connect(":memory:")
        FolderIngest(c, folder).poll()
        got.append(c.execute("SELECT t_utc, T1, T5, T_ambient, irradiance, power, alarm "
                             "FROM samples ORDER BY t_utc").fetchall())
    assert [tuple(r) for r in got[0]] == [tuple(r) for r in got[1]]


def test_bare_schema_file_loads(tmp_path, conn):
    (tmp_path / "20261115.csv").write_text(
        ",".join(model.FORMAT_SCHEMA) + "\n"
        "2026-11-15,03:00:00,20,21,22,23,24,25.5,40,800,17.9,5.1,91.3,1.5\n")
    assert FolderIngest(conn, tmp_path).poll()["rows"] == 1
    r = dict(conn.execute("SELECT * FROM samples").fetchone())
    assert r["wind"] == 1.5 and r["alarm"] is None and r["status"] is None


def test_new_rows_under_an_old_header_are_read_by_their_own_field_count(tmp_path, conn):
    """An old file that newer firmware goes on writing: 16-column header, 21-column rows."""
    old = "2026-11-15,03:00:00,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,,0"
    new = "2026-11-15,03:00:10,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,0.4,2,NaN,none,0,9000,32"
    (tmp_path / "20261115.csv").write_text("\n".join([",".join(model.FORMAT_OLD), old, new]) + "\n")
    assert FolderIngest(conn, tmp_path).poll()["rows"] == 2
    rows = conn.execute("SELECT status, alarm, p FROM samples ORDER BY t_utc").fetchall()
    assert [tuple(r) for r in rows] == [(None, 0, None), (32, 2, 0.4)]


def test_older_format_rows_under_a_newer_header_are_accepted_and_cutoff_lines_stay_bad(
        tmp_path, conn):
    """Complete rows of an older CSV format (matching model.FORMATS with valid date & time)
    load under a newer header; cut-off lines or untimed shorter rows stay bad."""
    v7_header = ",".join(model.FORMAT_V7)
    # Complete rows of older formats: 14 (schema), 16 (old), 21 (new), 41 (v2)
    r14 = "2026-11-15,03:00:00,20,21,22,23,24,25,40,800,17.9,5.1,91.3,1.5"
    r16 = "2026-11-15,03:00:10,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,0.2,1"
    r21 = "2026-11-15,03:00:20,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,0.4,2,NaN,controller,0,25000,0"
    r41 = (r21.replace("03:00:20", "03:00:30").replace("25000", "35000")
           + ",25.0,,800,0" + ",0" * 13 + ",0,0,900")
    assert (len(r14.split(",")), len(r16.split(",")), len(r21.split(",")), len(r41.split(","))) == \
        (14, 16, 21, 41)
    # Cut-off / invalid shorter lines: non-format width (15, 25), older width without date/time,
    # older width with cut-off time
    cut_15 = ",".join(r21.split(",")[:15])                        # 15 cols: not in FORMATS
    cut_25 = ",".join(r41.split(",")[:25])                        # 25 cols: not in FORMATS
    untimed_21 = "," + r21[len("2026-11-15,03:00:20"):]           # 21 cols, empty date & time
    bad_time_16 = r16.replace("03:00:10", "03:00")                # 16 cols, cut-off time
    (tmp_path / "20261115.csv").write_text("\n".join([
        v7_header, r14, r16, r21, r41, cut_15, cut_25, untimed_21, bad_time_16,
    ]) + "\n")

    assert FolderIngest(conn, tmp_path).poll()["rows"] == 4
    rows = conn.execute(
        "SELECT wind, alarm, status, T6, bat_V, probe_flag FROM samples ORDER BY t_utc"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (1.5, None, None, None, None, None),
        (None, 1, None, None, None, None),
        (None, 2, 0, None, None, None),
        (None, 2, 0, 25.0, None, None),
    ]
    state = conn.execute("SELECT state_json FROM ingest_files").fetchone()[0]
    assert '"bad_lines": 4' in state



def test_comments_repeated_headers_and_broken_lines_are_not_rows(tmp_path, conn):
    good = "2026-11-15,03:00:{:02d},20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,,0,NaN,none,0,{},0"
    (tmp_path / "20261115.csv").write_text("\n".join([
        NEW_HEADER, good.format(0, 5000), "# status: RTC=ok;", NEW_HEADER, "",
        "2026-11-15,03:00:10,20,21",                              # cut short by a power loss
        good.format(20, 25000).replace("800", "8x0"),             # not a number
        good.format(30, 35000)]) + "\n")
    assert FolderIngest(conn, tmp_path).poll()["rows"] == 2
    state = conn.execute("SELECT state_json FROM ingest_files").fetchone()[0]
    assert '"bad_lines": 2' in state


def test_sweep_and_log_files_in_the_folder_are_ignored(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path)
    (tmp_path / "SW20261115.csv").write_text("sweep_id,k,D,V,I\n1,0,0.02,21.4,0.5\n")
    (tmp_path / "load_log.csv").write_text("date,time,uptime_ms,event\n")
    assert FolderIngest(conn, tmp_path).poll()["rows"] == len(days)


# --- files that grow, restarts, duplicates --------------------------------------------------------

def test_a_growing_file_is_read_once_and_only_in_complete_lines(days, tmp_path, conn):
    src = tmp_path / "src"
    fake_logger.write_logger_files(days, src)
    text = sorted(src.glob("2*.csv"))[0].read_text()
    lines = text.splitlines(keepends=True)
    live = tmp_path / "live"
    live.mkdir()
    f, ingest = live / "20261115.csv", FolderIngest(conn, live)
    f.write_text("".join(lines[:HEAD + 10]) + lines[HEAD + 10][:30])   # 10 rows + half a row
    assert ingest.poll()["rows"] == 10
    assert ingest.poll()["rows"] == 0                            # nothing new
    f.write_text("".join(lines[:HEAD + 20]))                     # the file grew
    assert ingest.poll()["rows"] == 10
    assert _count(conn) == 20


def test_a_restart_goes_on_where_the_last_run_stopped(days, tmp_path):
    db = tmp_path / "h.sqlite"
    src = tmp_path / "src"
    fake_logger.write_logger_files(days, src)
    lines = sorted(src.glob("2*.csv"))[0].read_text().splitlines(keepends=True)
    live = tmp_path / "live"
    live.mkdir()
    (live / "20261115.csv").write_text("".join(lines[:HEAD + 100]))
    c = historian.connect(db)
    assert FolderIngest(c, live).poll()["rows"] == 100
    c.close()
    (live / "20261115.csv").write_text("".join(lines[:HEAD + 150]))
    c = historian.connect(db)                                    # the service was restarted
    assert FolderIngest(c, live).poll()["rows"] == 50            # header remembered, no re-read
    assert _count(c) == 150
    c.close()


def test_the_same_rows_from_a_second_source_are_not_stored_twice(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path)
    FolderIngest(conn, tmp_path).poll()
    serial = SerialIngest(conn, "COM9")
    for line in sorted(tmp_path.glob("2*.csv"))[0].read_text().splitlines()[:50]:
        serial.handle_line(line, wall=1.0)
    assert _count(conn) == len(days)


def test_a_file_replaced_by_a_shorter_one_is_read_from_the_start(tmp_path, conn):
    row = "2026-11-{:02d},03:00:00,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,,0"
    f, ingest = tmp_path / "20261115.csv", FolderIngest(conn, tmp_path)
    f.write_text("\n".join([",".join(model.FORMAT_OLD), row.format(15), row.format(16)]) + "\n")
    assert ingest.poll()["rows"] == 2
    f.write_text("\n".join([",".join(model.FORMAT_OLD), row.format(17)]) + "\n")
    assert ingest.poll()["rows"] == 1


# --- rows without RTC time ------------------------------------------------------------------------

def test_rows_without_rtc_time_are_timed_from_uptime_like_the_offline_loader(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path)
    reference = _offline_times(tmp_path)
    for row in (100, 101, 102):
        _edit(tmp_path, row, date="", time="", status=BIT["RTC_INVALID"] | BIT["DET_SKIPPED"])
    assert FolderIngest(conn, tmp_path).poll()["rows"] == len(days)
    assert _times(conn) == reference == _offline_times(tmp_path)
    src = [r[0] for r in conn.execute("SELECT time_source FROM samples ORDER BY t_utc "
                                      "LIMIT 5 OFFSET 99")]
    assert src == ["rtc", "uptime", "uptime", "uptime", "rtc"]
    assert _count(conn, "unplaced_rows") == 0


def test_untimed_rows_right_after_a_reboot_wait_for_the_next_timed_row(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path)
    reference = _offline_times(tmp_path)
    for row in range(200, 230):                                  # the board restarts at row 200
        _edit(tmp_path, row, uptime_ms=3000 + 10000 * (row - 200))
    for row in (200, 201):                                       # ... and has no time at first
        _edit(tmp_path, row, date="", time="", status=BIT["RTC_INVALID"])
    full = sorted(tmp_path.glob("2*.csv"))[0]
    lines = full.read_text().splitlines(keepends=True)
    ingest = FolderIngest(conn, tmp_path)
    full.write_text("".join(lines[:HEAD + 202]))                 # up to the second untimed row
    ingest.poll()
    assert _count(conn, "unplaced_rows") == 2                    # kept, waiting
    full.write_text("".join(lines))                              # the timed rows arrive
    ingest.poll()
    assert _count(conn, "unplaced_rows") == 0
    assert _times(conn) == reference                             # not taken from the old boot
    assert conn.execute("SELECT COUNT(*) FROM samples WHERE time_source = 'uptime'"
                        ).fetchone()[0] == 2


def test_rows_that_cannot_be_timed_are_kept_and_counted_not_hidden(days, tmp_path, conn):
    fake_logger.write_logger_files(days, tmp_path, extra_columns=False)
    _edit(tmp_path, 50, date="", time="")                        # old file: no uptime_ms
    blank = "," * 15 + f"0,NaN,none,0,{{}},{BIT['RTC_INVALID']}"
    (tmp_path / "nodate.csv").write_text(
        "\n".join([NEW_HEADER, blank.format(5000), blank.format(15000)]) + "\n")
    assert FolderIngest(conn, tmp_path).poll()["rows"] == len(days) - 1
    assert _count(conn, "unplaced_rows") == 3
    with pytest.warns(UserWarning):
        assert len(offline.read_logger(tmp_path)) == _count(conn)    # same as the offline loader


# --- markers --------------------------------------------------------------------------------------

def test_markers_file_with_and_without_time(tmp_path, conn):
    f, ingest = tmp_path / "markers.csv", FolderIngest(conn, tmp_path)
    f.write_text("date,time,millis\n2026-11-15,03:10:00.137,160137\n,,220411\n")
    assert ingest.poll()["markers"] == 2
    with open(f, "a") as fh:
        fh.write("2026-11-15,07:15:30.411,280822\n")
    assert ingest.poll()["markers"] == 1
    rows = [tuple(r) for r in conn.execute("SELECT t_utc_ms, millis FROM markers ORDER BY millis")]
    day = calendar.timegm((2026, 11, 15, 0, 0, 0)) * 1000
    assert rows == [(day + (3 * 60 + 10) * 60000 + 137, 160137), (None, 220411),
                    (day + ((7 * 60 + 15) * 60 + 30) * 1000 + 411, 280822)]


def test_the_replay_of_a_day_in_two_files_has_every_press(days, tmp_path):
    """The logger writes from 09:00 to 10:00 UTC to the second file: the card refused the first. Then it starts again."""
    fake_logger.write_logger_files(days, tmp_path)
    f = sorted(tmp_path.glob("2*.csv"))[0]
    lines = f.read_text().splitlines()
    second = [x for x in lines[HEAD:] if "09:00:00" <= x.split(",")[1] < "10:00:00"]
    f.write_text("\n".join(x for x in lines if x not in second) + "\n")
    f.with_name(f"{f.stem}_2.csv").write_text("\n".join(lines[:HEAD] + second) + "\n")
    for other in sorted(tmp_path.glob("2*.csv"))[2:]:
        other.unlink()
    day = second[0].split(",")[0]
    head, *presses = "date,time,millis,code,meaning", *(f"{day},{t}.500,{k},1,panel_cleaned" for k, t in enumerate(
        ("03:30:00", "09:30:00", "14:30:00", "23:30:00")))
    (tmp_path / "markers.csv").write_text("\n".join([head, presses[0]]) + "\n")
    (tmp_path / "markers_2.csv").write_text("\n".join([head, *presses[1:]]) + "\n")
    lines, headers = replay.load(tmp_path)
    assert [x for _, name, x in lines if name.startswith("markers")] == presses[:3]     # 23:30: after the last row
    assert sum(name[0] == "2" for _, name, _ in lines) == days["date"].value_counts().iloc[0] and len(headers) == 4


def test_the_daily_message_tells_of_a_damaged_file(conn):
    historian.insert_event(conn, {"t_utc": 1000, "uptime_ms": 5000, "event": "file_bad", "source": "events.csv", "ingested_wall": 1000,
                                  "detail": "/markers.csv refused every line: they go to /markers_2.csv now"})
    assert notify.sd_lines(conn, 2000)[1] == "SD events in the last 24 h: file_bad 1"


# --- serial ---------------------------------------------------------------------------------------

def test_serial_lines_status_messages_rows_and_markers(conn):
    s = SerialIngest(conn, "COM9")
    row = "{},20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,,0,NaN,none,0,{},{}"
    assert s.handle_line("# PV Phase 0 logger. NASIM-GBT ...\r\n", wall=10.0) == "skip"
    assert s.handle_line(NEW_HEADER + "\r\n", wall=10.0) == "skip"
    assert s.handle_line(row.format("2026-11-15,03:00:00", 5000, 0) + "\r\n", wall=11.0) == "row"
    assert s.handle_line("# marker (load off): 2026-11-15,03:00:05.250,10250\r\n",
                         wall=12.0) == "marker"
    assert s.handle_line("# marker: ,,20250\r\n", wall=13.0) == "marker"
    assert _count(conn) == 1 and _count(conn, "markers") == 2
    assert conn.execute("SELECT note FROM markers WHERE millis = 10250").fetchone()[0] == "load off"


def test_serial_joined_after_boot_reads_rows_without_a_header(conn):
    s = SerialIngest(conn, "COM9")
    line = "2026-11-15,03:00:00,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,0.7,5,0.46,hold,7,5000,32"
    assert s.handle_line(line, wall=1.0) == "row"
    r = dict(conn.execute("SELECT * FROM samples").fetchone())
    assert (r["alarm"], r["load_mode"], r["D"], r["status"], r["source"]) == \
        (5, "hold", 0.46, 32, "serial:COM9")


def test_serial_row_without_rtc_time_takes_the_pc_clock(conn):
    s = SerialIngest(conn, "COM9")
    line = f",,20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,,0,NaN,none,0,5000,{BIT['RTC_INVALID']}"
    assert s.handle_line(line, wall=1794538800.6) == "row"
    r = conn.execute("SELECT t_utc, time_source FROM samples").fetchone()
    assert tuple(r) == (1794538800, "pc")


def test_parser_counts_boots_from_falls_of_uptime():
    p = RowParser("x")
    row = "2026-11-15,03:00:{:02d},20,21,22,23,24,25,40,800,17.9,5.1,91.3,NaN,,0,NaN,none,0,{},0"
    anchors = [p.parse(row.format(s, up), 0.0)[2]
               for s, up in ((0, 5000), (10, 15000), (20, 3000), (30, 13000))]
    assert anchors == [True, False, True, False] and p.boot_no == 1


def test_old_historian_unplaced_rows_missing_new_columns_place_as_null(tmp_path, conn):
    """An unplaced_rows JSON written by an older SCADA version lacks newer SAMPLE_COLUMNS
    (e.g. T6, T7, bat_V, T_encl, probe_flag, ds_sentinel). Placing it must fill missing
    columns with NULL instead of crashing sqlite3.executemany."""
    import json

    old_keys = [c for c in historian.SAMPLE_COLUMNS
                if c not in ("T6", "T7", "bat_V", "T_encl", "probe_flag", "ds_sentinel")]
    old_row = dict.fromkeys(old_keys)
    old_row.update({
        "T1": 40.0, "T2": 41.0, "T3": 42.0, "T4": 43.0, "T5": 44.0,
        "T_ambient": 28.0, "humidity": 35.0, "irradiance": 800.0,
        "uptime_ms": 5000, "status": BIT["RTC_INVALID"],
        "load_mode": "controller", "source": "20261115.csv", "ingested_wall": 100.0,
    })
    conn.execute(
        "INSERT INTO unplaced_rows (source, boot_no, line_no, uptime_ms, row_json, ingested_wall) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ("20261115.csv", 0, 2, 5000, json.dumps(old_row), 100.0),
    )
    conn.commit()

    # Now a timed row of the same boot arrives, anchoring boot 0 and placing the waiting row
    timed = "2026-11-15,03:00:10,40,41,42,43,44,28,35,800,17.9,5.1,91.3,NaN,,0,NaN,controller,0,15000,0"
    (tmp_path / "20261115.csv").write_text("\n".join([NEW_HEADER, timed]) + "\n")
    FolderIngest(conn, tmp_path).poll(wall=200.0)

    assert _count(conn, "unplaced_rows") == 0
    rows = [dict(r) for r in conn.execute("SELECT * FROM samples ORDER BY t_utc")]
    assert len(rows) == 2
    placed = rows[0]
    assert placed["time_source"] == "uptime"
    assert placed["t_utc"] == calendar.timegm((2026, 11, 15, 3, 0, 0))
    assert placed["T1"] == 40.0 and placed["irradiance"] == 800.0
    for col in ("T6", "T7", "bat_V", "T_encl", "probe_flag", "ds_sentinel"):
        assert placed[col] is None

    # Direct insert_samples() with missing columns also fills NULL cleanly
    partial = {"t_utc": calendar.timegm((2026, 11, 15, 3, 0, 20)), "time_source": "rtc",
               "T1": 45.0, "source": "legacy", "ingested_wall": 201.0}
    assert historian.insert_samples(conn, [partial]) == 1
    got = dict(conn.execute("SELECT * FROM samples WHERE t_utc = ?", (partial["t_utc"],)).fetchone())
    assert got["T1"] == 45.0 and got["probe_flag"] is None and got["T6"] is None

