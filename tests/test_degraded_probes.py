"""Bad back-sheet probes: the detectors use the mean of the good ones while at least
config.MIN_GOOD_PROBES (3) of T1..T5 are good, and stop below that. Such rows are marked
probe_degraded and counted in the daily report. Decision Asim, 2026-12-21.

A probe is bad on a row when it has no value (failed read, or a DS18B20 85 / -127 degC
sentinel masked by the readers) or the logger's probe cross-check flags it (probe_flag).
All data here is synthetic (data.synth via analysis.fake_logger).
"""
import numpy as np
import pytest

import config
from analysis import daily_report as dr
from analysis import fake_logger, ingest
from data import synth
from data.schema import BACK_SENSORS, PROBE_FLAG_BITS
from scada import historian
from scada.ingest import FolderIngest


def bit(name):
    return 1 << PROBE_FLAG_BITS[name]


# rows (in the day window) -> what goes wrong there
ONE_FLAGGED = slice(100, 120)      # T3_DEV: 4 good -> degraded
TWO_FLAGGED = slice(200, 220)      # T2_STUCK + T4_DEV: 3 good -> degraded
THREE_BAD = slice(300, 320)        # T1, T5 flagged + T2 empty: 2 good -> stopped
SENTINEL = slice(400, 420)         # T3 = 85.0, no flag: 4 good -> degraded


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    days, _ = synth.generate(seed=5, n_days=1, hard=False)
    days = days.reset_index(drop=True)
    day = days.index[(days["time"] >= config.DAY_START) & (days["time"] < config.DAY_END)]
    assert len(day) > 500
    pos = lambda s: day[s]                                   # noqa: E731
    days["probe_flag"] = 0
    days.loc[pos(ONE_FLAGGED), "probe_flag"] = bit("T3_DEV")
    days.loc[pos(TWO_FLAGGED), "probe_flag"] = bit("T2_STUCK") | bit("T4_DEV")
    days.loc[pos(THREE_BAD), "probe_flag"] = bit("T1_DEV") | bit("T5_STUCK")
    days.loc[pos(THREE_BAD), "T2"] = np.nan
    days.loc[pos(SENTINEL), "T3"] = 85.0
    out = tmp_path_factory.mktemp("degraded")
    fake_logger.write_logger_files(days, out, version=7)
    return out, days, day


@pytest.fixture(scope="module")
def df(folder):
    return ingest.read_logger(folder[0])


def _window(df):
    return df[(df["time"] >= config.DAY_START) & (df["time"] < config.DAY_END)] \
        .reset_index(drop=True)


def test_rows_with_three_or_four_good_probes_stay_usable_and_are_marked_degraded(df):
    w = _window(df)
    assert config.MIN_GOOD_PROBES == 3
    for rows, n_good in ((ONE_FLAGGED, 4), (TWO_FLAGGED, 3), (SENTINEL, 4)):
        assert (w["n_good_probes"].iloc[rows] == n_good).all()
        assert (w["segment"].iloc[rows] >= 0).all()
        assert (w["probe_degraded"].iloc[rows] == 1).all()
    assert int(w["probe_degraded"].sum()) == 60
    assert (w["n_good_probes"].drop(w.index[ONE_FLAGGED.start:SENTINEL.stop]).isin([5])).all()


def test_rows_with_fewer_than_three_good_probes_are_not_used_and_restart_the_detectors(df):
    w = _window(df)
    rows = w.iloc[THREE_BAD]
    assert (rows["n_good_probes"] == 2).all() and (rows["segment"] == -1).all()
    assert (rows["probe_degraded"] == 0).all()
    before = w["segment"].iloc[THREE_BAD.start - 1]
    after = w["segment"].iloc[THREE_BAD.stop]
    assert after == before + 1        # 20 rows > config.DET_RESET_AFTER_FAILS: a new run


def test_the_detectors_see_the_mean_of_the_good_probes_only(df):
    w = _window(df)
    frame = ingest.detector_frame(df)
    f = frame.set_index("t_utc")
    for rows, bad in ((ONE_FLAGGED, ["T3"]), (TWO_FLAGGED, ["T2", "T4"]), (SENTINEL, ["T3"])):
        raw = w.iloc[rows].set_index("t_utc")
        good = [s for s in BACK_SENSORS if s not in bad]
        seen = f.loc[raw.index]
        assert seen[bad].isna().all().all()
        assert seen[good].equals(raw[good])
        assert np.allclose(seen[BACK_SENSORS].mean(axis=1), raw[good].mean(axis=1))
    # the raw table keeps the flagged values (the sensor checks of the report use them)
    assert w["T3"].iloc[ONE_FLAGGED].notna().all()
    assert not f.index.isin(w["t_utc"].iloc[THREE_BAD]).any()


def test_the_daily_report_counts_degraded_and_stopped_rows(folder, df, tmp_path):
    days, _ = folder[1], folder[2]
    date = str(_window(df)["date"].iloc[0])
    summary, day, ev, g_clear = dr.build_summary(df, date, source="test",
                                                 test_note="synthetic")
    assert summary["detector"]["degraded_rows"] == 60
    assert summary["detector"]["probe_stopped_rows"] == 20
    check = {c["name"]: c for c in summary["checks"]}["Module back T1-T5"]
    assert check["status"] in (dr.CHECK, dr.BAD)
    assert "detectors on 3-4 probes: 60 rows" in check["note"]
    assert "stopped (< 3 good): 20 rows" in check["note"]
    text = dr.telegram_text(summary)
    assert "Detectors: 60 degraded rows (3-4 good probes), 20 stopped (< 3)" in text
    pdf, png = dr.render(summary, day, ev, g_clear, tmp_path)
    assert pdf.stat().st_size > 10_000 and png.exists()


def test_a_day_with_five_good_probes_reports_no_degraded_rows(tmp_path):
    days, _ = synth.generate(seed=6, n_days=1, hard=False)
    fake_logger.write_logger_files(days, tmp_path, version=7)
    df = ingest.read_logger(tmp_path)
    summary = dr.build_summary(df, str(_window(df)["date"].iloc[0]), test_note="synthetic")[0]
    assert summary["detector"]["degraded_rows"] == summary["detector"]["probe_stopped_rows"] == 0
    assert "Detectors:" not in dr.telegram_text(summary)
    assert "probes:" not in {c["name"]: c for c in summary["checks"]}["Module back T1-T5"]["note"]


def test_the_historian_gives_the_same_degraded_and_stopped_rows(folder, df, tmp_path):
    db = tmp_path / "h.sqlite"
    conn = historian.connect(db)
    FolderIngest(conn, folder[0]).poll(wall=1e9)
    conn.close()
    h, _ = dr.load_historian(db)
    a, b = _window(df), _window(h)
    assert len(a) == len(b)
    assert (a["probe_degraded"].to_numpy() == b["probe_degraded"].to_numpy()).all()
    assert (a["segment"].to_numpy() == b["segment"].to_numpy()).all()
    date = str(a["date"].iloc[0])
    assert dr.build_summary(h, date)[0]["detector"] == dr.build_summary(df, date)[0]["detector"]
