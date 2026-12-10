"""Fetch and convert NREL OEDI PVDAQ System 4 (1-min) daily Parquet files.

Source: NREL Open Energy Data Initiative (OEDI) PVDAQ public S3 bucket
  s3://oedi-data-lake/pvdaq/parquet/pvdata/system_id=4/
System 4 ("NREL x-Si -1"): Golden, CO (39.7406 N, -105.1774 E, MST UTC-7,
fixed ground mount, 40 deg tilt, 180 deg south).

Usage:
  python -m dl.nrel_sys4_fetch --start 2015-01-01 --end 2016-12-31 \
      --out data/external/nrel_pvdaq_sys4/nrel_sys4_2015_2016.parquet

Follow with `dl.ingest` (averages `module_temp_1..3` row-wise after `-7999`
masking):
  python -m dl.ingest \
      --src data/external/nrel_pvdaq_sys4/nrel_sys4_2015_2016.parquet \
      --out out/dl_readiness/nrel_sys4_1min.parquet \
      --tz -7 --lat 39.7406 --lon -105.1774 --tilt 40 --azimuth 180 \
      --map Tm=module_temp_1,module_temp_2,module_temp_3 \
      --map Ta=ambient_temp --map G=poa_irradiance --map P=dc_power
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import io
import pathlib
import urllib.error
import urllib.request

import numpy as np
import pandas as pd

S3_BASE = "https://oedi-data-lake.s3.amazonaws.com"
SYSTEM_ID = 4

# Verified against OEDI PVDAQ System 4 daily Parquet files and nrel_sys4_2015_2016.parquet.
METRICS: dict[int, str] = {
    313: "poa_irradiance",
    314: "dc_power",
    320: "ambient_temp",
    321: "module_temp_1",
    322: "module_temp_2",
    323: "module_temp_3",
}
OUT_COLS = ["timestamp", *METRICS.values()]

# Campbell Scientific datalogger sentinel (-7999.0, including partial-minute averages
# such as -1078.6 W/m^2 when a 1-min bin blends normal samples with -7999 reads).
SENTINEL_MAX = -1000.0

SITE_META = {
    "lat": 39.7406,
    "lon": -105.1774,
    "tz": -7.0,
    "tilt": 40.0,
    "azimuth": 180.0,
}


def day_url(day: dt.date, system_id: int = SYSTEM_ID) -> str:
    return (
        f"{S3_BASE}/pvdaq/parquet/pvdata/system_id={system_id}"
        f"/year={day.year}/month={day.month}/day={day.day}"
        f"/system_{system_id}__date_{day.year}_{day.month:02d}_{day.day:02d}.snappy.000.parquet"
    )


def convert_long_frame(raw: pd.DataFrame) -> pd.DataFrame:
    """Convert one or more long-format OEDI PVDAQ rows into the wide 1-min schema.

    Masks Campbell Scientific `-7999` sentinels (`value <= -7000`) to NaN per sensor
    before pivoting so `dl.ingest` averages only valid thermocouple channels.
    """
    if raw.empty:
        return pd.DataFrame(columns=OUT_COLS)
    sub = raw.loc[raw["metric_id"].isin(METRICS), ["measured_on", "metric_id", "value"]].copy()
    if sub.empty:
        return pd.DataFrame(columns=OUT_COLS)
    sub["value"] = pd.to_numeric(sub["value"], errors="coerce").astype("float64")
    sub.loc[sub["value"] <= SENTINEL_MAX, "value"] = np.nan
    sub["col"] = sub["metric_id"].map(METRICS)
    wide = sub.pivot_table(index="measured_on", columns="col", values="value", aggfunc="first")
    for c in METRICS.values():
        if c not in wide.columns:
            wide[c] = np.nan
    wide = wide[list(METRICS.values())].sort_index().reset_index()
    wide = wide.rename(columns={"measured_on": "timestamp"})
    wide["timestamp"] = pd.to_datetime(wide["timestamp"]).astype("datetime64[ns]")
    return wide[OUT_COLS]


def fetch_day(day: dt.date, timeout: float = 30.0, retries: int = 3) -> pd.DataFrame:
    url = day_url(day)
    last_err: Exception | None = None
    for _ in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = resp.read()
            raw = pd.read_parquet(io.BytesIO(data), columns=["measured_on", "metric_id", "value"])
            return convert_long_frame(raw)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return pd.DataFrame(columns=OUT_COLS)
            last_err = e
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def date_range(start: dt.date, end: dt.date) -> list[dt.date]:
    days = []
    cur = start
    while cur <= end:
        days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def fetch_range(start: dt.date, end: dt.date, workers: int = 12) -> pd.DataFrame:
    days = date_range(start, end)
    frames: dict[dt.date, pd.DataFrame] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_day, d): d for d in days}
        for fut in as_completed(futs):
            d = futs[fut]
            frames[d] = fut.result()
    ordered = [frames[d] for d in days if not frames[d].empty]
    if not ordered:
        return pd.DataFrame(columns=OUT_COLS)
    df = pd.concat(ordered, ignore_index=True)
    df = df.drop_duplicates(subset=["timestamp"], keep="first").sort_values("timestamp").reset_index(drop=True)
    return df[OUT_COLS]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Fetch and convert NREL OEDI PVDAQ System 4 1-min Parquet data.")
    ap.add_argument("--start", default="2015-01-01", help="Start date inclusive (YYYY-MM-DD)")
    ap.add_argument("--end", default="2016-12-31", help="End date inclusive (YYYY-MM-DD)")
    ap.add_argument("--out", default="data/external/nrel_pvdaq_sys4/nrel_sys4_2015_2016.parquet",
                    help="Output Parquet path")
    ap.add_argument("--workers", type=int, default=12, help="Parallel download threads")
    args = ap.parse_args(argv)

    start = dt.date.fromisoformat(args.start)
    end = dt.date.fromisoformat(args.end)
    df = fetch_range(start, end, workers=args.workers)
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_path, index=False)
    print(f"Wrote {len(df):,} rows ({df['timestamp'].min()} .. {df['timestamp'].max()}) to {out_path}")
    for c in METRICS.values():
        print(f"  {c}: {int(df[c].isna().sum()):,} NaN")


if __name__ == "__main__":
    main()
