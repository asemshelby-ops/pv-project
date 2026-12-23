"""Files of the SD card with damage: a part of the card that reads as noise, 0x00 or 0xFF, one wrong byte, or a line
that was cut off and is there whole too (a power cut, then the restart). No PC program may lose an undamaged line,
make one up or stop. Every number here is made up."""
import random

import pandas as pd
import pytest

from analysis import ingest
from control import analyze
from data.schema import CTRL_EVENTS_COLUMNS
from scada import historian, replay
from scada.ingest import FolderIngest
from tests.test_campaign_dryrun import HEAD, _row

SECTOR = {"noise": random.Random(1).randbytes(512), "0x00": b"\0" * 512, "0xFF": b"\xff" * 512}
CONTROL = [",".join(CTRL_EVENTS_COLUMNS)] + [
    f",2026-12-0{1 + k // 10},{5 + k % 10:02d}:{k:02d}:07,{1000 * k + 77},natural,,,,,,0.9500,850,12.600,controller,,,,,,lockout,,"
    if k % 3 == 2 else
    f"{k + 1},2026-12-0{1 + k // 10},{5 + k % 10:02d}:{k:02d}:07,{1000 * k + 77},natural,1,50,0,1,20261201,0.9500,850,12.600,"
    f"controller,60.0,1000,0.200,0.1000,done,,360.0,0.500" for k in range(40)]
MARKERS = ["date,time,millis,code,meaning"] + [
    f"2026-12-{1 + k // 4:02d},{4 + k % 4 * 3:02d}:{k * 17 % 60:02d}:{k * 23 % 60:02d}.{k * 137 % 1000:03d},"
    f"{25506127 + k * 21600123},{1 + k % 2},{('panel_cleaned', 'tank_refilled')[k % 2]}" for k in range(40)]


def card(folder, **files):
    for name, lines in files.items():
        data = lines if isinstance(lines, bytes) else "".join(line + "\r\n" for line in lines).encode()
        (folder / f"{name}.csv").write_bytes(data)
    return folder


def scada(folder, query, first=None):
    """What SCADA has of the folder. first = {file: lines} it had read before the files became what they are now."""
    conn, now = historian.connect(":memory:"), {f: f.read_bytes() for f in folder.glob("*.csv")}
    if first:
        card(folder, **first)
        FolderIngest(conn, folder).poll(wall=0)
        for f, data in now.items():
            f.write_bytes(data)
    FolderIngest(conn, folder).poll(wall=0)
    got = [tuple(r) for r in conn.execute(query)]
    conn.close()
    return got


# ---- /ctrl_events.csv ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("damage", SECTOR)
def test_a_damaged_part_of_the_control_events_hides_no_line(tmp_path, damage):
    """The whole lines are in the second part, which the logger starts when a file refuses its lines. The analysis
    stopped at the damaged ones."""
    want = analyze.read_events(card(tmp_path, ctrl_events=CONTROL))
    assert list(want["uptime_ms"]) == [line.split(",")[3] for line in CONTROL[1:]] and (want["event_id"] == "").sum() == 13
    good = (tmp_path / "ctrl_events.csv").read_bytes()
    for at in range(0, len(good) - 512, 61):
        card(tmp_path, ctrl_events=good[:at] + SECTOR[damage] + good[at + 512:], ctrl_events_2=CONTROL)
        pd.testing.assert_frame_equal(analyze.read_events(tmp_path), want)


@pytest.mark.parametrize("byte", [b'"', b",", b"\n", b"\0", b"\xff"])
def test_one_wrong_byte_costs_one_control_event_at_most(tmp_path, byte):
    good = "\r\n".join(CONTROL).encode()
    events = lambda e: {tuple(r) for r in e.astype(object).where(e.notna(), "").to_numpy()}
    want = events(analyze.read_events(card(tmp_path, ctrl_events=good)))
    for at in range(0, len(good), 13):
        got = analyze.read_events(card(tmp_path, ctrl_events=good[:at] + byte + good[at + 1:]))
        assert len(want - events(got)) <= 1 and len(got) <= 40, at


def test_a_control_event_that_was_cut_off_gets_no_other_time(tmp_path):
    true = set(analyze.read_events(card(tmp_path, ctrl_events=CONTROL[:6]))["t0"])
    for line in CONTROL[3], CONTROL[5]:                      # a skipped alarm and an event
        for n in range(len(line)):
            assert set(analyze.read_events(card(tmp_path, ctrl_events=[*CONTROL[:3], line[:n]]))["t0"]) <= true, line[:n]


def test_two_alarms_that_were_skipped_in_the_same_second_are_two(tmp_path):
    natural = CONTROL[3]
    events = analyze.read_events(card(tmp_path, ctrl_events=[*CONTROL, natural.replace("natural", "scheduled")]))
    assert ",natural," in natural and len(events) == 41


def test_the_control_analysis_says_why_it_has_nothing_to_show(tmp_path):
    card(tmp_path, **{"20261222": (HEAD + _row("09:00:00", 5000)).encode()}, ctrl_events=[CONTROL[0], CONTROL[3]])
    with pytest.raises(SystemExit, match="no control event has started yet .1 skipped"):
        analyze.run(tmp_path, tmp_path / "out")
    card(tmp_path, ctrl_events=CONTROL[:2])
    with pytest.raises(SystemExit, match="none of the 1 control events has rows"):
        analyze.run(tmp_path, tmp_path / "out")


# ---- day files -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("second_part, read_before", [(False, False), (True, False), (False, True)])
def test_a_row_that_was_cut_off_does_not_hide_the_whole_one(tmp_path, second_part, read_before):
    """Cut at some places it has as many cells as a row of an older format. SCADA took it for one and left the whole
    row out. (Cut before its last character it has all its cells, and an empty probe_flag: that one is kept.)"""
    before, row, after = _row("09:00:00", 5000), _row("09:00:10", 15000, status=256, f_sd=1), _row("09:00:20", 25000)
    query = f"SELECT {', '.join(c for c in historian.SAMPLE_COLUMNS if c not in ('source', 'ingested_wall'))} FROM samples"
    head = HEAD.removesuffix("\r\n").split("\r\n")
    want = scada(card(tmp_path, **{"20261222": [*head, before, row, after]}), query)
    assert len(want) == 3
    for n in range(1, len(row) - 1):
        if second_part:
            card(tmp_path, **{"20261222": [*head, before, row[:n]], "20261222_2": [*head, row, after]})
        else:
            card(tmp_path, **{"20261222": [*head, before, row[:n], *head, row, after]})
        assert scada(tmp_path, query, {"20261222": [*head, before]} if read_before else None) == want, n


def test_a_quote_sign_costs_its_own_cell_only(tmp_path):
    """At the start of a cell it began a text that ended nowhere, and the analysis stopped."""
    rows = [_row(f"09:00:{k:02d}", 1000 * k) for k in range(5, 60, 5)]
    rows[4] = rows[4].replace(",45.2500,", ',"5.2500,')
    df = ingest.read_logger(card(tmp_path, **{"20261222": (HEAD + "\r\n".join(rows)).encode()}))
    assert len(df) == len(rows) and df["T4"].isna().sum() == 1 and df["T5"].notna().all()


def test_the_files_of_three_cards_in_one_folder(tmp_path):
    """After a change of card both cards have a /markers.csv, and often a file of the same day: a name that is there
    already gets the next number (docs/paper/05 sec. 6). A third part was read by no program, and none said so."""
    head = HEAD.removesuffix("\r\n").split("\r\n")
    for k, part in enumerate(("", "_2", "_3")):
        card(tmp_path, **{f"20261222{part}": [*head, _row(f"09:00:{k}0", 5000 + 10000 * k)],
                          f"markers{part}": MARKERS[:1] + MARKERS[1 + k::3],
                          f"ctrl_events{part}": CONTROL[:1] + CONTROL[1 + k::3]})
    assert list(ingest.read_logger(tmp_path)["uptime_ms"]) == [5000, 15000, 25000]
    assert len(ingest.read_markers(tmp_path / "markers.csv")[0]) == len(analyze.read_events(tmp_path)) == 40
    assert len(scada(tmp_path, "SELECT 1 FROM samples")) == 3
    assert len(scada(tmp_path, "SELECT 1 FROM markers")) == 40
    events, headers = replay.load(tmp_path)
    assert len(events) == 3 and {"20261222_3.csv", "markers_3.csv"} <= set(headers)


# ---- /markers.csv and /events.csv ------------------------------------------------------------------------------
@pytest.mark.parametrize("damage", ["0x00", "0xFF"])
def test_a_damaged_part_of_the_markers_makes_no_press(tmp_path, damage):
    """The zeros were taken out, so two halves of different presses became one that never happened. The zeros can also
    stand before a whole line."""
    good = "".join(line + "\r\n" for line in MARKERS).encode()
    true = {pd.Timestamp(f"{d} {t}", tz="UTC") for d, t, *_ in (line.split(",") for line in MARKERS[1:])}
    for at in range(600, 760):
        bad = good[:at] + SECTOR[damage] + good[at + 512:]
        whole = {line for part in bad.split(SECTOR[damage]) for line in part.decode().split("\r\n") if line in MARKERS[1:]}
        whole = {pd.Timestamp(" ".join(line.split(",")[:2]), tz="UTC") for line in whole}
        card(tmp_path, markers=bad)
        in_scada = {pd.Timestamp(ms, unit="ms", tz="UTC") for ms, in scada(tmp_path, "SELECT t_utc_ms FROM markers WHERE t_utc_ms IS NOT NULL")}
        assert whole <= set(ingest.read_markers(tmp_path / "markers.csv")[0]["t_utc"]) <= true, at
        assert whole <= in_scada <= true, at


def test_spaces_in_the_marker_file(tmp_path):
    """Typed by hand, or saved again by another program."""
    m, _ = ingest.read_markers(card(tmp_path, markers=[line.replace(",", ", ") for line in MARKERS]) / "markers.csv")
    assert len(m) == 40 and set(m["meaning"]) == {"panel_cleaned", "tank_refilled"}


@pytest.mark.parametrize("cut_first", [True, False])
def test_an_event_that_was_cut_off_counts_once(tmp_path, cut_first):
    whole = "2026-12-22,10:00:07,46812345,file_bad,/20261222.csv refused every line: they go to /20261222_2.csv now"
    other = "2026-12-22,10:00:07,46812345,sd_back,card works again"
    for n in range(1, len(whole)):
        pair = [whole[:n], whole] if cut_first else [whole, whole[:n]]
        card(tmp_path, events=["date,time,uptime_ms,event,detail", *pair, other])
        assert set(scada(tmp_path, "SELECT event, detail FROM logger_events")) == {
            tuple(whole.split(",", 4)[3:]), tuple(other.split(",", 4)[3:])}, n
