"""Tests for Sandia PSEL 2020 NetCDF ingestion into the NASIM analysis pipeline format."""
import pathlib

import h5py
import numpy as np
import pandas as pd
import pytest

from analysis import sandia_ingest
from data.schema import BACK_SENSORS, COLUMNS


def _write_mini_nc(path, n_days=3, start="2020-01-30", inject_gaps=False, inject_bad=False):
    """Create a minimal Sandia-compatible NetCDF4/HDF5 file for deterministic unit tests."""
    n = n_days * 1440
    t0 = pd.Timestamp(start)
    mins = np.arange(n, dtype=np.int64)
    # Diurnal synthetic irradiance & temperature in MST
    tod_h = (mins % 1440) / 60.0
    poa = np.maximum(0.0, 900.0 * np.sin(np.pi * (tod_h - 6.0) / 12.0))
    poa[(tod_h < 6.0) | (tod_h > 18.0)] = 0.0
    ta = 20.0 + 5.0 * np.sin(np.pi * (tod_h - 9.0) / 12.0)
    ws = np.full(n, 2.5, dtype=np.float32)
    base_t = ta + poa / 35.0
    tpv = np.column_stack([base_t + off for off in (-0.3, -0.1, 0.1, 0.3)]).astype(np.float32)
    ir_down = np.full(n, 300.0, dtype=np.float32)

    if inject_gaps:
        # Day 3 (2020-02-01), 10:00 -> 1 missing minute splits segment into 2
        idx_gap = 2 * 1440 + 10 * 60
        poa[idx_gap] = np.nan
        # Partial RTD NaN at 11:00 on Day 3 -> whole row unusable, splits segment again
        idx_part = 2 * 1440 + 11 * 60
        tpv[idx_part, 2] = np.nan

    if inject_bad:
        idx_bad = 2 * 1440 + 9 * 60
        poa[idx_bad] = -5.0          # impossible negative irradiance
        tpv[idx_bad + 5, 0] = 150.0  # impossible module temperature
        ws[idx_bad + 10] = -1.0      # impossible wind (does not invalidate row)

    with h5py.File(path, "w") as f:
        f.attrs["tilt"] = np.array([35.0])
        f.attrs["orient"] = np.array([180.0])
        f.attrs["latitude"] = np.array([35.0545])
        f.attrs["longitude"] = np.array([-106.54])
        f.attrs["altitude"] = np.array([1660])
        f.attrs["timezone"] = np.array([-7])
        f.attrs["source"] = "Sandia Labs"
        f.attrs["processing"] = "PV Performance Labs"

        t_ds = f.create_dataset("time", data=mins)
        t_ds.attrs["units"] = f"minutes since {start}"
        f.create_dataset("poa_global", data=poa.astype(np.float32))
        f.create_dataset("temp_air", data=ta.astype(np.float32))
        f.create_dataset("wind_speed", data=ws)
        pv_ds = f.create_dataset("temp_pv", data=tpv)
        pv_ds.attrs["model"] = "Panasonic HIT"
        pv_ds.attrs["p_stc"] = np.array([325])
        pv_ds.attrs["area"] = np.array([1.67427])
        f.create_dataset("ir_down", data=ir_down)


def test_read_sandia_schema_rtd_mean_and_january_exclusion(tmp_path):
    nc = tmp_path / "mini.nc"
    # 2020-01-30, 2020-01-31 (January, excluded) + 2020-02-01 (February, included)
    _write_mini_nc(nc, n_days=3, start="2020-01-30")

    df = sandia_ingest.read_sandia(nc, exclude_january=True)
    for col in COLUMNS + ["t_local", "t_utc", "date_utc", "time_utc", "segment", "ir_down"]:
        assert col in df.columns

    frame = sandia_ingest.detector_frame(df)
    assert sorted(frame["date"].unique()) == ["2020-02-01"]
    assert len(frame) == 720  # 12 h x 60 min/h
    assert frame["segment"].nunique() == 1
    assert frame["time"].iloc[0] == "06:00:00"
    assert frame["time"].iloc[-1] == "17:59:00"
    # UTC is MST + 7 hours
    assert frame["time_utc"].iloc[0] == "13:00:00"

    # T5 equals the exact 4-RTD mean so mean(T1..T5) == mean(T1..T4)
    mean4 = frame[["T1", "T2", "T3", "T4"]].mean(axis=1).to_numpy()
    mean5 = frame[BACK_SENSORS].mean(axis=1).to_numpy()
    np.testing.assert_allclose(frame["T5"].to_numpy(), mean4, atol=1e-12)
    np.testing.assert_allclose(mean5, mean4, atol=1e-12)

    # With exclude_january=False all 3 days enter the detector frame
    df_all = sandia_ingest.read_sandia(nc, exclude_january=False)
    frame_all = sandia_ingest.detector_frame(df_all)
    assert sorted(frame_all["date"].unique()) == ["2020-01-30", "2020-01-31", "2020-02-01"]
    assert frame_all["segment"].nunique() == 3


def test_read_sandia_breaks_segment_on_missing_minute_or_partial_rtd(tmp_path):
    nc = tmp_path / "gaps.nc"
    _write_mini_nc(nc, n_days=3, start="2020-01-30", inject_gaps=True)

    df = sandia_ingest.read_sandia(nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    # 2 single-minute outages on 2020-02-01 -> 3 segments, 718 usable rows
    assert len(frame) == 718
    assert frame["segment"].nunique() == 3
    assert df.attrs["rows_partial_rtd_dropped"] == 1
    # Inside every segment, adjacent rows are strictly 60 s apart
    for _, g in frame.groupby("segment"):
        diffs = g["t_local"].diff().dropna().dt.total_seconds()
        assert (diffs == 60.0).all()


def test_read_sandia_masks_out_of_range_values_without_dropping_optional_wind(tmp_path):
    nc = tmp_path / "bad.nc"
    _write_mini_nc(nc, n_days=3, start="2020-01-30", inject_bad=True)

    df = sandia_ingest.read_sandia(nc, exclude_january=True)
    assert df.attrs["rows_masked_out_of_range"]["irradiance"] == 1
    assert df.attrs["rows_masked_out_of_range"]["temp_pv_cells"] == 1
    assert df.attrs["rows_masked_out_of_range"]["wind"] == 1
    frame = sandia_ingest.detector_frame(df)
    # Only the bad POA row and bad RTD row are unusable; bad wind row remains usable with NaN wind
    assert len(frame) == 718
    assert frame["wind"].isna().sum() == 1
    q = sandia_ingest.day_quality(df)
    feb = q[q["date"] == "2020-02-01"].iloc[0]
    assert feb["rows"] == 720 and feb["usable_rows"] == 718 and feb["wind_valid_rows"] == 719
    assert not feb["excluded_january"]
    assert q[q["date"] == "2020-01-30"]["excluded_january"].iloc[0]


@pytest.mark.skipif(not sandia_ingest.DEFAULT_NC_PATH.exists(),
                    reason="local Sandia NetCDF not present in data/external/sandia/")
def test_real_sandia_2020_ingest_invariants():
    df = sandia_ingest.read_sandia(sandia_ingest.DEFAULT_NC_PATH, exclude_january=True)
    assert df.attrs["rows_raw_total"] == 527041
    assert df.attrs["rows_dropped_outside_year"] == 1
    assert df.attrs["site"]["lat"] == pytest.approx(35.0545)
    assert df.attrs["site"]["tilt_deg"] == pytest.approx(35.0)
    assert df.attrs["site"]["tz_hours"] == pytest.approx(-7.0)
    assert df.attrs["site"]["module"]["model"] == "Panasonic HIT"

    frame = sandia_ingest.detector_frame(df)
    # Feb-Dec 2020 in a leap year = 366 - 31 = 335 days
    assert frame["date"].nunique() == 335
    assert not frame["date"].str.startswith("2020-01").any()
    assert frame[BACK_SENSORS + ["T_ambient", "irradiance"]].notna().all().all()
    assert (frame["irradiance"] >= 0.0).all() and (frame["irradiance"] <= 2000.0).all()
    # Every segment must have strictly 60 s steps and stay within a single local day
    for _, g in frame.groupby("segment"):
        assert g["date"].nunique() == 1
        diffs = g["t_local"].diff().dropna().dt.total_seconds()
        assert (diffs == 60.0).all()
    # Verify exact 4-RTD mean preservation
    np.testing.assert_allclose(
        frame[BACK_SENSORS].mean(axis=1).to_numpy(),
        frame[["T1", "T2", "T3", "T4"]].mean(axis=1).to_numpy(),
        atol=1e-12,
    )
