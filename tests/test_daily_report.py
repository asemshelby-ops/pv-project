"""Daily campaign report (analysis/daily_report.py) on SYNTHETIC logger files with faults
put in on purpose, from both sources (day files and the SCADA historian), and its Telegram
path against a local fake Bot API. Nothing here reaches the internet."""
import http.server
import json
import pathlib
import threading

import numpy as np
import pandas as pd
import pytest

from analysis import daily_report as dr
from analysis import fake_logger
from data import synth
from data.schema import BACK_SENSORS, PROBE_FLAG_BITS
from scada import historian, notify
from scada import ingest as scada_ingest
from scada import run as scada_run

TOKEN = "123456789:" + "A" * 35
CLEAN, FAULTY = "2026-12-15", "2026-12-16"


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """Two synthetic days as logger files. Day 2: a 35-min and a 3-min hole, T3 frozen for
    an hour, a low battery in the morning and a hot logger box at noon."""
    out = tmp_path_factory.mktemp("days")
    days, _ = synth.generate(7, n_days=2, start_date=CLEAN, hard=True)
    d2, t = days["date"] == FAULTY, days["time"]
    days["bat_V"], days["T_encl"] = 12.8, 38.0
    days.loc[d2 & (t < "07:30:00"), "bat_V"] = 11.6
    days.loc[d2 & (t > "12:00:00") & (t < "14:00:00"), "T_encl"] = 63.0
    days.loc[d2 & (t >= "09:30:00") & (t < "10:30:00"), "T3"] = 41.25
    fake_logger.write_logger_files(days, out)
    f = out / "20261216.csv"                       # rows are UTC = local - 3 h
    keep = [line for line in f.read_text().splitlines()
            if not ("08:05:00" <= line[11:19] < "08:40:00"
                    or "12:00:00" <= line[11:19] < "12:03:00")]
    f.write_text("\n".join(keep) + "\n")
    return out


@pytest.fixture(scope="module")
def tables(folder):
    df, _ = dr.load_folder(folder)
    return df


def by_name(summary):
    return {c["name"]: c for c in summary["checks"]}


def test_a_clean_day_is_good_and_complete(tables):
    s, *_ = dr.build_summary(tables, CLEAN)
    assert s["verdict"] == "GOOD" and s["reasons"] == []
    c = s["completeness"]
    assert (c["rows"], c["expected"], c["gaps"], c["restarts"]) == (4320, 4320, [], 0)
    assert all(x["status"] == dr.OK for x in s["checks"])


def test_gaps_are_found_with_their_times_and_lower_the_completeness(tables):
    c = dr.build_summary(tables, FAULTY)[0]["completeness"]
    assert [(g["start"], g["end"], g["seconds"]) for g in c["gaps"]] == [
        ("11:05", "11:40", 2100.0), ("15:00", "15:03", 180.0)]
    assert c["rows"] == 4320 - 210 - 18 and c["status"] == dr.BAD
    assert (c["share_status"], c["gap_status"]) == (dr.CHECK, dr.BAD)     # each tile has its own colour
    assert c["share"] == pytest.approx(4092 / 4320)


def test_each_injected_fault_is_flagged_on_its_own_line_and_nothing_else(tables):
    s = dr.build_summary(tables, FAULTY)[0]
    checks = by_name(s)
    assert s["verdict"] == "PROBLEM"
    assert "T3" in checks["Module back T1-T5"]["note"]
    assert checks["Battery"]["status"] == dr.CHECK and "11.60 V" in checks["Battery"]["note"]
    assert checks["Logger box temperature"]["status"] == dr.CHECK
    for name in ("Air (BME280)", "Sun (PYR20)", "Module V and I (INA226)", "Logger health"):
        assert checks[name]["status"] == dr.OK, name


def test_the_rows_lost_in_every_outage_of_the_day_are_counted(tables):
    """ring_dropped rises while the buffer gives rows up and starts again at 0 when the card has taken the rest."""
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    df["ring_dropped"] = 0
    df.loc[0:1, "ring_dropped"] = 10                         # lost before the first row of the day
    df.loc[100:104, "ring_dropped"] = [33, 66, 66, 99, 99]
    df.loc[2000:2003, "ring_dropped"] = [1, 1, 2, 2]
    df.loc[2004:2006, "ring_dropped"] = [1, 1, 5]
    df.loc[2004:, "uptime_ms"] -= df.loc[2004, "uptime_ms"] - 5000       # a restart: it goes on from the count that was saved
    df.loc[3000:3001, "ring_dropped"] = [7, 1]
    check = by_name(dr.build_summary(df, CLEAN)[0])["Logger health"]
    assert check["status"] == dr.BAD and f"{10 + 99 + 2 + 4 + 7 + 1} rows lost (SD card out, buffer full)" in check["note"]


def test_the_day_that_is_still_running_is_judged_up_to_now(tables):
    now = pd.Timestamp(f"{CLEAN} 12:00:00")
    _, day = dr.pick_day(tables, CLEAN)
    c = dr.completeness(day[day["t_local"] < now], CLEAN, now)
    assert c["running"] and c["expected"] == 2160 and c["share"] == 1.0 and c["gaps"] == []
    assert c["window"] == "06:00-12:00"


def test_spikes_come_from_the_papers_labelling(tables):
    from analysis import events, ingest
    _, day = dr.pick_day(tables, CLEAN)
    ev, sp = dr.spikes(day)
    ref = events.label(ingest.detector_frame(day))
    assert sp["spikes"] == int(((ref["class"] == "spike") & ref["valid"]).sum()) >= 1
    assert sum(sp["by_cause"].values()) == sp["spikes"]


def hot_day(tables):
    """The clean day with the module at 62 degC for 2 h 35 min from 11:00, after an hour at
    exactly 60, which is not above 60."""
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    df.loc[(df["time"] >= "10:00:00") & (df["time"] < "11:00:00"), BACK_SENSORS] = 60.0
    df.loc[(df["time"] >= "11:00:00") & (df["time"] < "13:35:00"), BACK_SENSORS] = 62.0
    return df


def page_words(df, out, monkeypatch):
    """What the page of `df` says: {tile: (value, small print), "foot": its first footer line}, with
    the message and the summary."""
    said, wrap = {}, dr._wrap
    monkeypatch.setattr(dr, "_tile", lambda fig, x, y, w, h, label, value, sub="", colour=None:
                        said.update({label: (value, sub)}))
    monkeypatch.setattr(dr, "_wrap", lambda text, *a: (
        said.update(foot=text) if "Campaign so far" in text else None) or wrap(text, *a))
    s, *rest = dr.build_summary(df, CLEAN)
    dr.render(s, *rest, out)
    monkeypatch.undo()
    return {**said, "message": dr.telegram_text(s), "summary": s}


def time_above_60(df, out, monkeypatch):
    """(value and small print of the page's tile, line of the message, summary) of `df`."""
    page = page_words(df, out, monkeypatch)
    line, = [x for x in page["message"].splitlines() if x.startswith("Module above")]
    return page["Module above 60 °C"], line, page["summary"]


def test_the_time_above_60_is_the_same_on_the_page_and_in_the_message(tables, tmp_path,
                                                                      monkeypatch):
    tile, line, s = time_above_60(hot_day(tables), tmp_path, monkeypatch)
    assert s["numbers"]["t_mod_hot_s"] == (2 * 60 + 35) * 60
    assert tile == ("2 h 35 min", "mean of T1-T5")
    assert line == "Module above 60 degC: 2 h 35 min"
    assert (dr._dur(0), dr._dur(20)) == ("0 min", "under 1 min")   # a short time is not "0"


def test_with_readings_missing_the_time_above_60_is_given_as_a_minimum(tables, tmp_path,
                                                                       monkeypatch):
    df = hot_day(tables)
    df.loc[(df["time"] >= "12:00:00") & (df["time"] < "12:10:00"), BACK_SENSORS] = np.nan
    df = df[(df["time"] < "11:05:00") | (df["time"] >= "11:40:00")]       # and a 35-min gap
    tile, line, s = time_above_60(df, tmp_path, monkeypatch)
    n = s["numbers"]
    assert (n["t_mod_hot_s"], n["missing_s"]["t_mod"], n["missing_s"]["sun"]) == (110 * 60, 45 * 60, 35 * 60)
    assert tile == ("≥ 1 h 50 min", "45 min not measured")
    assert line == "Module above 60 degC: at least 1 h 50 min (45 min not measured)"


@pytest.mark.parametrize("hot_s, missing_s, words", [
    (0, 290, ("0 min", "")),                      # some rows lost: not worth a word
    (0, 9000, ("not seen", "2 h 30 min not measured")),
    (20, 9000, ("≥ 20 s", "2 h 30 min not measured")),
    (6650, 300, ("≥ 1 h 50 min", "5 min not measured")),     # 1 h 50 min 50 s, rounded down
    (None, None, ("no data", ""))])
def test_the_time_above_60_never_hides_what_was_not_measured(hot_s, missing_s, words):
    assert dr._time_hot({"t_mod_hot_s": hot_s, "missing_s": {"t_mod": missing_s}}, "≥ ") == words


def test_a_maximum_or_a_sum_with_hot_hours_missing_is_given_as_a_minimum(tables, tmp_path, monkeypatch):
    """The hottest and sunniest 2 h 30 min are not in the file; the page and the message say so."""
    df = tables[(tables["date"] == CLEAN) & ((tables["time"] < "11:00:00") | (tables["time"] >= "13:30:00"))]
    for rows, sign, words in ((df, "≥ ", "at least "), (tables, "", "")):
        page = page_words(rows, tmp_path, monkeypatch)
        s, text = page.pop("summary"), page.pop("message")
        n = s["numbers"]
        assert page["Hottest module"][0] == f"{sign}{n['t_mod_max_C']:.1f} °C"
        assert f"controller {sign}{n['energy_Wh']:.0f} Wh, sun {sign}{n['irradiation_kWh_m2']:.2f} kWh" in page["foot"]
        assert f"Module: max {words}{n['t_mod_max_C']:.1f} degC at" in text
        assert f"Sun: peak {words}{n['g_peak_Wm2']:.0f} W/m2, {words}{n['irradiation_kWh_m2']:.2f} kWh/m2" in text


@pytest.mark.parametrize("start, end, on_off_min, reads, words", [
    ("06:00", "24:00", None, 41.25, "9 h 48 min over 3 degC from the others, first at 06:00"),   # frozen
    ("12:00", "24:00", None, 95.0, "6 h 20 min over 3 degC from the others, first at 12:00"),
    ("12:00", "24:00", None, 20.0, "6 h 20 min over 3 degC from the others, first at 12:00"),    # fallen off
    ("12:00", "12:20", None, 95.0, "20 min over 3 degC from the others, first at 12:00"),        # just long enough
    ("10:00", "12:00", 5, 20.0, "60 min over 3 degC from the others, first at 10:00"),           # a loose one
    ("17:55", "24:00", None, 95.0, "25 min over 3 degC from the others, first at 17:55")])
def test_a_back_sensor_far_from_the_others_is_out_of_every_number_of_the_day(
        tables, tmp_path, monkeypatch, start, end, on_off_min, reads, words):
    """Whether the logger marks it late, now and then, or never."""
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    evening = df.tail(180).assign(date=CLEAN)     # to 18:30, for a fault just before 18:00
    for c in ("t_utc", "t_local"):
        evening[c] += pd.Timedelta(minutes=30)
    evening["time"] = evening["t_local"].dt.strftime("%H:%M:%S")
    df = hot_day(pd.concat([df, evening], ignore_index=True))
    without = dr.spikes(df.assign(T3=np.nan))[1]
    bad = (df["time"] >= start) & (df["time"] < end)
    if on_off_min:
        bad &= df.index // (6 * on_off_min) % 2 == 0
    df.loc[bad, "T3"] = reads
    df["probe_flag"] = np.where(bad & (df["time"] >= "12:40:00"), 1 << PROBE_FLAG_BITS["T3_DEV"], 0)
    tile, line, s = time_above_60(df, tmp_path, monkeypatch)
    assert s["numbers"]["t_mod_max_C"] == 62.0 and s["numbers"]["t_mod_without"] == ["T3"]
    assert tile == ("2 h 35 min", "without T3") and line == "Module above 60 degC: 2 h 35 min"
    assert s["spikes"] == without and s["campaign"]["spikes"] == without["spikes"]
    check = by_name(s)["Module back T1-T5"]
    assert check["status"] == dr.CHECK and f"T3 left out all day: {words}" in check["note"]


def test_a_back_sensor_counts_that_is_close_or_far_off_only_for_minutes(tables):
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    noon = (df["time"] >= "12:00:00") & (df["time"] < "12:19:50")
    df.loc[noon, "T3"] = 20.0
    mid = df[BACK_SENSORS].median(axis=1)
    df["T5"] = mid + 3.0                                        # all day at the limit, not over it
    df["T1"] = df["T2"] = df["T4"] = mid
    s = dr.build_summary(df, CLEAN)[0]
    assert s["numbers"]["t_mod_without"] == [] and s["verdict"] == "GOOD"


@pytest.mark.parametrize("start, end, verdict", [("06:00", "07:10", "GOOD"), ("11:00", "11:30", "CHECK")])
def test_a_wrong_mark_of_the_logger_matters_only_with_the_sun_up(tables, start, end, verdict):
    """After a still night the logger can take a healthy probe for stuck (docs/known-issues.md)."""
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    df["probe_flag"] = np.where((df["time"] >= start) & (df["time"] < end), 1 << PROBE_FLAG_BITS["T3_STUCK"], 0)
    s = dr.build_summary(dr.ingest.localise_and_segment(df), CLEAN)[0]
    assert s["verdict"] == verdict and s["numbers"]["t_mod_without"] == []
    assert s["detector"]["degraded_rows"] == (0 if verdict == "GOOD" else 180)
    assert ("Spike detectors: 30 min on only 3-4" in dr.telegram_text(s)) == (verdict == "CHECK")


def test_with_too_many_back_sensors_apart_none_is_left_out_all_day(tables):
    """T1, T3 and T5 read 9 degC low, one after the other, and the logger marks each in time."""
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    good = df[["T2", "T4"]].mean(axis=1).max()
    for h, s in ((9, "T1"), (11, "T3"), (13, "T5")):
        on = (df["time"] >= f"{h:02d}:00:00") & (df["time"] < f"{h + 2:02d}:00:00")
        df.loc[on, s] -= 9.0
        df.loc[on, "probe_flag"] = 1 << PROBE_FLAG_BITS[f"{s}_DEV"]
    s = dr.build_summary(dr.ingest.localise_and_segment(df), CLEAN)[0]
    check = by_name(s)["Module back T1-T5"]
    assert check["note"] == "T1, T3, T5 far from the others: too many to leave out all day"
    assert s["numbers"]["t_mod_without"] == [] and s["spikes"]["usable_rows"] == 4320
    assert s["numbers"]["t_mod_max_C"] == pytest.approx(good, abs=0.3)


def test_a_probe_without_readings_is_not_called_part_of_the_mean(tables, tmp_path, monkeypatch):
    df = hot_day(tables).assign(T3=np.nan)
    assert time_above_60(df, tmp_path, monkeypatch)[0] == ("2 h 35 min", "without T3")


def test_a_day_without_a_back_sensor_is_a_problem_and_shows_no_zeros(tables, tmp_path, monkeypatch):
    df = tables[tables["date"] == CLEAN].reset_index(drop=True)
    df[BACK_SENSORS] = np.nan
    df["segment"], df["n_good_probes"] = -1, 0
    tiles = {}
    monkeypatch.setattr(dr, "_tile", lambda fig, x, y, w, h, label, value, sub="", colour=None:
                        tiles.update({label: value}))
    s, *rest = dr.build_summary(df, CLEAN)
    dr.render(s, *rest, tmp_path)
    assert s["verdict"] == "PROBLEM"
    assert "no module temperature for 12 h 00 min; valid: T1-T5 0%" in by_name(s)["Module back T1-T5"]["note"]
    assert [v for k, v in tiles.items() if "odule" in k or "Spikes" in k] == ["no data"] * 3
    text = dr.telegram_text(s)
    assert "Module: no usable back sensor" in text and "Spikes: no data" in text


def test_nothing_overlaps_on_the_fullest_page(tables, tmp_path, monkeypatch):
    s, day, ev, g = dr.build_summary(tables, FAULTY, test_note="SYNTHETIC test days", notes=["lost rows " * 16] * 2)
    hours = pd.to_datetime([f"{FAULTY} {h:02d}:20" for h in range(8, 16)])
    ev = pd.DataFrame({"start": hours, "end": hours + pd.Timedelta(minutes=9), "class": "spike", "valid": True,
                       "size_C": 3.5, "duration_s": 540.0, "cause": "non_irradiance"})
    s["spikes"].update(spikes=8, largest_C=3.5, largest_at="08:20",
                       onboard_alarms={"NASIM": 9, "THRESHOLD": 7, "CUSUM": 6})
    s["detector"].update(degraded_rows=1240, probe_stopped_rows=60)
    s["completeness"].update(longest_gap_s=38400.0, restarts=12, gaps=[
        {"start": f"{h:02d}:10", "end": f"{h:02d}:14", "seconds": 240.0} for h in range(8, 15)])
    s["numbers"].update(t_mod_hot_s=35000.0, t_mod_max_C=88.8,
                        missing_s={"t_mod": 38400.0, "sun": 38400.0, "power": 38400.0})
    s["reasons"] = ["Logger health: " + "fault rows " * 20] * 5
    for c in s["checks"]:
        c["note"] = "fault rows " * 20
    figs = []
    monkeypatch.setattr(dr.plt, "close", figs.append)
    dr.render(s, day, ev, g, tmp_path)
    monkeypatch.undo()
    fig, = figs
    fig.set_dpi(150)                                         # the PNG's; close() changes it back
    pen = fig.canvas.get_renderer()

    def box(t):
        return t.get_text(), t.get_window_extent(pen)
    boxes = [box(t) for t in fig.texts if t.get_text().strip()]
    tiles = [([box(t) for t in a.texts], a.patches[0].get_window_extent()) for a in fig.axes if len(a.texts) == 3]
    width = fig.bbox.x1
    dr.plt.close(fig)
    assert len(tiles) == 5 and any("TEST DATA" in t for t, _ in boxes)
    for texts, tile in tiles:
        assert all(b.x1 < tile.x1 for _, b in texts), texts
    boxes += [(texts[0][0], tile) for texts, tile in tiles]
    assert any("On-board alarms" in t for t, _ in boxes) and any("Spike detectors" in t for t, _ in boxes)
    for k, (t, b) in enumerate(boxes):
        assert b.x0 >= 0 and b.x1 <= width and b.y0 >= 0, t
        assert not [u for u, c in boxes[k + 1:] if b.overlaps(c) and min(b.y1, c.y1) - max(b.y0, c.y0) > 1], t


def test_campaign_totals_grow_with_the_days(tables):
    a = dr.build_summary(tables, CLEAN)[0]["campaign"]
    b = dr.build_summary(tables, FAULTY)[0]["campaign"]
    assert (a["days"], b["days"]) == (1, 2) and b["spikes"] >= a["spikes"]


def test_the_page_and_the_files_are_written(folder, tmp_path):
    (folder / dr.SENTINEL).write_text("SYNTHETIC test days\n")
    try:
        lines = []
        s, out = dr.run(data=folder, date=FAULTY, out=tmp_path, log=lines.append)
    finally:
        (folder / dr.SENTINEL).unlink()
    pdf = out / f"NASIM_daily_{FAULTY}.pdf"
    assert pdf.read_bytes()[:5] == b"%PDF-" and pdf.stat().st_size > 20_000
    assert (out / f"NASIM_daily_{FAULTY}.png").stat().st_size > 20_000
    assert json.loads((out / "summary.json").read_text())["verdict"] == "PROBLEM"
    text = (out / "telegram.txt").read_text()
    assert text.startswith("TEST, not measurements") and "longest gap 35 min at 11:05" in text
    assert s["test_note"] == "SYNTHETIC test days"


def test_the_historian_gives_the_same_day_as_the_files(folder, tables, tmp_path):
    db = tmp_path / "h.sqlite"
    scada_run.open_historian(db, "replay")
    conn = historian.connect(db)
    scada_ingest.FolderIngest(conn, folder).poll()
    conn.close()
    df, mode = dr.load_historian(db)
    assert mode == "replay"
    a, b = dr.build_summary(tables, FAULTY)[0], dr.build_summary(df, FAULTY)[0]
    assert a["completeness"]["rows"] == b["completeness"]["rows"]
    assert a["completeness"]["gaps"] == b["completeness"]["gaps"]
    assert a["spikes"]["spikes"] == b["spikes"]["spikes"]
    assert a["numbers"]["t_mod_max_C"] == pytest.approx(b["numbers"]["t_mod_max_C"], abs=0.01)
    # bat_V and T_encl are kept in the historian since 2026-12-20 (handover/13): the battery
    # check must now agree with the files (it was "na" while the historian lacked them)
    assert by_name(b)["Battery"]["status"] == by_name(a)["Battery"]["status"] != dr.NA


# --- Telegram, against a local fake Bot API -----------------------------------------------

class FakeBotApi:
    def __init__(self, fail_document=False):
        self.calls, fake = [], self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                method = self.path.rsplit("/", 1)[-1]
                fake.calls.append((method, self.headers["Content-Type"], body))
                bad = fail_document and method == "sendDocument"
                out = json.dumps({"ok": not bad, "result": {}}).encode()
                self.send_response(400 if bad else 200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = notify.TelegramClient(
            TOKEN, -100123, api_url=f"http://127.0.0.1:{self.server.server_port}", timeout=5)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def api():
    a = FakeBotApi()
    yield a
    a.close()


def test_message_and_pdf_are_sent_once_per_day(folder, tmp_path, api):
    lines = []
    for _ in range(2):
        dr.run(data=folder, date=FAULTY, out=tmp_path, telegram=True, client=api.client,
               log=lines.append)
    assert [c[0] for c in api.calls] == ["sendMessage", "sendDocument"]
    text = json.loads(api.calls[0][2])["text"]
    assert "daily report 2026-12-16: PROBLEM" in text and "Battery" in text
    assert api.calls[1][1].startswith("multipart/form-data")
    assert b"%PDF-" in api.calls[1][2] and b"NASIM_daily_2026-12-16.pdf" in api.calls[1][2]
    assert any("already sent" in str(x) for x in lines)
    dr.run(data=folder, date=FAULTY, out=tmp_path, telegram=True, client=api.client,
           resend=True, log=lines.append)
    assert len(api.calls) == 4


def test_a_report_sent_at_noon_does_not_hold_back_the_one_of_the_evening(folder, tmp_path, api):
    sent = []
    for clock in ("12:30", "13:00", "18:30", "19:00"):
        n = len(api.calls)
        dr.run(data=folder, date=CLEAN, out=tmp_path, telegram=True, client=api.client,
               now=pd.Timestamp(f"{CLEAN} {clock}", tz="Asia/Riyadh"), log=lambda *_: None)
        sent += [json.loads(c[2])["text"].splitlines()[:2] for c in api.calls[n:] if c[0] == "sendMessage"]
    assert [x[0] for x in sent] == [f"PV rig daily report {CLEAN} so far: OK", f"PV rig daily report {CLEAN}: OK"]
    assert "of 06:00-12:30 (" in sent[0][1] and "of 06:00-18:00 (4320/4320" in sent[1][1]


def test_a_run_after_midnight_is_about_the_day_that_ended(folder, tables, tmp_path, api):
    """At 00:30 the newest day in the data is half an hour old: the report is the one of yesterday,
    and the evening's still goes out."""
    night = tables[(tables["date"] == CLEAN) | (tables["time"] < "06:30:00")].copy()
    late = night["date"] == FAULTY
    night.loc[late, ["t_utc", "t_local"]] -= pd.Timedelta(hours=6)            # 00:00-00:30
    night.loc[late, "time"] = night.loc[late, "t_local"].dt.strftime("%H:%M:%S")
    clock = pd.Timestamp(f"{FAULTY} 00:30:03")
    assert dr.build_summary(night, now_local=clock)[0]["date"] == CLEAN
    assert "NOTE" not in dr.telegram_text(dr.build_summary(night, now_local=clock)[0], due=dr.due_day(clock))
    with pytest.raises(ValueError, match="nothing to report on 2026-12-16"):
        dr.build_summary(night[late], now_local=clock)
    with pytest.raises(ValueError, match="nothing to report on 2026-12-16"):
        dr.build_summary(night, FAULTY, now_local=clock)
    for now in ("00:30:03", "05:59:59", "06:00:00", "18:30:00"):
        dr.run(data=folder, out=tmp_path, telegram=True, client=api.client,
               now=pd.Timestamp(f"{FAULTY} {now}", tz="Asia/Riyadh"), log=lambda *_: None)
    sent = [json.loads(c[2])["text"].splitlines()[0] for c in api.calls if c[0] == "sendMessage"]
    assert sent == [f"PV rig daily report {CLEAN}: OK", f"PV rig daily report {FAULTY}: PROBLEM"]


def test_test_data_is_not_sent_unless_asked_and_is_then_labelled(folder, tmp_path, api):
    (folder / dr.SENTINEL).write_text("SYNTHETIC test days\n")
    try:
        dr.run(data=folder, date=CLEAN, out=tmp_path, telegram=True, client=api.client,
               log=lambda *_: None)
        assert api.calls == []
        dr.run(data=folder, date=CLEAN, out=tmp_path, telegram=True, allow_test=True,
               client=api.client, log=lambda *_: None)
    finally:
        (folder / dr.SENTINEL).unlink()
    assert json.loads(api.calls[0][2])["text"].startswith("TEST, not measurements")


def test_old_data_is_called_out_in_the_message(tables):
    s = dr.build_summary(tables, FAULTY)[0]
    assert "NOTE: the newest data is from 2026-12-16, not from 2026-12-18" in dr.telegram_text(s, due="2026-12-18")
    assert "NOTE" not in dr.telegram_text(s, due=FAULTY)


def test_a_failed_upload_never_shows_the_token_and_is_not_marked_sent(folder, tmp_path):
    api = FakeBotApi(fail_document=True)
    try:
        with pytest.raises(notify.TelegramError) as e:
            dr.run(data=folder, date=CLEAN, out=tmp_path, telegram=True, client=api.client,
                   log=lambda *_: None)
    finally:
        api.close()
    assert TOKEN not in str(e.value)
    assert not (pathlib.Path(tmp_path) / CLEAN / "sent.json").exists()


def test_the_report_never_writes_into_the_data_folder(folder, tmp_path):
    before = {p.name: p.stat().st_mtime_ns for p in folder.iterdir()}
    dr.run(data=folder, date=CLEAN, out=tmp_path, log=lambda *_: None)
    assert before == {p.name: p.stat().st_mtime_ns for p in folder.iterdir()}
