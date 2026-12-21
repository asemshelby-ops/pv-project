"""SCADA: DS18B20 sentinels masked on all seven probes (T6 tank water, T7 spare included),
and the module-temperature tile averages only the good back-sheet probes (the detectors'
rule of 2026-12-21: present, not 85 / -127, not flagged in probe_flag; a display value, so
shown with 1-2 good probes too, empty only if none). Rows made up, values SYNTHETIC."""
import pytest

from data.schema import PROBE_FLAG_BITS
from scada import historian, influx_bridge as ib, model, server
from scada.ingest import FolderIngest

V7 = model.FORMAT_V7
HEAD = "# nasim-logger-csv v7\r\n" + ",".join(V7) + "\r\n"


def _row(t, uptime, **cells):
    v = dict.fromkeys(V7, "0")
    v.update(date="2026-12-22", time=t, T1="45.0000", T2="45.5000", T3="46.0000",
             T4="45.2500", T5="44.8750", T_ambient="29.10", humidity="32.00",
             irradiance="850", voltage="13.8000", current="4.9000", power="67.6200",
             wind="NaN", p="0.100000", D="NaN", load_mode="controller", uptime_ms=str(uptime),
             T6="25.0000", T7="", pyr_mV="850", bat_V="13.412", ctrl_mode="off",
             event_id="", arm="", T_encl="38.25", cycle_ms="900")
    v.update({k: str(x) for k, x in cells.items()})
    return ",".join(v[c] for c in V7)


def _ingest(tmp_path, rows):
    (tmp_path / "20261222.csv").write_bytes(
        (HEAD + "".join(r + "\r\n" for r in rows)).encode())
    conn = historian.connect(":memory:")
    FolderIngest(conn, tmp_path).poll(wall=1e9)
    return conn


def bit(name):
    return 1 << PROBE_FLAG_BITS[name]


@pytest.mark.parametrize("probe, sentinel, k", [("T6", "85.0000", 5), ("T7", "-127.0000", 6),
                                                ("T6", "-127.0000", 5)])
def test_t6_and_t7_sentinels_are_stored_empty_and_alarmed(tmp_path, probe, sentinel, k):
    rows = [_row("09:00:00", 5000, T7="31.5000"),
            _row("09:00:10", 15000, **{probe: sentinel}),
            _row("09:00:20", 25000, T7="31.5000")]
    conn = _ingest(tmp_path, rows)
    got = conn.execute(f"SELECT {probe}, ds_sentinel FROM samples ORDER BY t_utc").fetchall()
    assert got[1][0] is None and got[1][1] == 1 << k
    assert got[0][0] is not None and got[0][1] == 0
    a = conn.execute("SELECT detail FROM alarms WHERE code = 'TEMP_SENTINEL'").fetchall()
    assert [r[0] for r in a] == [f"85 / -127 degC from: {probe}"]
    conn.close()


def test_t6_is_kept_in_the_historian(tmp_path):
    conn = _ingest(tmp_path, [_row("09:00:00", 5000, T6="26.1875", T7="31.5000")])
    assert tuple(conn.execute("SELECT T6, T7 FROM samples").fetchone()) == (26.1875, 31.5)
    conn.close()


@pytest.mark.parametrize("cells, flags, expected", [
    ({}, 0, (45 + 45.5 + 46 + 45.25 + 44.875) / 5),
    ({"T3": "85.0000"}, 0, (45 + 45.5 + 45.25 + 44.875) / 4),          # masked at ingest
    ({}, bit("T3_DEV"), (45 + 45.5 + 45.25 + 44.875) / 4),              # flagged, value kept
    ({"T1": ""}, bit("T2_STUCK"), (46 + 45.25 + 44.875) / 3),
    ({"T1": "-127.0000", "T2": ""}, bit("T5_DEV"), (46 + 45.25) / 2),   # display: 2 good shown
    ({"T1": "85.0000", "T2": "", "T3": ""}, bit("T4_DEV") | bit("T5_STUCK"), None),  # none good
])
def test_the_module_temperature_tile_averages_only_the_good_probes(tmp_path, cells, flags,
                                                                   expected):
    conn = _ingest(tmp_path, [_row("09:00:00", 5000, probe_flag=flags, **cells)])
    st = server.state(conn, {})
    row = historian.latest(conn)
    if expected is None:
        assert st["latest"]["T_module"] is None and model.t_module(row) is None
    else:
        assert st["latest"]["T_module"] == pytest.approx(expected)
        assert st["latest"]["dT_module_ambient"] == pytest.approx(expected - 29.10)
    conn.close()


def test_the_grafana_copy_uses_the_same_module_temperature():
    row = {"t_utc": 100, "time_source": "rtc", "T1": 40.0, "T2": 42.0, "T3": 60.0,
           "T4": 44.0, "T5": None, "T_ambient": 30.0, "probe_flag": bit("T3_STUCK")}
    assert "T_module=42.0" in ib.sample_line(row, "live")
    row["probe_flag"] = bit("T3_STUCK") | bit("T1_DEV")
    assert "T_module=43.0" in ib.sample_line(row, "live")     # T2, T4
    row["probe_flag"] = bit("T3_STUCK") | bit("T1_DEV") | bit("T2_DEV") | bit("T4_STUCK")
    assert "T_module" not in ib.sample_line(row, "live")      # none good: not written
