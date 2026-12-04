"""dl.ingest: time zones, column mapping, 5-min resampling, spike count, parquet round trip."""
import numpy as np
import pandas as pd
import pytest

from analysis import jeddah_after
from dl import ingest


def _day_1min(date="2023-07-01", spike_at="12:00"):
    t = pd.date_range(f"{date} 05:00", f"{date} 19:00", freq="1min")
    tm = np.full(len(t), 40.0)
    i = int(np.flatnonzero(t == pd.Timestamp(f"{date} {spike_at}"))[0])
    tm[i:i + 6] += np.linspace(0.6, 3.6, 6)   # +3.6 degC within 6 min, irradiance flat
    tm[i + 6:] += 3.6
    return pd.DataFrame({"t_local": t, "Tm": tm, "Ta": 30.0, "G": 800.0, "wind": 2.0})


def test_parse_time_aware_converts_to_fixed_local_offset():
    s = pd.Series(["2023-07-01T09:00:00Z", "2023-07-01T12:05:00+03:00"])
    t, tz, _ = ingest.parse_time(s, 3.0)
    assert list(t) == [pd.Timestamp("2023-07-01 12:00"), pd.Timestamp("2023-07-01 12:05")]
    t, tz, _ = ingest.parse_time(pd.Series(["2023-07-01 12:00-07:00"] * 2), None)
    assert tz == -7.0 and t[0] == pd.Timestamp("2023-07-01 12:00")


def test_naive_time_without_tz_is_refused():
    with pytest.raises(SystemExit, match="--tz"):
        ingest.parse_time(pd.Series(["2023-07-01 12:00"]), None)


def test_zone_name_without_dst_is_enough_and_dst_zone_is_refused():
    s = pd.Series(["2023-01-01 12:00", "2023-07-01 12:00"])
    t, tz, _ = ingest.parse_time(s, "Asia/Riyadh")
    assert tz == 3.0 and t[1] == pd.Timestamp("2023-07-01 12:00")
    with pytest.raises(SystemExit, match="daylight saving"):
        ingest.parse_time(s, "America/Denver")


def test_flat_runs_flag_only_runs_of_60_min_or_more():
    t = pd.Series(pd.date_range("2023-07-01 10:00", periods=40, freq="5min"))
    tm = pd.Series(np.r_[np.full(13, 40.0), np.arange(14.0), np.full(12, 41.0), [50.0]])
    flat_t, runs = ingest.flat_runs(pd.DataFrame({"t_local": t, "Tm": tm}), 300.0)
    assert runs == 1 and len(flat_t) == 13 and flat_t[-1] == t[12]   # 13 rows = 60 min; 12 rows not


def test_ambiguous_column_is_refused():
    with pytest.raises(SystemExit, match="several columns"):
        ingest.map_columns(["time", "Module temp A", "Module temp B", "Ta", "G"], {})


def test_to_5min_equals_existing_resampler_on_1min_data():
    df = _day_1min()
    df.loc[100:103, "Tm"] = np.nan                       # one bin with only 1 of 5 minutes
    ref = jeddah_after.resample_5min(df)
    got = ingest.to_5min(df, 60.0)
    pd.testing.assert_frame_equal(got, ref)


def test_folder_ingest_counts_one_spike_and_round_trips(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    df = _day_1min()
    df.loc[5, "G"] = 5000.0                                 # out of range -> masked
    for k, part in enumerate((df.iloc[:400], df.iloc[400:])):      # our logger layout: date, time, T1, T2
        pd.DataFrame({"date": part["t_local"].dt.strftime("%Y-%m-%d"),
                      "time": part["t_local"].dt.strftime("%H:%M:%S"),
                      "T1": part["Tm"] - 0.5, "T2": part["Tm"] + 0.5, "T_ambient": part["Ta"],
                      "irradiance": part["G"]}).to_csv(src / f"day{k}.csv", index=False)
    out = ingest.ingest(src, tz=3.0, lat=21.5, lon=39.2, overrides={"Tm": "T1,T2"})
    assert out.attrs["dt_s"] == 60.0 and out.attrs["masked_out_of_range"]["G"] == 1
    np.testing.assert_allclose(out["Tm"], df["Tm"])
    rep = ingest.quality(out)
    assert rep["spikes_valid"] == 1 and rep["spikes_by_cause"]["non_irradiance"] == 1
    assert rep["verdict"]["resolution"] == "PREFERRED" and rep["verdict"]["length"].startswith("WARNING")
    path = tmp_path / "x.parquet"
    out.to_parquet(path, index=False)
    back = pd.read_parquet(path)
    assert back.attrs["site"]["tz_hours"] == 3.0 and len(back) == len(out)
