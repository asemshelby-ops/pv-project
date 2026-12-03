"""Ingest the Jeddah rooftop weather-station sheets (docs/PREREGISTRATION.md §12).

Source: Alghamdi, Blunden, Alam, Bahaj & James, Energies 2025, 18(11), 2733; dataset
DOI 10.5258/SOTON/D3503 (CC-BY 4.0). Sheets `met_villa1_5min` / `met_villa2_5min` of
`JeddahPV.xlsx`: row 1 = names ("name | extra"), row 2 = units, "n/a" = missing, 5-min rows,
local time UTC+3. "Digital 2" [m/s] is ASSUMED to be wind speed (never a detector input).
Raw data stay in data/external/ (git-ignored).
"""
import pathlib

import numpy as np
import pandas as pd

import config

DATA_DIR = pathlib.Path("data/external/jeddah_kau")
XLSX = DATA_DIR / "JeddahPV.xlsx"
SHEETS = {1: "met_villa1_5min", 2: "met_villa2_5min"}
DT_S = 300.0
# [ASSUMPTION] fallback of §12.0: the paper's coordinates and sensor tilt were not readable
SITE = {"lat": 21.5, "lon": 39.2, "altitude_m": 0.0, "tz_hours": 3.0,
        "tilt_deg": 20.0, "azimuth_deg": 180.0}
# part of the header name (lower case) -> our column
COLUMN_KEYS = {"date": "t_local", "ambient": "Ta", "digital 2": "wind",
               "irradia": "G", "module temp": "Tm"}
VALUES = ["Tm", "Ta", "G", "wind"]
FLAT_ROWS = 13   # identical Tm over >= 60 min = 13 consecutive 5-min rows


def parse_sheet(raw):
    """`raw`: one sheet read with header=None. Returns t_local, Tm, Ta, G, wind."""
    names = [str(c).split("|")[0].strip().lower() for c in raw.iloc[0]]
    out = {}
    for key, col in COLUMN_KEYS.items():
        hits = [i for i, n in enumerate(names) if key in n]
        if len(hits) != 1:
            raise ValueError(f"expected one column containing {key!r}, found {len(hits)} in {names}")
        out[col] = raw.iloc[2:, hits[0]]          # row 2 of the sheet is the units row
    s = out["t_local"].astype(str).str.strip()
    t = pd.to_datetime(s, format="%d.%m.%Y %H:%M", errors="coerce")
    t = t.fillna(pd.to_datetime(s, format="ISO8601", errors="coerce"))   # real Excel datetimes
    df = pd.DataFrame({"t_local": t.to_numpy()})
    for col in VALUES:
        df[col] = pd.to_numeric(out[col], errors="coerce").to_numpy(dtype=float)
    df = df.dropna(subset=["t_local"]).drop_duplicates("t_local").sort_values("t_local")
    return df.reset_index(drop=True)


def read_raw(villa, xlsx=XLSX):
    """Parsed sheet of one villa; cached as CSV next to the workbook (slow to open)."""
    cache = pathlib.Path(xlsx).with_name(f"{SHEETS[villa]}.csv")
    if cache.exists():
        return pd.read_csv(cache, parse_dates=["t_local"])
    df = parse_sheet(pd.read_excel(xlsx, sheet_name=SHEETS[villa], header=None))
    df.to_csv(cache, index=False)
    return df


def _daytime(t):
    hms = pd.Series(t).dt.strftime("%H:%M:%S")
    return ((hms >= config.DAY_START) & (hms < config.DAY_END)).to_numpy()


def clean(df):
    """Drop the rows named in §12.1. Returns (clean frame, rows dropped per rule)."""
    bad = {
        "G < 0": df["G"] < 0,
        "G > 2000": df["G"] > 2000,
        "Tm outside -10..90": (df["Tm"] < -10) | (df["Tm"] > 90),
        "Ta outside 0..55": (df["Ta"] < 0) | (df["Ta"] > 55),
    }
    counts = {k: int(v.sum()) for k, v in bad.items()}
    df = df[~np.logical_or.reduce(list(bad.values()))].reset_index(drop=True)

    day = df[_daytime(df["t_local"])]
    new_run = ((day["Tm"] != day["Tm"].shift())
               | (day["t_local"].diff().dt.total_seconds() != DT_S))
    run_len = new_run.groupby(new_run.cumsum()).transform("size")
    flat = day.index[(run_len >= FLAT_ROWS) & day["Tm"].notna()]
    counts["Tm flat >= 60 min (daytime)"] = len(flat)
    return df.drop(index=flat).reset_index(drop=True), counts


def add_segments(df):
    """date, time and `segment`: >= 0 on usable daytime rows (finite Tm, Ta, G), a new
    segment at every local day and after every gap > 5 min; -1 elsewhere."""
    df = df.copy()
    df["date"] = df["t_local"].dt.strftime("%Y-%m-%d")
    df["time"] = df["t_local"].dt.strftime("%H:%M:%S")
    use = _daytime(df["t_local"]) & df[["Tm", "Ta", "G"]].notna().all(axis=1).to_numpy()
    u = df[use]
    new = (u["t_local"].diff().dt.total_seconds() != DT_S) | (u["date"] != u["date"].shift())
    df["segment"] = -1
    df.loc[use, "segment"] = new.cumsum().to_numpy() - 1
    return df


def detector_frame(villa, xlsx=XLSX):
    """Cleaned usable daytime rows of one villa plus the cleaning counts."""
    raw = read_raw(villa, xlsx)
    df, counts = clean(raw)
    df = add_segments(df)
    counts["rows read"] = len(raw)
    return df[df["segment"] >= 0].reset_index(drop=True), counts
