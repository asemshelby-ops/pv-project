"""Ingest Sandia PSEL 2020 PV Module Operating Temperature NetCDF data into the
analysis pipeline format (pre-registered exploratory transfer test, docs/PREREGISTRATION.md §7).

Source:
  Sandia National Laboratories, "PV Module Operating Temperature Data" (Driesse,
  Theristis & Stein; SAND2023-01949; DuraMAT DataHub, DOI 10.21948/2204673).
  1-minute averages over calendar year 2020 at PSEL, Albuquerque, NM (35.0545 N,
  106.54 W, 1660 m, MST = UTC-7, 35 deg fixed south-facing tilt, 325 W Panasonic HIT).

Pipeline compatibility:
  * Produces all 14 base columns of `data.schema.COLUMNS` plus `t_local`, `t_utc`,
    `date_utc`, `time_utc`, `time_source`, `segment`, and `ir_down`.
  * Four back-of-module RTDs map to `T1..T4`; `T5` is set to the row-wise mean of
    `T1..T4` when all four RTDs are valid (else NaN), so `mean(T1..T5)` equals the
    exact 4-RTD mean without changing downstream 5-sensor pipeline code or introducing
    partial-RTD dropout jumps.
  * Timestamps in `tmod_sample_data.nc` ("minutes since 2020-01-01") are already in
    local standard time (MST, UTC-7, DST-free), verified against global attribute
    `timezone = -7` and solar noon alignment.
  * By default (`exclude_january=True`), the entire month of January 2020 is excluded
    (inverter off from 15 Jan 2020, logging gap 20-30 Jan 2020; SAND2023-01949 §3).
  * Segments reset at every local day boundary and after any missing 1-minute sample
    (gap > 90 s, stricter than the 10-s protocol's 50 s bridging ceiling).
"""
import pathlib

import h5py
import numpy as np
import pandas as pd

import config
from data.schema import BACK_SENSORS, COLUMNS

DEFAULT_NC_PATH = pathlib.Path("data/external/sandia/tmod_sample_data.nc")
DT_S = 60.0
GAP_RESET_S = 90.0  # > 1 missing 1-min sample (>= 120 s step) starts a new segment

# Physical range guards (pre-registered in docs/PREREGISTRATION.md §7.2)
TEMP_MIN_C = -40.0
TEMP_MAX_C = 120.0
TA_MIN_C = -40.0
TA_MAX_C = 80.0
POA_MIN_WM2 = 0.0
POA_MAX_WM2 = 2000.0
WIND_MIN_MS = 0.0
WIND_MAX_MS = 60.0

DEFAULT_SITE = {
    "lat": 35.0545,
    "lon": -106.54,
    "altitude_m": 1660.0,
    "tz_hours": -7.0,
    "tilt_deg": 35.0,
    "azimuth_deg": 180.0,
    "source": "Sandia Labs",
    "processing": "PV Performance Labs",
    "doi": "10.21948/2204673",
    "report": "SAND2023-01949",
}

REQUIRED = BACK_SENSORS + ["T_ambient", "irradiance"]


def _decode_attr(val):
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    if isinstance(val, np.ndarray):
        if val.size == 1:
            return _decode_attr(val.item())
        return [val.tolist()]
    if isinstance(val, (np.floating, np.integer)):
        return val.item()
    return val


def site_metadata(path=DEFAULT_NC_PATH):
    """Read site and module attributes from the Sandia NetCDF file."""
    path = pathlib.Path(path)
    meta = dict(DEFAULT_SITE)
    with h5py.File(path, "r") as f:
        ga = {k: _decode_attr(v) for k, v in f.attrs.items()}
        if "latitude" in ga:
            meta["lat"] = float(ga["latitude"])
        if "longitude" in ga:
            meta["lon"] = float(ga["longitude"])
        if "altitude" in ga:
            meta["altitude_m"] = float(ga["altitude"])
        if "timezone" in ga:
            meta["tz_hours"] = float(ga["timezone"])
        if "tilt" in ga:
            meta["tilt_deg"] = float(ga["tilt"])
        if "orient" in ga:
            meta["azimuth_deg"] = float(ga["orient"])
        for k in ("source", "processing", "comment"):
            if k in ga:
                meta[k] = str(ga[k])
        if "temp_pv" in f:
            pa = {k: _decode_attr(v) for k, v in f["temp_pv"].attrs.items()
                  if k not in ("DIMENSION_LIST", "REFERENCE_LIST", "CLASS", "NAME",
                               "_Netcdf4Coordinates", "_FillValue", "_Netcdf4Dimid")}
            meta["module"] = pa
    return meta


def january_exclusion_window():
    """Pre-registered exclusion table for January 2020 (inverter off 15 Jan, gap 20-30 Jan)."""
    return pd.DataFrame([{
        "start": pd.Timestamp("2020-01-01 00:00:00"),
        "end": pd.Timestamp("2020-01-31 23:59:59"),
        "reason": "january_2020_inverter_off_and_gap",
    }])


def _parse_time_origin(units_str):
    """Parse CF 'minutes since YYYY-MM-DD...' into a pandas Timestamp."""
    text = str(units_str).strip()
    prefix = "minutes since "
    if not text.lower().startswith(prefix):
        raise ValueError(f"unsupported NetCDF time units: {units_str!r}")
    return pd.Timestamp(text[len(prefix):].strip())


def read_sandia(path=DEFAULT_NC_PATH, exclude_january=True, year_only=2020,
                day_start=config.DAY_START, day_end=config.DAY_END):
    """Load the Sandia PSEL NetCDF dataset into the NASIM analysis pipeline format.

    Parameters
    ----------
    path : path-like
        Path to `tmod_sample_data.nc`.
    exclude_january : bool, default True
        When True, all rows in 2020-01 are assigned `segment = -1` (pre-registered
        exclusion for inverter-off period starting 15 Jan and 20-30 Jan logging gap).
    year_only : int or None, default 2020
        Drop trailing rows outside calendar year `year_only` (e.g. `2021-01-01 00:00:00`).
    day_start, day_end : str
        Local standard time (MST, UTC-7) daytime window (`[day_start, day_end)`).

    Returns
    -------
    pandas.DataFrame
        DataFrame with all `data.schema.COLUMNS`, `t_local`, `t_utc`, `date_utc`,
        `time_utc`, `time_source`, `segment`, `ir_down`, and `df.attrs` metadata.
    """
    path = pathlib.Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Sandia NetCDF file not found: {path}")

    meta = site_metadata(path)
    with h5py.File(path, "r") as f:
        time_ds = f["time"]
        origin = _parse_time_origin(_decode_attr(time_ds.attrs.get("units", "minutes since 2020-01-01")))
        mins = np.asarray(time_ds[()], dtype=np.int64)
        poa = np.asarray(f["poa_global"][()], dtype=np.float64)
        ta = np.asarray(f["temp_air"][()], dtype=np.float64)
        ws = np.asarray(f["wind_speed"][()], dtype=np.float64)
        tpv = np.asarray(f["temp_pv"][()], dtype=np.float64)
        ir_down = (np.asarray(f["ir_down"][()], dtype=np.float64)
                   if "ir_down" in f else np.full(len(mins), np.nan))

    if tpv.ndim != 2 or tpv.shape[1] != 4:
        raise ValueError(f"expected temp_pv shape (N, 4), got {tpv.shape}")

    t_local = origin + pd.to_timedelta(mins, unit="m")
    n_raw_total = len(mins)

    # Mask physically impossible values before assembling the DataFrame
    bad_poa = (poa < POA_MIN_WM2) | (poa > POA_MAX_WM2)
    bad_ta = (ta < TA_MIN_C) | (ta > TA_MAX_C)
    bad_ws = (ws < WIND_MIN_MS) | (ws > WIND_MAX_MS)
    bad_tpv = (tpv < TEMP_MIN_C) | (tpv > TEMP_MAX_C)
    poa = np.where(bad_poa, np.nan, poa)
    ta = np.where(bad_ta, np.nan, ta)
    ws = np.where(bad_ws, np.nan, ws)
    tpv = np.where(bad_tpv, np.nan, tpv)

    all4_ok = np.isfinite(tpv).all(axis=1)
    t5 = np.where(all4_ok, np.mean(tpv, axis=1), np.nan)

    tz_offset = pd.Timedelta(hours=meta["tz_hours"])
    t_utc = (t_local - tz_offset).tz_localize("UTC")

    n = len(t_local)
    df = pd.DataFrame({
        "date": t_local.strftime("%Y-%m-%d"),
        "time": t_local.strftime("%H:%M:%S"),
        "T1": tpv[:, 0],
        "T2": tpv[:, 1],
        "T3": tpv[:, 2],
        "T4": tpv[:, 3],
        "T5": t5,
        "T_ambient": ta,
        "humidity": np.full(n, np.nan),
        "irradiance": poa,
        "voltage": np.full(n, np.nan),
        "current": np.full(n, np.nan),
        "power": np.full(n, np.nan),
        "wind": ws,
        "ir_down": ir_down,
        "t_local": t_local,
        "t_utc": t_utc,
        "date_utc": t_utc.strftime("%Y-%m-%d"),
        "time_utc": t_utc.strftime("%H:%M:%S"),
        "time_source": "sandia_mst",
    })

    if year_only is not None:
        keep_year = df["t_local"].dt.year == int(year_only)
        rows_dropped_outside_year = int((~keep_year).sum())
        df = df.loc[keep_year].reset_index(drop=True)
    else:
        rows_dropped_outside_year = 0

    df = df.drop_duplicates("t_local").sort_values("t_local").reset_index(drop=True)

    in_window = (df["time"] >= day_start) & (df["time"] < day_end)
    in_jan = df["date"].str.startswith("2020-01")
    req_ok = df[REQUIRED].notna().all(axis=1)
    use = in_window & req_ok & (~in_jan if exclude_january else True)

    u = df.loc[use]
    dt_prev = u["t_local"].diff().dt.total_seconds()
    new_seg = dt_prev.isna() | (dt_prev > GAP_RESET_S) | (u["date"] != u["date"].shift())
    df["segment"] = -1
    if len(u):
        df.loc[use, "segment"] = new_seg.cumsum().to_numpy(dtype=np.int64) - 1

    # Record audit diagnostics in attrs
    df.attrs["dt_s"] = DT_S
    df.attrs["site"] = meta
    df.attrs["exclude_january"] = bool(exclude_january)
    df.attrs["rows_raw_total"] = n_raw_total
    df.attrs["rows_dropped_outside_year"] = rows_dropped_outside_year
    df.attrs["rows_january_total"] = int(in_jan.sum())
    df.attrs["rows_january_daytime"] = int((in_jan & in_window).sum())
    df.attrs["rows_masked_out_of_range"] = {
        "irradiance": int(bad_poa.sum()),
        "T_ambient": int(bad_ta.sum()),
        "wind": int(bad_ws.sum()),
        "temp_pv_cells": int(bad_tpv.sum()),
    }
    df.attrs["rows_partial_rtd_dropped"] = int((np.isfinite(tpv).any(axis=1) & ~all4_ok).sum())
    df.attrs["license_note"] = (
        "Publicly available via DuraMAT DataHub (DOI 10.21948/2204673, private=False, "
        "OSTI availability=Public) and SAND2023-01949 (Unlimited Release); no explicit "
        "SPDX license_id is declared in DuraMAT metadata (license_id=None) or NetCDF "
        "attributes — raw data is kept local and never committed."
    )
    return df


def detector_frame(df):
    """Only the usable daytime rows a detector may see, in chronological order."""
    return df[df["segment"] >= 0].reset_index(drop=True)


def day_quality(df, day_start=config.DAY_START, day_end=config.DAY_END):
    """Per local day: rows in the daytime window, usable rows, completeness, segments."""
    w = df[(df["time"] >= day_start) & (df["time"] < day_end)]
    start, end = (pd.Timedelta(x) for x in (day_start, day_end))
    expected = int(round((end - start).total_seconds() / DT_S))
    g = w.groupby("date", sort=True)
    q = pd.DataFrame({
        "rows": g.size(),
        "usable_rows": g["segment"].apply(lambda s: int((s >= 0).sum())),
        "segments": g["segment"].apply(lambda s: int(s[s >= 0].nunique())),
        "wind_valid_rows": g["wind"].apply(lambda s: int(s.notna().sum())),
    })
    q["completeness"] = q["usable_rows"] / expected
    q["excluded_january"] = q.index.str.startswith("2020-01")
    return q.reset_index()
