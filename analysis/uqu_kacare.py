"""Audit, clean, and analyze the K.A.CARE 15-minute solar/weather record at UQU Makkah.

Reads the K.A.CARE Renewable Resource Atlas Advanced Bundle CSV for Umm Al-Qura
University (Makkah, 295 m, 2015-03-01 to 2022-05-01), verifies timestamps against
solar geometry, flags and masks sensor fault blocks, transposes measured GHI/DHI/DNI
to the rig's 20 deg south plane (Hay-Davies), and compares measured Makkah ground
climatology against the PVGIS v5.3 tables in config.py.

This dataset has NO module temperature (Tm) and is at 15-min (900 s) resolution,
so it is NOT used to train the spike detector (docs/DL_DATA_CONTRACT.md). It is used
for:
  1. Site climate & spike-driver characterization (wind lulls, cloud rebounds, RH, Ta).
  2. Digital-twin sensitivity comparison vs PVGIS [SIM] (without modifying config.py).
  3. Day-1 December hardware validation reference curve (PYR20 & RTC check).

Run:
    python -m analysis.uqu_kacare             # full run (clean parquet + figures + twin [SIM])
    python -m analysis.uqu_kacare --no-twin   # skip the ~2 min C twin comparison
"""
import argparse
import contextlib
import json
import pathlib
import sys

import numpy as np
import pandas as pd
import pvlib

import config

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CSV = (
    ROOT
    / "data/external/uqu_kacare/Umm Al Qura University"
    / "Umm Al Qura University_15-Minute Data 03-01-2015_05-31-2022.csv"
)
OUT_DIR = ROOT / "out/uqu_kacare"
FIG_DIR = ROOT / "docs/uqu_kacare"

# UQU Al-Abidiyah campus coordinates (matches docs/TWIN_MAKKAH.md; elevation from CSV header)
UQU_LAT = 21.3316
UQU_LON = 39.9498
UQU_ALT_M = 295.0
UQU_TZ = "Asia/Riyadh"

# Quality thresholds (documented in docs/UQU_KACARE_CLIMATE.md)
CLOSURE_MAX_WM2 = 50.0
GHI_MAX_WM2 = 1200.0
GHI_MAX_REL_UNC = 0.25
CLEAN_YEARS = (2015, 2016, 2017, 2018)
POST_OUTAGE_YEARS = (2020, 2021, 2022)
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS_IN_MONTH = (31.0, 28.25, 31.0, 30.0, 31.0, 30.0, 31.0, 31.0, 30.0, 31.0, 30.0, 31.0)


def read_header_metadata(csv_path):
    """Parse the 9-line K.A.CARE metadata banner at the top of the CSV."""
    meta = {}
    with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
        for i in range(11):
            line = f.readline().strip()
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    return meta


def load_raw(csv_path=DEFAULT_CSV):
    """Load the K.A.CARE 15-min CSV with parsed end-of-interval AST timestamps."""
    csv_path = pathlib.Path(csv_path)
    meta = read_header_metadata(csv_path)
    df = pd.read_csv(csv_path, skiprows=11, low_memory=False)
    dt = pd.to_datetime(df["DateTime"], format="%d-%m-%Y %I:%M %p", errors="raise")
    if not dt.is_monotonic_increasing:
        raise ValueError("Timestamps are not strictly monotonic increasing")
    if dt.duplicated().any():
        raise ValueError(f"Found {int(dt.duplicated().sum())} duplicate timestamps")
    df = df.drop(columns=["DateTime"]).set_index(dt)
    df.index.name = "t_local"
    # Replace documented K.A.CARE -9900 sentinel if present anywhere
    df = df.replace(-9900, np.nan)
    return df, meta


def clean_and_audit(raw, lat=UQU_LAT, lon=UQU_LON, alt_m=UQU_ALT_M):
    """Verify solar alignment, flag & mask sensor faults, transpose POA, return (clean_df, audit)."""
    df = raw.copy()
    # End-of-interval AST (UTC+3): midpoint is t - 7.5 min
    times_mid = (df.index - pd.Timedelta(minutes=7.5)).tz_localize(UQU_TZ)
    sp = pvlib.solarposition.get_solarposition(times_mid, lat, lon, altitude=alt_m)
    dni_extra = pvlib.irradiance.get_extra_radiation(times_mid)
    loc = pvlib.location.Location(lat, lon, tz=UQU_TZ, altitude=alt_m)
    cs = loc.get_clearsky(times_mid, model="ineichen")

    zen = sp["apparent_zenith"].to_numpy()
    az = sp["azimuth"].to_numpy()
    cos_z = np.cos(np.deg2rad(zen))

    # Timezone / interval alignment verification against CSV's own ZenithAngle (clean solstice day)
    tz_check = {}
    if "ZenithAngle" in df.columns and df["ZenithAngle"].notna().any():
        valid_z = df["ZenithAngle"].notna() & (df["ZenithAngle"] < 89.0)
        z_err_mid = np.abs(zen[valid_z] - df.loc[valid_z, "ZenithAngle"].to_numpy())
        times_right = df.index.tz_localize(UQU_TZ)
        sp_right = pvlib.solarposition.get_solarposition(times_right[valid_z], lat, lon, altitude=alt_m)
        z_err_right = np.abs(sp_right["apparent_zenith"].to_numpy() - df.loc[valid_z, "ZenithAngle"].to_numpy())
        tz_check = {
            "n_rows": int(valid_z.sum()),
            "ast_midpoint_zenith_mae_deg": round(float(np.mean(z_err_mid)), 4),
            "ast_right_edge_zenith_mae_deg": round(float(np.mean(z_err_right)), 4),
        }

    # Fault flags (evaluated on raw readings before masking)
    flag_zero_block = (df["AirTemprature"] == 0) & (df["RelHumidity"] == 0)
    closure_raw = df["GHI"] - (df["DHI"] + df["DNI"] * cos_z)
    flag_ghi_closure = (zen < 85.0) & (closure_raw.abs() > CLOSURE_MAX_WM2)
    ghi_rel_unc = np.where(df["GHI"] > 100.0, df["GHIUncertainty"] / df["GHI"], np.nan)
    flag_ghi_high_unc = (df["GHI"] > GHI_MAX_WM2) | (ghi_rel_unc > GHI_MAX_REL_UNC)
    flag_post_outage_wind = pd.Series(df.index.year >= 2020, index=df.index)

    # Build clean output frame (core physical channels + uncertainties + flags)
    keep_cols = [
        "GHI", "DHI", "DNI", "AirTemprature", "RelHumidity", "DewPointTemp",
        "StationPressure", "AvgWindSpeed", "AvgWindDirection", "AvgWindSpeedStdDev",
        "PeakWindSpeed", "DownwellingInfrared", "Precipitation", "HorizVisibility",
        "GHIUncertainty", "DHIUncertainty", "DNIUncertainty", "AirTempUncertainty",
        "AvgWindSpeedUncertainty", "RelHumidityUncertainty",
    ]
    keep_cols = [c for c in keep_cols if c in df.columns]
    clean = df[keep_cols].copy()
    clean = clean.rename(columns={"AirTemprature": "Ta", "RelHumidity": "RH", "AvgWindSpeed": "W3m"})

    # Apply hard-fault masks
    met_cols = [c for c in ["Ta", "RH", "DewPointTemp", "StationPressure", "W3m",
                            "AvgWindDirection", "AvgWindSpeedStdDev", "PeakWindSpeed",
                            "DownwellingInfrared"] if c in clean.columns]
    rad_cols = ["GHI", "DHI", "DNI"]
    clean.loc[flag_zero_block, met_cols + rad_cols] = np.nan
    clean.loc[flag_ghi_closure | flag_ghi_high_unc, rad_cols] = np.nan

    # Store flags & geometry
    clean["zenith_deg"] = zen
    clean["azimuth_deg"] = az
    clean["GHI_cs"] = np.clip(cs["ghi"].to_numpy(), 0.0, None)
    clean["flag_zero_block"] = flag_zero_block.to_numpy()
    clean["flag_ghi_closure"] = flag_ghi_closure.fillna(False).to_numpy()
    clean["flag_ghi_high_unc"] = pd.Series(flag_ghi_high_unc, index=df.index).fillna(False).to_numpy()
    clean["flag_post_outage_wind"] = flag_post_outage_wind.to_numpy()

    # Hay-Davies transposition to rig tilt (20 deg south) and PVGIS comparison tilt (35 deg south)
    for label, tilt in [("poa20", config.TILT_DEG), ("poa35", 35.0)]:
        poa = pvlib.irradiance.get_total_irradiance(
            surface_tilt=tilt,
            surface_azimuth=config.AZIMUTH_DEG,
            solar_zenith=zen,
            solar_azimuth=az,
            dni=clean["DNI"].to_numpy(),
            ghi=clean["GHI"].to_numpy(),
            dhi=clean["DHI"].to_numpy(),
            dni_extra=dni_extra.to_numpy(),
            model="haydavies",
        )
        clean[f"G_{label}"] = np.clip(poa["poa_global"], 0.0, None)
        poa_cs = pvlib.irradiance.get_total_irradiance(
            surface_tilt=tilt,
            surface_azimuth=config.AZIMUTH_DEG,
            solar_zenith=zen,
            solar_azimuth=az,
            dni=cs["dni"].to_numpy(),
            ghi=cs["ghi"].to_numpy(),
            dhi=cs["dhi"].to_numpy(),
            dni_extra=dni_extra.to_numpy(),
            model="haydavies",
        )
        clean[f"Gcs_{label}"] = np.clip(poa_cs["poa_global"], 0.0, None)

    clean["kt_poa20"] = np.where(clean["Gcs_poa20"] >= 100.0, clean["G_poa20"] / clean["Gcs_poa20"], np.nan)
    # Faiman steady-state module temperature estimate [EST] (config defaults u0=25, u1=6.84)
    clean["Tm_faiman20_est"] = clean["Ta"] + clean["G_poa20"] / (
        config.FAIMAN_U0 + config.FAIMAN_U1 * clean["W3m"]
    )

    # Audit summary
    core_ok = clean[["G_poa20", "Ta", "W3m"]].notna().all(axis=1)
    missing = ~core_ok
    grp = (missing != missing.shift()).cumsum()
    big_gaps = []
    for _, g in clean[missing].groupby(grp):
        h = len(g) * 0.25
        if h >= 24.0:
            big_gaps.append({
                "start": str(g.index[0]),
                "end": str(g.index[-1]),
                "hours": round(h, 2),
                "days": round(h / 24.0, 2),
            })
    big_gaps.sort(key=lambda x: -x["hours"])

    # Per-year quality breakdown
    by_year = {}
    for y, g_raw in df.groupby(df.index.year):
        g_cln = clean[clean.index.year == y]
        w = g_cln["W3m"].dropna()
        day_r = g_raw[(g_raw["GHI"] >= 100.0) & (zen[df.index.year == y] < 85.0)]
        u_pct = (day_r["GHIUncertainty"] / day_r["GHI"] * 100.0).dropna() if len(day_r) else pd.Series(dtype=float)
        cl_r = closure_raw[(df.index.year == y) & (zen < 85.0)].dropna()
        by_year[int(y)] = {
            "total_rows": int(len(g_raw)),
            "valid_core_pct": round(float(core_ok[clean.index.year == y].mean() * 100.0), 1),
            "ghi_u95_median_pct": round(float(u_pct.median()), 2) if len(u_pct) else None,
            "closure_median_wm2": round(float(cl_r.median()), 2) if len(cl_r) else None,
            "closure_gt50_pct": round(float((cl_r.abs() > 50.0).mean() * 100.0), 2) if len(cl_r) else None,
            "wind_mean_ms": round(float(w.mean()), 2) if len(w) else None,
            "wind_zero_pct": round(float((w == 0.0).mean() * 100.0), 2) if len(w) else None,
        }

    # Pre- vs post-outage wind stall comparison
    w_pre = clean.loc[clean.index.year.isin(CLEAN_YEARS), "W3m"].dropna()
    w_post = clean.loc[clean.index.year.isin(POST_OUTAGE_YEARS), "W3m"].dropna()

    audit = {
        "total_rows": int(len(df)),
        "start": str(df.index.min()),
        "end": str(df.index.max()),
        "effective_valid_core_years": round(float(core_ok.sum() / (96.0 * 365.25)), 2),
        "tz_check": tz_check,
        "fault_counts": {
            "zero_block_rows": int(flag_zero_block.sum()),
            "ghi_closure_gt50_rows": int(flag_ghi_closure.sum()),
            "ghi_high_unc_or_gt1200_rows": int(flag_ghi_high_unc.sum()),
        },
        "anemometer_shift": {
            "pre_2015_2018_n": int(len(w_pre)),
            "pre_2015_2018_mean_ms": round(float(w_pre.mean()), 3),
            "pre_2015_2018_zero_pct": round(float((w_pre == 0.0).mean() * 100.0), 2),
            "post_2020_2022_n": int(len(w_post)),
            "post_2020_2022_mean_ms": round(float(w_post.mean()), 3),
            "post_2020_2022_zero_pct": round(float((w_post == 0.0).mean() * 100.0), 2),
        },
        "major_gaps_ge_24h": big_gaps[:12],
        "by_year": by_year,
    }
    return clean, audit


def monthly_summary(clean, years=None):
    """Compute monthly midday means, spike-prone hours, and 15-min transient counts."""
    sub = clean if years is None else clean[clean.index.year.isin(years)]
    midday = (sub.index.hour >= 11) & (sub.index.hour < 15)
    consec = sub.index.to_series().diff() == pd.Timedelta("15min")
    dG = sub["G_poa20"].diff()
    dkt = sub["kt_poa20"].diff()
    dW = sub["W3m"].diff()

    rows = []
    for m in range(1, 13):
        sm = sub[sub.index.month == m]
        smd = sub[(sub.index.month == m) & midday]
        valid_gw = sm[["G_poa20", "W3m"]].notna().all(axis=1)
        eff_yr = (valid_gw.sum() / 96.0) / DAYS_IN_MONTH[m - 1]
        if eff_yr < 0.05:
            rows.append({"month": m, "name": MONTH_NAMES[m - 1], "eff_yr": round(eff_yr, 2)})
            continue
        sp20 = ((sm["G_poa20"] >= 700.0) & (sm["W3m"] <= 1.5) & valid_gw).sum() * 0.25 / eff_yr
        sp35 = ((sm["G_poa35"] >= 700.0) & (sm["W3m"] <= 1.5) & valid_gw).sum() * 0.25 / eff_yr
        cm = consec[sub.index.month == m]
        cld = ((sm["Gcs_poa20"] >= 300.0) & (dG[sub.index.month == m] >= 150.0)
               & (dkt[sub.index.month == m] >= 0.20) & cm).sum() / eff_yr
        wnd = ((sm["G_poa20"] >= 600.0) & (dW[sub.index.month == m] <= -1.0)
               & (sm["W3m"] <= 1.5) & cm).sum() / eff_yr
        calm_w = sm.loc[(sm["G_poa20"] >= 700.0) & (sm["W3m"] <= 1.5), "W3m"]
        rows.append({
            "month": m,
            "name": MONTH_NAMES[m - 1],
            "eff_yr": round(float(eff_yr), 2),
            "Ta_midday_C": round(float(smd["Ta"].mean()), 2),
            "Ta_PVGIS_C": config.MAKKAH_TA_MIDDAY_C[m - 1],
            "RH_midday_pct": round(float(smd["RH"].mean()), 1),
            "W3m_midday_ms": round(float(smd["W3m"].mean()), 2),
            "W3m_p10_midday_ms": round(float(smd["W3m"].quantile(0.10)), 2),
            "W10_PVGIS_ms": config.MAKKAH_WIND10_MIDDAY_MS[m - 1],
            "PeakW3m_midday_ms": round(float(smd["PeakWindSpeed"].mean()), 2),
            "Gpoa20_midday_wm2": round(float(smd["G_poa20"].mean()), 1),
            "Tm_faiman20_est_C": round(float(smd["Tm_faiman20_est"].mean()), 1),
            "spike_prone_20deg_h": round(float(sp20), 1),
            "spike_prone_35deg_h": round(float(sp35), 1),
            "spike_prone_PVGIS_h": float(config.MAKKAH_SPIKE_PRONE_H[m - 1]),
            "calm_W3m_median_ms": round(float(calm_w.median()), 2) if len(calm_w) else np.nan,
            "cloud_rebounds_15m": round(float(cld), 1),
            "wind_drops_15m": round(float(wnd), 1),
        })
    return pd.DataFrame(rows)


def december_day1_reference(clean, target_date="2026-12-08"):
    """Compute December diurnal reference (06:00-18:00 AST) + clear-sky curve for target_date."""
    dec = clean[clean.index.month == 12].copy()
    dec = dec[(dec.index.hour >= 6) & (dec.index.hour <= 18)]
    # Group by (hour, minute) to get 15-min climatology across clean Decembers
    dec["hhmm"] = dec.index.strftime("%H:%M")

    # Exact clear-sky POA20 for tomorrow (target_date) at each 15-min end-of-interval slot
    slots = pd.date_range(f"{target_date} 06:00", f"{target_date} 18:00", freq="15min")
    times_mid = (slots - pd.Timedelta(minutes=7.5)).tz_localize(UQU_TZ)
    loc = pvlib.location.Location(UQU_LAT, UQU_LON, tz=UQU_TZ, altitude=UQU_ALT_M)
    sp = pvlib.solarposition.get_solarposition(times_mid, UQU_LAT, UQU_LON, altitude=UQU_ALT_M)
    cs = loc.get_clearsky(times_mid, model="ineichen")
    dni_extra = pvlib.irradiance.get_extra_radiation(times_mid)
    poa_cs = pvlib.irradiance.get_total_irradiance(
        config.TILT_DEG, config.AZIMUTH_DEG,
        sp["apparent_zenith"].to_numpy(), sp["azimuth"].to_numpy(),
        cs["dni"].to_numpy(), cs["ghi"].to_numpy(), cs["dhi"].to_numpy(),
        dni_extra=dni_extra.to_numpy(), model="haydavies",
    )["poa_global"]

    # Exact solar noon (1-min grid) on target_date
    t_1m = pd.date_range(f"{target_date} 11:30", f"{target_date} 13:00", freq="1min", tz=UQU_TZ)
    sp_1m = pvlib.solarposition.get_solarposition(t_1m, UQU_LAT, UQU_LON, altitude=UQU_ALT_M)
    noon_idx = int(np.argmin(sp_1m["apparent_zenith"].to_numpy()))
    solar_noon_local = t_1m[noon_idx].strftime("%H:%M")
    min_zenith = float(sp_1m["apparent_zenith"].iloc[noon_idx])
    cs_1m = loc.get_clearsky(t_1m, model="ineichen")
    poa_1m = pvlib.irradiance.get_total_irradiance(
        config.TILT_DEG, config.AZIMUTH_DEG,
        sp_1m["apparent_zenith"].to_numpy(), sp_1m["azimuth"].to_numpy(),
        cs_1m["dni"].to_numpy(), cs_1m["ghi"].to_numpy(), cs_1m["dhi"].to_numpy(),
        dni_extra=pvlib.irradiance.get_extra_radiation(t_1m).to_numpy(), model="haydavies",
    )["poa_global"]
    peak_cs_poa20 = float(np.max(poa_1m))

    rows = []
    for i, slot in enumerate(slots):
        hhmm = slot.strftime("%H:%M")
        g = dec[dec["hhmm"] == hhmm]
        rows.append({
            "time_AST": hhmm,
            "hour": slot.hour + slot.minute / 60.0,
            "Gcs_poa20_wm2": round(float(max(poa_cs[i], 0.0)), 1),
            "G_poa20_p10": round(float(g["G_poa20"].quantile(0.10)), 1),
            "G_poa20_med": round(float(g["G_poa20"].median()), 1),
            "G_poa20_p90": round(float(g["G_poa20"].quantile(0.90)), 1),
            "GHI_med": round(float(g["GHI"].median()), 1),
            "Ta_p10": round(float(g["Ta"].quantile(0.10)), 1),
            "Ta_med": round(float(g["Ta"].median()), 1),
            "Ta_p90": round(float(g["Ta"].quantile(0.90)), 1),
            "RH_med": round(float(g["RH"].median()), 1),
            "W3m_med": round(float(g["W3m"].median()), 2),
            "PeakW3m_med": round(float(g["PeakWindSpeed"].median()), 2),
            "Tm_est_p10": round(float(g["Tm_faiman20_est"].quantile(0.10)), 1),
            "Tm_est_med": round(float(g["Tm_faiman20_est"].median()), 1),
            "Tm_est_p90": round(float(g["Tm_faiman20_est"].quantile(0.90)), 1),
        })
    meta = {
        "target_date": target_date,
        "solar_noon_AST": solar_noon_local,
        "min_zenith_deg": round(min_zenith, 2),
        "peak_clearsky_poa20_wm2": round(peak_cs_poa20, 1),
        "n_december_days": int(dec.dropna(subset=["G_poa20", "Ta"]).index.normalize().nunique()),
    }
    return pd.DataFrame(rows), meta


@contextlib.contextmanager
def _override_makkah_climate(ta_12, wind_12, sp_12, rh_pct):
    """Temporarily override config.MAKKAH_* and control.sim.RH_PCT, restoring on exit."""
    from control import sim

    old = (
        config.MAKKAH_TA_MIDDAY_C,
        config.MAKKAH_WIND10_MIDDAY_MS,
        config.MAKKAH_SPIKE_PRONE_H,
        sim.RH_PCT,
    )
    try:
        config.MAKKAH_TA_MIDDAY_C = tuple(float(x) for x in ta_12)
        config.MAKKAH_WIND10_MIDDAY_MS = tuple(float(x) for x in wind_12)
        config.MAKKAH_SPIKE_PRONE_H = tuple(float(x) for x in sp_12)
        sim.RH_PCT = float(rh_pct)
        yield
    finally:
        (
            config.MAKKAH_TA_MIDDAY_C,
            config.MAKKAH_WIND10_MIDDAY_MS,
            config.MAKKAH_SPIKE_PRONE_H,
            sim.RH_PCT,
        ) = old


def run_twin_comparison(summary_clean, out_dir=OUT_DIR):
    """Run control/makkah [SIM] with PVGIS baseline vs UQU 2015-2018 clean ground data."""
    from control import makkah, sim

    out_dir = pathlib.Path(out_dir)
    ta_uqu = tuple(summary_clean["Ta_midday_C"].to_list())
    w_uqu = tuple(summary_clean["W3m_midday_ms"].to_list())
    rh_uqu = tuple(summary_clean["RH_midday_pct"].to_list())
    sp_uqu = tuple(summary_clean["spike_prone_20deg_h"].to_list())

    # 1. Baseline PVGIS (exact config.py tables, RH 20%)
    res_pvg = makkah.run_months(n_days=16, out=out_dir / "twin_pvgis")
    summ_pvg = {m: makkah.month_summary(r, fld) for m, (r, fld) in res_pvg.items()}
    yr_pvg = makkah.yearly(summ_pvg)

    # 2. UQU 2015-2018 clean (3m wind, measured Ta, measured monthly RH, measured 20deg spike-prone h)
    summ_uqu = {}
    for name, start in makkah.MONTHS.items():
        m_idx = pd.Timestamp(start).month - 1
        with _override_makkah_climate(ta_uqu, w_uqu, sp_uqu, rh_uqu[m_idx]):
            r = sim.run(sim.Scenario(n_days=16, makkah=True, start=start))
            fld = r.write(out_dir / "twin_uqu_clean" / name)
            summ_uqu[name] = makkah.month_summary(r, fld)
            summ_uqu[name]["rh_pct"] = rh_uqu[m_idx]
    with _override_makkah_climate(ta_uqu, w_uqu, sp_uqu, 20.0):
        yr_uqu = makkah.yearly(summ_uqu)

    # 3. December-only RH ablation: UQU Dec with fixed RH=20% vs measured RH=33.8%
    dec_start = makkah.MONTHS["Dec"]
    with _override_makkah_climate(ta_uqu, w_uqu, sp_uqu, 20.0):
        r_rh20 = sim.run(sim.Scenario(n_days=16, makkah=True, start=dec_start))
        fld_rh20 = r_rh20.write(out_dir / "twin_uqu_dec_rh20")
        dec_rh20 = makkah.month_summary(r_rh20, fld_rh20)

    def _clean_dict(d):
        return {k: (float(v) if isinstance(v, (np.floating, float)) else
                    int(v) if isinstance(v, (np.integer, int)) else
                    {int(ak): float(av) for ak, av in v.items()} if isinstance(v, dict) else v)
                for k, v in d.items()}

    return {
        "pvgis": {"months": {m: _clean_dict(v) for m, v in summ_pvg.items()}, "yearly": _clean_dict(yr_pvg)},
        "uqu_clean": {"months": {m: _clean_dict(v) for m, v in summ_uqu.items()}, "yearly": _clean_dict(yr_uqu)},
        "uqu_dec_rh20_ablation": _clean_dict(dec_rh20),
    }


def make_figures(clean, sum_clean, sum_all, dec_ref, dec_meta, fig_dir=FIG_DIR):
    """Generate 3 publication-clean diagnostic and reference figures."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig_dir = pathlib.Path(fig_dir)
    fig_dir.mkdir(parents=True, exist_ok=True)
    surface, ink, ink2, grid = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
    c_uqu, c_all, c_pvg, c_rh, c_cs = "#1b78d6", "#d97724", "#6b7280", "#1baf7a", "#b91c1c"

    def _style(ax):
        ax.set_facecolor(surface)
        ax.grid(axis="y", color=grid, lw=0.8)
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.tick_params(colors=ink2, labelsize=9)

    # --- Fig 1: UQU measured climatology vs PVGIS ---
    fig, ax = plt.subplots(1, 3, figsize=(14.5, 4.3), facecolor=surface)
    x = np.arange(12)
    for a in ax:
        _style(a)
        a.set_xticks(x, MONTH_NAMES, fontsize=8.5)

    # Panel A: Midday Ta & RH
    ax[0].plot(x, sum_clean["Ta_midday_C"], "-o", color=c_uqu, lw=2, ms=5, label="UQU Ta (2015–18)")
    ax[0].plot(x, sum_clean["Ta_PVGIS_C"], "--s", color=c_pvg, lw=1.6, ms=4, label="PVGIS Ta (config)")
    ax[0].set_ylabel("Midday air temp Ta, °C", color=ink)
    ax[0].set_ylim(22, 46)
    ax0r = ax[0].twinx()
    ax0r.plot(x, sum_clean["RH_midday_pct"], ":^", color=c_rh, lw=1.8, ms=4.5, label="UQU RH (%)")
    ax0r.axhline(20.0, color=c_rh, ls="-.", lw=1, alpha=0.6)
    ax0r.set_ylabel("Midday RH, % (dash-dot = 20% assumed)", color=c_rh, fontsize=8.5)
    ax0r.set_ylim(0, 50)
    ax0r.spines["top"].set_visible(False)
    ax0r.tick_params(colors=c_rh, labelsize=8.5)
    h1, l1 = ax[0].get_legend_handles_labels()
    h2, l2 = ax0r.get_legend_handles_labels()
    ax[0].legend(h1 + h2, l1 + l2, frameon=False, fontsize=7.8, loc="upper left")
    ax[0].set_title("A. Midday air temperature & humidity", fontsize=10, color=ink, loc="left")

    # Panel B: Midday Wind (UQU 3m vs PVGIS 10m)
    ax[1].plot(x, sum_clean["W3m_midday_ms"], "-o", color=c_uqu, lw=2, ms=5, label="UQU 3 m (2015–18 clean)")
    ax[1].plot(x, sum_all["W3m_midday_ms"], "-.", color=c_all, lw=1.6, label="UQU 3 m (all 2015–22)")
    ax[1].plot(x, sum_clean["W10_PVGIS_ms"], "--s", color=c_pvg, lw=1.6, ms=4, label="PVGIS 10 m (config)")
    ax[1].axhline(1.5, color=c_cs, ls=":", lw=1.2, label="Calm limit (1.5 m/s)")
    ax[1].set_ylabel("Midday mean wind, m/s", color=ink)
    ax[1].set_ylim(0.5, 5.3)
    ax[1].legend(frameon=False, fontsize=7.8, loc="upper left")
    ax[1].set_title("B. Midday wind: UQU 3 m vs PVGIS 10 m", fontsize=10, color=ink, loc="left")

    # Panel C: Spike-prone hours per month
    w = 0.27
    ax[2].bar(x - w, sum_clean["spike_prone_PVGIS_h"], width=w, color=c_pvg, alpha=0.8,
              label=f"PVGIS 10m @35° ({sum_clean['spike_prone_PVGIS_h'].sum():.0f} h/yr)")
    ax[2].bar(x, sum_clean["spike_prone_20deg_h"], width=w, color=c_uqu,
              label=f"UQU 3m @20° clean ({sum_clean['spike_prone_20deg_h'].sum():.0f} h/yr)")
    ax[2].bar(x + w, sum_all["spike_prone_20deg_h"], width=w, color=c_all, alpha=0.75,
              label=f"UQU 3m @20° all ({sum_all['spike_prone_20deg_h'].sum():.0f} h/yr*)")
    ax[2].set_ylabel("Hours/month (G_poa ≥ 700 & W ≤ 1.5)", color=ink)
    ax[2].legend(frameon=False, fontsize=7.5, loc="upper center")
    ax[2].set_title("C. Spike-prone calm-sunny hours", fontsize=10, color=ink, loc="left")

    fig.text(0.01, 0.01,
             "Source: K.A.CARE UQU Makkah 15-min ground data (2015–2022, Hay-Davies 20° south) vs PVGIS v5.3 in config.py. *2020–22 wind stalls inflate all-years calm hours.",
             color=ink2, fontsize=7.8)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(fig_dir / "fig1_uqu_vs_pvgis.png", dpi=140, facecolor=surface)
    plt.close(fig)

    # --- Fig 2: Data quality heatmap & anemometer shift ---
    fig, ax = plt.subplots(1, 2, figsize=(13.5, 4.3), facecolor=surface)
    # Panel A: Year x Month availability matrix (core G_poa20 + Ta + W3m)
    yrs = list(range(2015, 2023))
    mat = np.full((len(yrs), 12), np.nan)
    core_ok = clean[["G_poa20", "Ta", "W3m"]].notna().all(axis=1)
    for i, y in enumerate(yrs):
        for m in range(1, 13):
            s = core_ok[(clean.index.year == y) & (clean.index.month == m)]
            if len(s) >= 96:
                mat[i, m - 1] = s.mean() * 100.0
    im = ax[0].imshow(mat, aspect="auto", vmin=0, vmax=100, cmap="YlGn")
    ax[0].set_xticks(range(12), MONTH_NAMES, fontsize=8.5)
    ax[0].set_yticks(range(len(yrs)), [str(y) for y in yrs], fontsize=9)
    for i in range(len(yrs)):
        for j in range(12):
            v = mat[i, j]
            if np.isfinite(v):
                txt_col = "#ffffff" if v > 60 else ink
                ax[0].text(j, i, f"{v:.0f}", ha="center", va="center", fontsize=7.5, color=txt_col)
    cb = fig.colorbar(im, ax=ax[0], shrink=0.88, pad=0.02)
    cb.set_label("Valid clean core rows (%)", fontsize=8.5, color=ink2)
    ax[0].set_title("A. UQU station clean coverage (%), 2015–2022", fontsize=10, color=ink, loc="left")

    # Panel B: Wind speed distribution pre-outage (2015-18) vs post-outage (2020-22)
    _style(ax[1])
    w_pre = clean.loc[clean.index.year.isin(CLEAN_YEARS), "W3m"].dropna().to_numpy()
    w_post = clean.loc[clean.index.year.isin(POST_OUTAGE_YEARS), "W3m"].dropna().to_numpy()
    edges = np.linspace(0, 7, 29)  # 0.25 m/s bins
    h_pre, _ = np.histogram(w_pre, bins=edges, density=False)
    h_post, _ = np.histogram(w_post, bins=edges, density=False)
    centers = 0.5 * (edges[:-1] + edges[1:])
    ax[1].bar(centers - 0.055, h_pre / len(w_pre) * 100, width=0.11, color=c_uqu, alpha=0.85,
              label=f"2015–2018 clean (W=0: {(w_pre==0).mean()*100:.2f}%)")
    ax[1].bar(centers + 0.055, h_post / len(w_post) * 100, width=0.11, color=c_all, alpha=0.85,
              label=f"2020–2022 post-outage (W=0: {(w_post==0).mean()*100:.2f}%)")
    ax[1].axvline(1.5, color=c_cs, ls=":", lw=1.2, label="Calm limit (1.5 m/s)")
    ax[1].set_xlabel("3 m 15-min mean wind speed, m/s", color=ink)
    ax[1].set_ylabel("Share of 15-min intervals (%)", color=ink)
    ax[1].legend(frameon=False, fontsize=8.2, loc="upper right")
    ax[1].set_title("B. Anemometer stall shift after 2019 outage", fontsize=10, color=ink, loc="left")

    fig.text(0.01, 0.01,
             "Masked faults: 23-day Ta=RH=W=0 block (Jan 2020), 24-day GHI closure fault (Sep 2020). 2020–22 wind stalls at 0 m/s 15x more often than 2015–18.",
             color=ink2, fontsize=7.8)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(fig_dir / "fig2_uqu_quality_and_anemometer.png", dpi=140, facecolor=surface)
    plt.close(fig)

    # --- Fig 3: Tomorrow's Day-1 December Reference Curve ---
    fig, ax = plt.subplots(1, 2, figsize=(13.5, 4.4), facecolor=surface)
    for a in ax:
        _style(a)
        a.set_xlim(6, 18)
        a.set_xticks(range(6, 19, 2))
        a.set_xlabel("Local time (AST, UTC+3)", color=ink)

    hrs = dec_ref["hour"].to_numpy()
    # Panel A: Irradiance (PYR20 + RTC check)
    ax[0].fill_between(hrs, dec_ref["G_poa20_p10"], dec_ref["G_poa20_p90"],
                       color=c_uqu, alpha=0.18, label="UQU Dec measured 20° POA (p10–p90)")
    ax[0].plot(hrs, dec_ref["G_poa20_med"], "-", color=c_uqu, lw=2, label="UQU Dec median 20° POA")
    ax[0].plot(hrs, dec_ref["Gcs_poa20_wm2"], "--", color=c_cs, lw=1.8,
               label=f"Clear-sky 20° POA ({dec_meta['target_date']}; peak {dec_meta['peak_clearsky_poa20_wm2']:.0f} W/m²)")
    ax[0].plot(hrs, dec_ref["GHI_med"], ":", color=c_pvg, lw=1.5, label="UQU Dec median GHI (horizontal)")
    noon_h = int(dec_meta["solar_noon_AST"].split(":")[0]) + int(dec_meta["solar_noon_AST"].split(":")[1]) / 60.0
    ax[0].axvline(noon_h, color=ink2, ls=":", lw=1)
    ax[0].text(noon_h + 0.15, 110, f"Solar noon\n{dec_meta['solar_noon_AST']} AST", fontsize=8, color=ink2)
    ax[0].set_ylabel("Irradiance, W/m²", color=ink)
    ax[0].set_ylim(0, 1240)
    ax[0].legend(frameon=False, fontsize=7.8, loc="upper left")
    ax[0].set_title("A. Day-1 PYR20 & RTC check (20° south, December)", fontsize=10, color=ink, loc="left")

    # Panel B: Expected Ta, Faiman bare Tm [EST], and RH
    ax[1].fill_between(hrs, dec_ref["Tm_est_p10"], dec_ref["Tm_est_p90"],
                       color=c_all, alpha=0.18, label="Bare Tm Faiman [EST] (p10–p90)")
    ax[1].plot(hrs, dec_ref["Tm_est_med"], "-", color=c_all, lw=2, label="Bare Tm Faiman [EST] median")
    ax[1].fill_between(hrs, dec_ref["Ta_p10"], dec_ref["Ta_p90"],
                       color=c_uqu, alpha=0.18, label="UQU Dec air temp Ta (p10–p90)")
    ax[1].plot(hrs, dec_ref["Ta_med"], "-", color=c_uqu, lw=2, label="UQU Dec Ta median")
    ax[1].set_ylabel("Temperature, °C", color=ink)
    ax[1].set_ylim(15, 75)
    ax1r = ax[1].twinx()
    ax1r.plot(hrs, dec_ref["RH_med"], ":^", color=c_rh, lw=1.6, ms=3.5, markevery=4, label="UQU Dec RH median (%)")
    ax1r.set_ylabel("Relative humidity, %", color=c_rh, fontsize=8.5)
    ax1r.set_ylim(0, 95)
    ax1r.spines["top"].set_visible(False)
    ax1r.tick_params(colors=c_rh, labelsize=8.5)
    h1, l1 = ax[1].get_legend_handles_labels()
    h2, l2 = ax1r.get_legend_handles_labels()
    ax[1].legend(h1 + h2, l1 + l2, frameon=False, fontsize=7.6, loc="upper left")
    ax[1].set_title("B. Expected December Ta, RH & bare Tm [EST]", fontsize=10, color=ink, loc="left")

    fig.text(0.01, 0.01,
             f"Based on {dec_meta['n_december_days']} clean UQU December days (2015, 2016, 2020, 2021). Bare Tm uses Faiman defaults (u0=25, u1=6.84) [EST].",
             color=ink2, fontsize=7.8)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(fig_dir / "fig3_december_day1_reference.png", dpi=140, facecolor=surface)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Clean and analyze UQU K.A.CARE 15-min solar data.")
    ap.add_argument("--csv", type=pathlib.Path, default=DEFAULT_CSV)
    ap.add_argument("--out", type=pathlib.Path, default=OUT_DIR)
    ap.add_argument("--figs", type=pathlib.Path, default=FIG_DIR)
    ap.add_argument("--target-date", default="2026-12-08")
    ap.add_argument("--no-twin", action="store_true", help="Skip the control/makkah C twin comparison.")
    args = ap.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    raw, meta = load_raw(args.csv)
    clean, audit = clean_and_audit(raw)
    audit["source_meta"] = meta

    clean.to_parquet(args.out / "uqu_15min_clean.parquet")
    sum_clean = monthly_summary(clean, years=CLEAN_YEARS)
    sum_all = monthly_summary(clean, years=None)
    dec_ref, dec_meta = december_day1_reference(clean, target_date=args.target_date)

    sum_clean.to_csv(args.out / "monthly_uqu_2015_2018_clean.csv", index=False)
    sum_all.to_csv(args.out / "monthly_uqu_2015_2022_all.csv", index=False)
    dec_ref.to_csv(args.out / "december_day1_reference.csv", index=False)

    twin_res = None
    if not args.no_twin:
        twin_res = run_twin_comparison(sum_clean, out_dir=args.out)
        (args.out / "twin_comparison.json").write_text(json.dumps(twin_res, indent=2), encoding="utf-8")

    audit["december_day1"] = dec_meta
    audit["annual_totals"] = {
        "pvgis_spike_prone_h": round(float(sum_clean["spike_prone_PVGIS_h"].sum()), 1),
        "uqu_clean_spike_prone_20deg_h": round(float(sum_clean["spike_prone_20deg_h"].sum()), 1),
        "uqu_all_spike_prone_20deg_h": round(float(sum_all["spike_prone_20deg_h"].sum()), 1),
        "uqu_clean_cloud_rebounds_15m": round(float(sum_clean["cloud_rebounds_15m"].sum()), 1),
        "uqu_clean_wind_drops_15m": round(float(sum_clean["wind_drops_15m"].sum()), 1),
    }
    (args.out / "audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")

    make_figures(clean, sum_clean, sum_all, dec_ref, dec_meta, fig_dir=args.figs)

    print("=== UQU K.A.CARE 15-MIN CLEAN & CLIMATE AUDIT COMPLETE ===")
    print(f"Parquet: {args.out / 'uqu_15min_clean.parquet'} ({len(clean)} rows)")
    print(f"Effective valid core years: {audit['effective_valid_core_years']} / 7.17")
    print(f"TZ check (AST midpoint zenith MAE): {audit['tz_check'].get('ast_midpoint_zenith_mae_deg')} deg")
    print(f"Faults masked: {audit['fault_counts']}")
    print("\n--- Monthly UQU 2015-2018 (clean) vs PVGIS ---")
    print(sum_clean[["name", "eff_yr", "Ta_midday_C", "Ta_PVGIS_C", "RH_midday_pct",
                     "W3m_midday_ms", "W10_PVGIS_ms", "spike_prone_20deg_h",
                     "spike_prone_PVGIS_h", "cloud_rebounds_15m", "wind_drops_15m"]].to_string(index=False))
    print("\nAnnual spike-prone hours:", audit["annual_totals"])
    print("\n--- Day-1 December Reference Meta ---")
    print(dec_meta)
    if twin_res is not None:
        print("\n--- [SIM] Twin Comparison: PVGIS vs UQU 2015-2018 clean ---")
        for tag in ("pvgis", "uqu_clean"):
            yr = twin_res[tag]["yearly"]
            print(f"  {tag:10s} YEARLY: spikes={yr['spikes']:.1f}, detected={yr['detected']:.1f}, "
                  f"FA={yr['fa']:.1f}, pump={yr['pump']:.2f} Wh, net={yr['net']:.2f} Wh "
                  f"({yr['net_lo']:.2f}..{yr['net_hi']:.2f})")
            for m, d in twin_res[tag]["months"].items():
                print(f"    {m}: nat={d['natural_hit']}/{d['natural']}, ctrl={d['controlled_hit']}/{d['controlled']}, "
                      f"FA/d={d['fa_per_day']:.2f}, drop={d['effect_C']:.2f} C, net={d['net_Wh']:.3f} Wh, water={d['water_C']:.1f} C")
        ab = twin_res["uqu_dec_rh20_ablation"]
        print(f"  Dec RH=20% ablation (UQU weather): drop={ab['effect_C']:.2f} C, net={ab['net_Wh']:.3f} Wh "
              f"(vs UQU measured RH={twin_res['uqu_clean']['months']['Dec']['rh_pct']:.1f}%: "
              f"drop={twin_res['uqu_clean']['months']['Dec']['effect_C']:.2f} C, "
              f"net={twin_res['uqu_clean']['months']['Dec']['net_Wh']:.3f} Wh)")


if __name__ == "__main__":
    main()
