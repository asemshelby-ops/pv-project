"""Map a new data set to the internal schema and print a data-quality report.

  python -m dl.ingest --src <folder or file> --out <file.parquet> [--tz 3 --lat 21.5 --lon 39.2]
                      [--map Tm="Module Temp" --map wind="Digital 2"] [--sheet NAME]

Contract: docs/DL_DATA_CONTRACT.md. Output columns: t_local (naive local standard time),
Tm, Ta, G, wind, P (NaN when absent); site, resolution and column mapping in the parquet
metadata (DataFrame.attrs). Spikes are counted with the existing 5-min labeller
(analysis.jeddah_transfer.label) on 5-min means, so every data set is counted the same way.
Raw data are never committed (data/ and out/ are git-ignored).
"""
import argparse
import json
import math
import pathlib
import sys
import zoneinfo

import numpy as np
import pandas as pd

import config
from analysis import jeddah_ingest, jeddah_transfer, sandia_ingest
from data.schema import BACK_SENSORS

VALUES = ["Tm", "Ta", "G", "wind", "P"]
REQUIRED = ["Tm", "Ta", "G"]
# target -> (exact names, substrings), lower case; header text after "|" is ignored
NAMES = {
    "Tm": (["tm", "tmod", "t_mod", "t_module", "temp_pv", "t_back"],
           ["module temp", "module_temp", "back temp", "backsheet", "panel temp", "temp_pv"]),
    "Ta": (["ta", "tamb", "t_amb", "t_ambient", "temp_air", "t_air"],
           ["ambient", "air temp", "air_temp", "temp_air"]),
    "G": (["g", "poa", "g_poa", "poa_global", "ghi", "irradiance"],
          ["irradia", "poa", "pyrano", "ghi", "irr_"]),
    "wind": (["wind", "ws", "wind_speed"], ["wind_s", "ws_"]),
    "P": (["p", "power", "pac", "pdc", "p_ac", "p_dc"], ["power"]),
}
TIME_NAMES = (["t_local", "timestamp", "datetime", "date_time", "time"], ["time"])
RANGES = {"Tm": (sandia_ingest.TEMP_MIN_C, sandia_ingest.TEMP_MAX_C),
          "Ta": (sandia_ingest.TA_MIN_C, sandia_ingest.TA_MAX_C),
          "G": (sandia_ingest.POA_MIN_WM2, sandia_ingest.POA_MAX_WM2),
          "wind": (sandia_ingest.WIND_MIN_MS, sandia_ingest.WIND_MAX_MS)}
MAX_DT_S = 300.0          # 5-min accepted; 1-min preferred
MIN_DAYS, MIN_SPIKES = 60, 100      # contract minimum (docs/DL_DATA_CONTRACT.md §3)
DAY_COMPLETE = 0.8        # a usable day has >= 80 % of its daytime rows
DAY_S = (pd.Timedelta(config.DAY_END) - pd.Timedelta(config.DAY_START)).total_seconds()
TABLES = (".csv", ".txt", ".xlsx", ".xls", ".parquet")


def _key(name):
    return str(name).split("|")[0].strip().lower()


def find_column(columns, exact, subs, what):
    keys = [_key(c) for c in columns]
    hits = [c for c, k in zip(columns, keys) if k in exact]
    if not hits:
        hits = [c for c, k in zip(columns, keys) if any(s in k for s in subs)]
    if len(hits) > 1:
        raise SystemExit(f"{what}: several columns match {hits}; choose one with --map {what}=<column>")
    return hits[0] if hits else None


def resolve(columns, name, tgt):
    """A --map name: the full header or its part before '|', case ignored."""
    hits = [c for c in columns if c == name or _key(c) == _key(name)]
    if len(hits) != 1:
        raise SystemExit(f"--map {tgt}={name}: {len(hits)} matching columns in {list(columns)}")
    return hits[0]


def map_columns(columns, overrides):
    """target -> list of source columns (a list for Tm means the mean of several sensors)."""
    out = {}
    for tgt, (exact, subs) in NAMES.items():
        if tgt in overrides:
            out[tgt] = [resolve(columns, c, tgt) for c in overrides[tgt].split(",")]
        else:
            c = find_column(columns, exact, subs, tgt)
            out[tgt] = [c] if c is not None else []
    return out


def _offset_hours(text):
    """'+03:00' / '-0530' / 'Z' at the end of a timestamp -> hours east of UTC."""
    if text.endswith("Z"):
        return 0.0
    m = text[-6:].replace(":", "")[-5:]
    return (-1 if m[0] == "-" else 1) * (int(m[1:3]) + int(m[3:5]) / 60.0)


def parse_time(s, tz):
    """Timestamps -> naive local standard time at a fixed UTC offset `tz` (hours).
    Aware stamps are converted (tz defaults to their most common offset); naive stamps
    need `tz` and are taken as already local standard time. Returns (t_local, tz, note)."""
    s = s.astype(str).str.strip()
    aware = s.str.contains(r"(?:Z|[+-]\d\d:?\d\d)$", regex=True)
    note = ""
    if aware.mean() > 0.5:
        offs = s[aware].map(_offset_hours)
        if offs.nunique() > 1:
            note = f"several UTC offsets in the source {sorted(offs.unique())} (DST?); converted to one fixed offset"
        t = pd.to_datetime(s, utc=True, format="ISO8601", errors="coerce")
        tz = float(offs.mode()[0]) if tz is None else fixed_offset(tz, t.dropna().dt.tz_localize(None))
        return (t + pd.Timedelta(hours=tz)).dt.tz_localize(None), tz, note
    if tz is None:
        raise SystemExit("timestamps carry no time zone: pass --tz <hours east of UTC, or a name "
                         "without daylight saving such as Asia/Riyadh> (contract §2)")
    t = pd.to_datetime(s, format="ISO8601", errors="coerce")
    if t.isna().mean() > 0.5:
        t = pd.to_datetime(s, dayfirst=True, format="mixed", errors="coerce")
        note = "timestamps not ISO 8601; parsed day-first - check the date range"
    return t, fixed_offset(tz, t.dropna()), note


def fixed_offset(tz, t):
    """--tz as hours east of UTC or an IANA name (Asia/Riyadh). A name must keep one UTC
    offset over the data period (no daylight saving time); otherwise the run stops."""
    try:
        return float(tz)
    except ValueError:
        pass
    zone = zoneinfo.ZoneInfo(tz)
    days = pd.date_range(t.min().floor("D"), t.max().ceil("D"), freq="D")
    offs = {zone.utcoffset(d.to_pydatetime()).total_seconds() / 3600.0 for d in days}
    if len(offs) != 1:
        raise SystemExit(f"--tz {tz} changes its UTC offset in this period {sorted(offs)} "
                         "(daylight saving): pass the standard offset in hours instead")
    return offs.pop()


def read_table(path, sheet=None):
    if path.suffix == ".parquet":
        return pd.read_parquet(path)
    if path.suffix in (".xlsx", ".xls"):
        return pd.read_excel(path, sheet_name=sheet or 0)
    return pd.read_csv(path, sep=None, engine="python")


def from_table(raw, overrides, tz):
    cols = list(raw.columns)
    if "time" not in overrides and {"date", "time"} <= {_key(c) for c in cols}:
        k = {_key(c): c for c in cols}           # our own logger: separate date and time columns
        stamp = raw[k["date"]].astype(str) + " " + raw[k["time"]].astype(str)
    else:
        tcol = (resolve(cols, overrides["time"], "time") if "time" in overrides
                else find_column(cols, *TIME_NAMES, "time"))
        if tcol is None:
            raise SystemExit(f"no timestamp column in {cols}; pass --map time=<column>")
        stamp = raw[tcol]
    t, tz, note = parse_time(stamp, tz)
    m = map_columns(cols, overrides)
    df = pd.DataFrame({"t_local": t.to_numpy()})
    for tgt in VALUES:
        v = raw[m[tgt]].apply(pd.to_numeric, errors="coerce") if m[tgt] else None
        df[tgt] = v.mean(axis=1).to_numpy(dtype=float) if v is not None else np.nan
    return df, {k: v for k, v in m.items() if v}, tz, note


def from_sandia(path):
    """The Sandia NetCDF file through its existing loader (usable daytime rows, January out)."""
    df = sandia_ingest.read_sandia(path)
    site = df.attrs["site"]
    one = sandia_ingest.detector_frame(df)
    out = pd.DataFrame({"t_local": one["t_local"], "Tm": one[BACK_SENSORS].mean(axis=1),
                        "Ta": one["T_ambient"], "G": one["irradiance"], "wind": one["wind"],
                        "P": np.nan})
    mapping = {"Tm": BACK_SENSORS, "Ta": ["T_ambient"], "G": ["irradiance (POA)"], "wind": ["wind"]}
    return out, mapping, site, "Sandia loader: daytime usable rows only, January 2020 excluded (prereg §7)"


def ingest(src, tz=None, lat=None, lon=None, tilt=None, azimuth=None, overrides=None, sheet=None):
    """Returns the internal frame with attrs (site, dt_s, mapping, notes, masked)."""
    src, overrides = pathlib.Path(src), overrides or {}
    files = sorted(p for p in src.iterdir() if p.suffix.lower() in TABLES + (".nc",)) if src.is_dir() else [src]
    if not files:
        raise SystemExit(f"no data file ({', '.join(TABLES + ('.nc',))}) in {src}")
    notes = []
    if any(p.suffix == ".nc" for p in files):
        if len(files) != 1:
            raise SystemExit("a NetCDF source must be the only file (only the Sandia layout is supported)")
        df, mapping, site, note = from_sandia(files[0])
        notes.append(note)
    else:
        parts = []
        for p in files:
            d, mapping, tz, note = from_table(read_table(p, sheet), overrides, tz)
            parts.append(d)
            notes += [f"{p.name}: {note}"] if note else []
        df = pd.concat(parts, ignore_index=True)
        if lat is None or lon is None:
            raise SystemExit("--lat and --lon are needed (sun angle of the spike label, contract §2)")
        site = {"lat": lat, "lon": lon, "tz_hours": tz,
                "tilt_deg": 20.0 if tilt is None else tilt,
                "azimuth_deg": 180.0 if azimuth is None else azimuth}
        if tilt is None or azimuth is None:
            notes.append("tilt/azimuth not given: ASSUMED 20 deg / 180 deg (clear-sky index only)")
    missing = [c for c in REQUIRED if c not in mapping]
    if missing:
        raise SystemExit(f"required column(s) {missing} not found; pass --map <target>=<column> "
                         f"(found: {mapping})")
    n_read = len(df)
    df = df.dropna(subset=["t_local"]).drop_duplicates("t_local").sort_values("t_local").reset_index(drop=True)
    masked = {}
    for c, (lo, hi) in RANGES.items():
        bad = (df[c] < lo) | (df[c] > hi)
        masked[c] = int(bad.sum())
        df.loc[bad, c] = np.nan
    steps = df["t_local"].diff().dt.total_seconds()
    df.attrs = {"site": {k: (float(v) if isinstance(v, (int, float)) else v) for k, v in site.items()},
                "dt_s": float(steps[steps > 0].median()),
                "mapping": {k: list(v) for k, v in mapping.items()},
                "files": [p.name for p in files], "rows_read": n_read,
                "masked_out_of_range": masked, "notes": notes}
    return df


def to_5min(df, dt_s, bin_s=300):
    """Means over (t - 5 min, t], labelled t; a bin needs >= 80 % of its samples with Tm, Ta, G.
    For 1-min data this is analysis.jeddah_after.resample_5min; for 5-min data the identity."""
    s = df.dropna(subset=["Tm", "Ta", "G"]).set_index("t_local")[["Tm", "Ta", "G", "wind"]]
    r = s.resample(f"{bin_s}s", closed="right", label="right")
    return r.mean()[r["Tm"].count() >= math.ceil(0.8 * bin_s / dt_s)].reset_index()


def label_5min(df):
    """5-min detector frame (usable daytime rows, segments) and its spike events."""
    frame = jeddah_ingest.add_segments(to_5min(df, df.attrs["dt_s"]))
    frame = frame[frame["segment"] >= 0].reset_index(drop=True)
    return frame, jeddah_transfer.label(frame, df.attrs["site"])


def flat_runs(day, dt):
    """Stuck-sensor flag, reported and never removed: daytime runs of identical Tm without a
    gap lasting >= 60 min (the Jeddah rule: 13 rows at 5 min). Returns (sorted times, runs)."""
    t, tm = day["t_local"], day["Tm"]
    new = (tm != tm.shift()) | (t.diff().dt.total_seconds() != dt) | (t.dt.date != t.dt.date.shift())
    run = new.cumsum()
    flat = (run.map(run.value_counts()) >= round(3600.0 / dt) + 1).to_numpy()
    return np.sort(t[flat].to_numpy()), int(run[flat].nunique())


def complete_days(df):
    """Sorted local days with >= 80 % of their daytime rows usable (Tm, Ta, G) - contract §3."""
    hms = df["t_local"].dt.strftime("%H:%M:%S")
    ok = (hms >= config.DAY_START) & (hms < config.DAY_END) & df[REQUIRED].notna().all(axis=1)
    share = df.loc[ok, "t_local"].dt.strftime("%Y-%m-%d").value_counts() / (DAY_S / df.attrs["dt_s"])
    return sorted(share.index[share >= DAY_COMPLETE])


def quality(df):
    """Data-quality report as a dict (also the contract verdicts)."""
    a, dt = df.attrs, df.attrs["dt_s"]
    t = df["t_local"]
    hms = t.dt.strftime("%H:%M:%S")
    ok = ((hms >= config.DAY_START) & (hms < config.DAY_END)
          & df[REQUIRED].notna().all(axis=1))
    day = df.loc[ok, "t_local"]
    date = day.dt.strftime("%Y-%m-%d")
    step = day.diff().dt.total_seconds()
    gap = (step > 1.5 * dt) & (date == date.shift())
    usable_days = len(complete_days(df))
    _, ev = label_5min(df)
    valid = ev[ev["valid"]]
    flat_t, n_runs = flat_runs(df.loc[ok, ["t_local", "Tm"]], dt)
    touched = (np.searchsorted(flat_t, valid["end"].to_numpy(), "right")
               > np.searchsorted(flat_t, valid["start"].to_numpy(), "right"))
    tm_day = df.loc[ok, "Tm"]
    rep = {
        "files": a["files"], "mapping": a["mapping"], "site": a["site"],
        "rows_read": a["rows_read"], "rows_kept": len(df),
        "date_range": [str(t.min()), str(t.max())],
        "resolution_s": dt, "share_of_steps_at_resolution": round(float((t.diff().dt.total_seconds() == dt).mean()), 3),
        "daytime_rows_usable": int(ok.sum()), "days_with_data": int(date.nunique()),
        "days_complete_ge_80pct": usable_days,
        "gaps_in_daytime": int(gap.sum()),
        "longest_daytime_gap_min": round(float(step[gap].max() / 60.0), 1) if gap.any() else 0.0,
        "missing_share": {c: round(float(df[c].isna().mean()), 3) for c in VALUES},
        "masked_out_of_range": a["masked_out_of_range"],
        "flat_Tm_runs_ge_60min": n_runs, "flat_Tm_rows": len(flat_t),
        "spikes_touching_flat_runs": int(touched.sum()),
        "whole_degree_Tm_share": round(float((tm_day.round(2) % 1 == 0).mean()), 3),
        "spikes_valid": len(valid),
        "spikes_by_cause": {c: int((valid["cause"] == c).sum()) for c in jeddah_transfer.CAUSES},
        "spikes_per_complete_day": round(len(valid) / max(usable_days, 1), 2),
        "notes": a["notes"],
    }
    g_day = df.loc[ok, "G"]
    if len(g_day) and g_day.median() < 5:
        rep["notes"].append("daytime G median < 5: irradiance probably in kW/m2, not W/m2")
    if len(tm_day) and tm_day.median() > 150:
        rep["notes"].append("Tm median > 150: temperatures probably in kelvin")
    rep["verdict"] = {
        "required_columns": "PASS",
        "resolution": "PREFERRED" if dt <= 60 else ("ACCEPTED" if dt <= MAX_DT_S else "REJECTED"),
        "length": "PASS" if usable_days >= MIN_DAYS else
                  f"WARNING: below provisional minimum ({MIN_DAYS} complete days), see Step 3b",
        "spikes": "PASS" if len(valid) >= MIN_SPIKES else
                  f"WARNING: below provisional minimum ({MIN_SPIKES} valid spikes), see Step 3b",
    }
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", required=True, help="folder (all tables, one site) or one file")
    ap.add_argument("--out", required=True, help="output .parquet")
    ap.add_argument("--tz", help="hours east of UTC, or an IANA name without daylight saving "
                    "(Asia/Riyadh); required when timestamps carry no offset")
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lon", type=float)
    ap.add_argument("--tilt", type=float)
    ap.add_argument("--azimuth", type=float)
    ap.add_argument("--sheet", help="Excel sheet name (default: first)")
    ap.add_argument("--map", action="append", default=[], metavar="TARGET=COLUMN",
                    help="force a column: time, Tm (comma list = mean), Ta, G, wind, P")
    a = ap.parse_args(argv)
    overrides = dict(m.split("=", 1) for m in a.map)
    df = ingest(a.src, a.tz, a.lat, a.lon, a.tilt, a.azimuth, overrides, a.sheet)
    rep = quality(df)
    print(json.dumps(rep, indent=2, default=str))
    for k, v in rep["verdict"].items():
        if v.startswith("WARNING"):
            print(f"{k}: {v}", file=sys.stderr)
    if rep["verdict"]["resolution"] == "REJECTED":
        print(f"NOT WRITTEN: resolution {rep['resolution_s']} s is coarser than {MAX_DT_S:.0f} s", file=sys.stderr)
        return 1
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    out.with_suffix(".report.json").write_text(json.dumps(rep, indent=2, default=str))
    print(f"wrote {out} ({len(df)} rows) and {out.with_suffix('.report.json').name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
