"""SCADA -> InfluxDB bridge (scada/influx_bridge.py): line protocol, the copy cursor, the
live/replay bucket rule, and a full copy of a synthetic historian. No InfluxDB needed: a
fake writer collects the lines. All data is synthetic."""
import math

import pytest

from analysis import fake_logger
from data import synth
from scada import historian, influx_bridge as ib
from scada.ingest import FolderIngest


class FakeWriter:
    def __init__(self, fail=False):
        self.batches, self.fail = [], fail

    def write(self, lines):
        if self.fail:
            raise RuntimeError("InfluxDB answered 503")
        self.batches.append(list(lines))

    @property
    def lines(self):
        return [ln for b in self.batches for ln in b]


@pytest.fixture(scope="module")
def days():
    return synth.generate(seed=3, n_days=1, hard=False)[0]


def make_historian(path, days, folder, mode="live"):
    fake_logger.write_logger_files(days, folder)
    conn = historian.connect(path)
    historian.set_meta(conn, "mode", mode)
    conn.commit()
    FolderIngest(conn, folder).poll()
    conn.commit()
    n = conn.execute("SELECT count(*) FROM samples").fetchone()[0]
    conn.close()
    return n


# --- line protocol -------------------------------------------------------------------------

def test_line_escapes_and_types():
    ln = ib.line("pv", {"mode": "live", "code": "a b,c=d"},
                 {"T1": 41.5, "alarm": 3, "load_mode": 'con"troller', "x": None,
                  "y": float("nan")}, 1700000000)
    assert ln == ('pv,code=a\\ b\\,c\\=d,mode=live T1=41.5,alarm=3i,'
                  'load_mode="con\\"troller" 1700000000')


def test_line_without_fields_or_time_is_dropped():
    assert ib.line("pv", {}, {"T1": None, "T2": math.nan}, 1) is None
    assert ib.line("pv", {}, {"T1": 1.0}, None) is None


def test_sample_line_derives_module_temperature_and_alarm_bits():
    row = {"t_utc": 100, "time_source": "rtc", "T1": 40.0, "T2": 42.0, "T3": None,
           "T4": 44.0, "T5": None, "T_ambient": 30.0, "alarm": 5, "load_mode": "controller"}
    ln = ib.sample_line(row, "live")
    assert ln.startswith("pv,mode=live,time_source=rtc ")
    assert "T_module=42.0" in ln and "dT_module_ambient=12.0" in ln
    assert "alm_NASIM=1i" in ln and "alm_THRESHOLD=0i" in ln and "alm_CUSUM=1i" in ln
    assert ln.endswith(" 100")


# --- copying a historian -------------------------------------------------------------------

def test_copies_every_sample_once_in_batches(tmp_path, days, monkeypatch):
    db = tmp_path / "historian.sqlite"
    n = make_historian(db, days, tmp_path / "card")
    monkeypatch.setattr(ib, "BATCH", 997)          # several batches, odd size
    w = FakeWriter()
    bridge = ib.Bridge(db, lambda bucket: w, log=lambda *_: None)
    bridge.run(poll=0, once=True)
    pv = [ln for ln in w.lines if ln.startswith("pv,")]
    times = [int(ln.rsplit(" ", 1)[1]) for ln in pv]
    assert len(pv) == n and len(set(times)) == n     # every row, none twice
    assert len(w.batches) >= n // 997
    assert bridge.step() == 0                        # nothing new afterwards


def test_new_rows_are_copied_on_the_next_step(tmp_path, days):
    db = tmp_path / "historian.sqlite"
    half = len(days) // 2
    make_historian(db, days.iloc[:half], tmp_path / "card")
    w = FakeWriter()
    bridge = ib.Bridge(db, lambda bucket: w, log=lambda *_: None)
    bridge.run(poll=0, once=True)
    first = len(w.lines)
    conn = historian.connect(db)
    fake_logger.write_logger_files(days, tmp_path / "card")        # the card grows
    FolderIngest(conn, tmp_path / "card").poll(wall=1e12)
    conn.commit()
    total = conn.execute("SELECT count(*) FROM samples").fetchone()[0]
    conn.close()
    bridge.run(poll=0, once=True)
    pv = {ln.rsplit(" ", 1)[1] for ln in w.lines if ln.startswith("pv,")}
    assert first > 0 and len(pv) == total


def test_failed_write_keeps_the_cursor(tmp_path, days):
    db = tmp_path / "historian.sqlite"
    make_historian(db, days, tmp_path / "card")
    bad, good = FakeWriter(fail=True), FakeWriter()
    bridge = ib.Bridge(db, lambda bucket: bad, log=lambda *_: None)
    with pytest.raises(RuntimeError):
        bridge.step()
    assert bridge.cur.wall < 0                     # nothing marked as copied
    bridge.writer_for = lambda bucket: good
    bridge.run(poll=0, once=True)
    assert len([ln for ln in good.lines if ln.startswith("pv,")]) > 0


def test_live_and_replay_go_to_their_own_buckets(tmp_path, days):
    seen = []
    for mode in ("live", "replay"):
        db = tmp_path / f"{mode}.sqlite"
        make_historian(db, days, tmp_path / f"card_{mode}", mode=mode)
        w = FakeWriter()
        ib.Bridge(db, lambda b, w=w: (seen.append((mode, b)), w)[1],
                  log=lambda *_: None).run(poll=0, once=True)
        assert all(",mode=" + mode in ln for ln in w.lines)
    assert set(seen) == {("live", "nasim"), ("replay", "nasim_replay")}


def test_refuses_a_replay_historian_for_the_live_bucket(tmp_path, days):
    db = tmp_path / "replay.sqlite"
    make_historian(db, days, tmp_path / "card", mode="replay")
    bridge = ib.Bridge(db, lambda b: FakeWriter(), expect_bucket="nasim", log=lambda *_: None)
    with pytest.raises(SystemExit, match="replay"):
        bridge.step()


def test_historian_is_opened_read_only(tmp_path, days):
    db = tmp_path / "historian.sqlite"
    make_historian(db, days, tmp_path / "card")
    conn = ib.open_readonly(db)
    with pytest.raises(Exception, match="readonly"):
        conn.execute("DELETE FROM samples")
    conn.close()


def test_missing_token_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("INFLUX_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="token"):
        ib.main(["--config", str(tmp_path / "none.json"), "--once"])
