"""1-minute reference spike labelling, monthly/per-cause rates, and wind characterization
for the Sandia PSEL 2020 exploratory transfer analysis (docs/PREREGISTRATION.md §7.3).

Mirrors `analysis/events.py` with identical physical definitions:
  * rise >= SPIKE_THETA_C (3.0 degC) within SPIKE_WINDOW_MIN (10 min = 10 samples)
  * onset = latest minimum in [t_theta - 10 min, t_theta]
  * peak = last sample not exceeded within SPIKE_PEAK_HOLD_MIN (5 min = 5 samples)
  * minor rises (2.0 <= rise < 3.0 degC within 10 min) labelled neutral
  * solar validity cos(zenith) >= SPIKE_MIN_COS_ZENITH (0.20) at PSEL Albuquerque
  * cause rule: frozen first-order lag model (U_eff = 35.0 W/(m2 K), tau = 6.3 min,
    f_G >= 2/3 -> irradiance, f_G <= 1/3 -> non_irradiance, else mixed)

Because Sandia data are already 1-minute averages (matching the 1-min moving-mean
bandwidth of `events.smooth` at 10 s), primary labelling uses the 4-RTD 1-min mean
directly (`smooth_median=1, smooth_mean=1`).
"""
import math

import numpy as np
import pandas as pd

import config
from analysis import events as ev_mod
from analysis.sandia_ingest import DEFAULT_SITE, DT_S
from data.schema import BACK_SENSORS

DAY_H = (pd.Timedelta(config.DAY_END) - pd.Timedelta(config.DAY_START)).total_seconds() / 3600.0
FMT = ev_mod.FMT
COLUMNS = ev_mod.COLUMNS + [
    "cos_zenith", "wind_pre", "wind_ev", "wind_min", "d_wind",
    "wind_pre_30m", "d_wind_30m", "wind_drop_rel",
]


def solar_angles_site(doy, minute_local, site=DEFAULT_SITE):
    """NOAA fractional-year cos(zenith) and Duffie-Beckman cos(AOI) for any site.

    Matches `detect.features.solar_angles` identically when called with Makkah's
    `config` coordinates and `tz_hours = 3.0`.
    """
    d2r = math.pi / 180.0
    gam = 2.0 * math.pi / 365.0 * (doy - 1 + (minute_local / 60.0 - 12.0) / 24.0)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(gam) - 0.032077 * math.sin(gam)
                       - 0.014615 * math.cos(2 * gam) - 0.040849 * math.sin(2 * gam))
    decl = (0.006918 - 0.399912 * math.cos(gam) + 0.070257 * math.sin(gam)
            - 0.006758 * math.cos(2 * gam) + 0.000907 * math.sin(2 * gam)
            - 0.002697 * math.cos(3 * gam) + 0.00148 * math.sin(3 * gam))
    true_solar_min = minute_local + eqtime + 4.0 * site["lon"] - 60.0 * site["tz_hours"]
    ha = (true_solar_min / 4.0 - 180.0) * d2r
    lat, beta = site["lat"] * d2r, site["tilt_deg"] * d2r
    gs = (site["azimuth_deg"] - 180.0) * d2r
    sd, cd = math.sin(decl), math.cos(decl)
    cos_z = math.sin(lat) * sd + math.cos(lat) * cd * math.cos(ha)
    cos_aoi = (sd * math.sin(lat) * math.cos(beta)
               - sd * math.cos(lat) * math.sin(beta) * math.cos(gs)
               + cd * math.cos(lat) * math.cos(beta) * math.cos(ha)
               + cd * math.sin(lat) * math.sin(beta) * math.cos(gs) * math.cos(ha)
               + cd * math.sin(beta) * math.sin(gs) * math.sin(ha))
    return cos_z, cos_aoi


def clear_sky_poa_site(cos_z, cos_aoi, tilt_deg=DEFAULT_SITE["tilt_deg"]):
    """Simple Meinel + Kasten-Young clear-sky POA irradiance for any tilt angle."""
    if cos_z <= 0.01:
        return 0.0
    z_deg = math.degrees(math.acos(min(1.0, max(-1.0, cos_z))))
    am = 1.0 / (cos_z + 0.50572 * (96.07995 - z_deg) ** -1.6364)
    dni = 1353.0 * 0.7 ** (am ** 0.678)
    dhi = config.CS_DIFFUSE_FRAC * dni
    beta = math.radians(tilt_deg)
    return dni * max(cos_aoi, 0.0) + dhi * (1.0 + math.cos(beta)) / 2.0


def smooth_1min(x, median=1, mean=1):
    """Optional centred smoothing on 1-min series (identity when median=1 and mean=1)."""
    arr = np.asarray(x, dtype=float)
    if median <= 1 and mean <= 1:
        return arr.copy()
    s = pd.Series(arr)
    if median > 1:
        s = s.rolling(median, center=True, min_periods=1).median()
    if mean > 1:
        s = s.rolling(mean, center=True, min_periods=1).mean()
    return s.to_numpy()


def find_rises_1min(ts, theta, w=config.SPIKE_WINDOW_MIN, hold=config.SPIKE_PEAK_HOLD_MIN):
    """Exact 1-minute counterpart of `analysis.events.find_rises`."""
    out, floor, n, i = [], 0, len(ts), 1
    while i < n:
        lo = max(i - w, floor)
        window = ts[lo:i + 1]
        low = window.min()
        if ts[i] - low < theta:
            i += 1
            continue
        i_on = lo + int(np.flatnonzero(window == low)[-1])
        j = i
        while j < n - 1:
            ahead = ts[j + 1:j + 1 + hold]
            if ahead.max() <= ts[j]:
                break
            j += 1 + int(np.argmax(ahead > ts[j]))
        out.append((i_on, i, j))
        floor, i = j, j + 1
    return out


def _nanmean(arr):
    finite = arr[np.isfinite(arr)]
    return float(finite.mean()) if len(finite) else float("nan")


def _nanmin(arr):
    finite = arr[np.isfinite(arr)]
    return float(finite.min()) if len(finite) else float("nan")


def _describe_1min(g, ts, g1, i_on, i_th, i_pk, site, u_eff, tau_min):
    t = g["t_local"].to_numpy()
    size = float(ts[i_pk] - ts[i_on])
    dur = float((t[i_pk] - t[i_on]) / np.timedelta64(1, "s"))
    two = 2  # 2 minutes at 1-min resolution
    seg = ts[i_on:i_pk + 1]
    rate = (float(np.max(seg[two:] - seg[:-two]) / 2.0)
            if len(seg) > two else size / max(dur / 60.0, 1e-9))

    irr = g["irradiance"].to_numpy(dtype=float)
    w = config.SPIKE_WINDOW_MIN  # 10 min
    g_pre = float(g1[max(i_on - w, 0):i_on + 2].min())
    g_ev = float(irr[i_on:i_pk + 1].mean())
    d_g = g_ev - g_pre
    explained = d_g / u_eff * (1.0 - math.exp(-dur / (tau_min * 60.0)))
    f_g = explained / size
    cause = ev_mod.cause_from_fraction(f_g)

    ta = g["T_ambient"].to_numpy(dtype=float)
    ws = g["wind"].to_numpy(dtype=float) if "wind" in g.columns else np.full(len(g), np.nan)
    w_pre = _nanmean(ws[max(i_on - w, 0):i_on + 1])
    w_pre30 = _nanmean(ws[max(i_on - 30, 0):max(i_on - 5, 1)]) if i_on >= 6 else w_pre
    w_ev = _nanmean(ws[i_on:i_pk + 1])
    w_min = _nanmin(ws[i_on:i_pk + 1])
    d_w = w_ev - w_pre if (np.isfinite(w_ev) and np.isfinite(w_pre)) else float("nan")
    d_w30 = w_ev - w_pre30 if (np.isfinite(w_ev) and np.isfinite(w_pre30)) else float("nan")
    w_drop_rel = ((w_pre - w_ev) / max(w_pre, 0.1)
                  if (np.isfinite(w_ev) and np.isfinite(w_pre)) else float("nan"))

    ts_on = pd.Timestamp(t[i_on])
    cos_z, _ = solar_angles_site(
        ts_on.day_of_year,
        ts_on.hour * 60.0 + ts_on.minute + ts_on.second / 60.0,
        site=site,
    )
    return {
        "date_local": ts_on.strftime("%Y-%m-%d"),
        "start": ts_on.strftime(FMT),
        "t_theta": pd.Timestamp(t[i_th]).strftime(FMT),
        "end": pd.Timestamp(t[i_pk]).strftime(FMT),
        "size_C": round(size, 3),
        "duration_s": dur,
        "max_rate_C_per_min": round(rate, 3),
        "G_pre": round(g_pre, 1),
        "G_ev": round(g_ev, 1),
        "dG": round(d_g, 1),
        "f_G": round(f_g, 3),
        "dT_air": round(float(ta[i_pk] - ta[i_on]), 2),
        "cause": cause,
        "valid": bool(cos_z >= config.SPIKE_MIN_COS_ZENITH),
        "note": "",
        "cos_zenith": round(float(cos_z), 4),
        "wind_pre": round(w_pre, 3) if np.isfinite(w_pre) else np.nan,
        "wind_ev": round(w_ev, 3) if np.isfinite(w_ev) else np.nan,
        "wind_min": round(w_min, 3) if np.isfinite(w_min) else np.nan,
        "d_wind": round(d_w, 3) if np.isfinite(d_w) else np.nan,
        "wind_pre_30m": round(w_pre30, 3) if np.isfinite(w_pre30) else np.nan,
        "d_wind_30m": round(d_w30, 3) if np.isfinite(d_w30) else np.nan,
        "wind_drop_rel": round(w_drop_rel, 3) if np.isfinite(w_drop_rel) else np.nan,
    }


def label_1min(frame, site=None, excluded=None, u_eff=config.CAUSE_U_EFF,
               tau_min=config.CAUSE_TAU_MIN, smooth_median=1, smooth_mean=1):
    """Label spikes and minor rises on a 1-minute Sandia detector frame."""
    site = site or frame.attrs.get("site") or DEFAULT_SITE
    w = config.SPIKE_WINDOW_MIN
    hold = config.SPIKE_PEAK_HOLD_MIN
    rows = []
    for _, g in frame.groupby("segment", sort=True):
        if len(g) <= w:
            continue
        ts = smooth_1min(g[BACK_SENSORS].mean(axis=1).to_numpy(),
                         median=smooth_median, mean=smooth_mean)
        g1 = smooth_1min(g["irradiance"].to_numpy(), median=1, mean=smooth_mean)
        spikes = find_rises_1min(ts, config.SPIKE_THETA_C, w=w, hold=hold)
        taken = [(a, c) for a, _, c in spikes]
        for a, b, c in spikes:
            rows.append({**_describe_1min(g, ts, g1, a, b, c, site, u_eff, tau_min),
                         "class": "spike"})
        for a, b, c in find_rises_1min(ts, config.SPIKE_MINOR_C, w=w, hold=hold):
            if not any(a <= c0 and a0 <= c for a0, c0 in taken):
                rows.append({**_describe_1min(g, ts, g1, a, b, c, site, u_eff, tau_min),
                             "class": "minor"})
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    ev = pd.DataFrame(rows).sort_values("start").reset_index(drop=True)
    ev["origin"] = "natural"
    t_on, t_pk = pd.to_datetime(ev["start"]), pd.to_datetime(ev["end"])
    if excluded is not None and len(excluded):
        for _, x in excluded.iterrows():
            hit = (t_on <= x["end"]) & (t_pk >= x["start"])
            ev.loc[hit, "valid"] = False
            ev.loc[hit, "note"] = "excluded: " + str(x["reason"])
    ev.loc[~ev["valid"] & (ev["note"] == ""), "note"] = "sun too low"
    ev.insert(0, "event_id", np.arange(1, len(ev) + 1))
    return ev[COLUMNS]


def observation_hours_1min(ts, excluded=None):
    """Valid observation time per local day in hours at 1-minute sampling."""
    ts = pd.to_datetime(pd.Series(ts)).reset_index(drop=True)
    keep = np.ones(len(ts), dtype=bool)
    if excluded is not None and len(excluded):
        t = ts.to_numpy()
        for a, b in zip(pd.to_datetime(excluded["start"]).to_numpy(),
                        pd.to_datetime(excluded["end"]).to_numpy()):
            keep &= ~((t >= a) & (t <= b))
    return (ts[keep].dt.strftime("%Y-%m-%d").value_counts() * DT_S / 3600.0).sort_index()


def monthly_spike_rates(events, frame, excluded=None):
    """Natural valid spike counts and rates per valid 12-h daytime day, by month and cause."""
    obs_h = observation_hours_1min(frame["t_local"], excluded)
    obs_df = obs_h.rename("obs_h").reset_index().rename(columns={"index": "date"})
    obs_df.columns = ["date", "obs_h"]
    obs_df["month"] = obs_df["date"].str.slice(0, 7)

    sp = events[(events["class"] == "spike") & events["valid"]].copy()
    sp["month"] = sp["date_local"].str.slice(0, 7)

    months = sorted(obs_df["month"].unique())
    rows = []
    for m in months + ["ALL"]:
        od = obs_df if m == "ALL" else obs_df[obs_df["month"] == m]
        sd = sp if m == "ALL" else sp[sp["month"] == m]
        n_cal = int(od["date"].nunique())
        hrs = float(od["obs_h"].sum())
        eq_days = hrs / DAY_H
        n_all = int(len(sd))
        n_irr = int((sd["cause"] == "irradiance").sum())
        n_non = int((sd["cause"] == "non_irradiance").sum())
        n_mix = int((sd["cause"] == "mixed").sum())
        rows.append({
            "month": m,
            "cal_days": n_cal,
            "valid_days_12h": round(eq_days, 2),
            "spikes": n_all,
            "rate_per_day": round(n_all / eq_days, 3) if eq_days else np.nan,
            "irradiance": n_irr,
            "irr_per_day": round(n_irr / eq_days, 3) if eq_days else np.nan,
            "non_irradiance": n_non,
            "non_irr_per_day": round(n_non / eq_days, 3) if eq_days else np.nan,
            "mixed": n_mix,
            "mixed_per_day": round(n_mix / eq_days, 3) if eq_days else np.nan,
        })
    return pd.DataFrame(rows)


def cause_wind_summary(events, frame, excluded=None):
    """Describe valid spikes by cause, using wind speed and ambient changes."""
    obs_h = observation_hours_1min(frame["t_local"], excluded)
    eq_days = float(obs_h.sum()) / DAY_H
    sp = events[(events["class"] == "spike") & events["valid"]].copy()
    n_total = len(sp)

    rows = []
    for label, sub in [
        ("irradiance", sp[sp["cause"] == "irradiance"]),
        ("non_irradiance", sp[sp["cause"] == "non_irradiance"]),
        ("mixed", sp[sp["cause"] == "mixed"]),
        ("all", sp),
    ]:
        n = len(sub)
        if not n:
            continue
        w_ok = sub["d_wind"].notna()
        rows.append({
            "cause": label,
            "n": n,
            "share_pct": round(100.0 * n / max(n_total, 1), 1),
            "per_day": round(n / eq_days, 3) if eq_days else np.nan,
            "size_med_C": round(float(sub["size_C"].median()), 2),
            "size_iqr_C": f"{sub['size_C'].quantile(0.25):.2f}-{sub['size_C'].quantile(0.75):.2f}",
            "dur_med_min": round(float(sub["duration_s"].median() / 60.0), 1),
            "rate_med_C_per_min": round(float(sub["max_rate_C_per_min"].median()), 2),
            "dG_med_Wm2": round(float(sub["dG"].median()), 1),
            "dT_air_med_C": round(float(sub["dT_air"].median()), 2),
            "wind_pre_med_ms": round(float(sub["wind_pre"].median()), 2) if w_ok.any() else np.nan,
            "wind_ev_med_ms": round(float(sub["wind_ev"].median()), 2) if w_ok.any() else np.nan,
            "wind_min_med_ms": round(float(sub["wind_min"].median()), 2) if w_ok.any() else np.nan,
            "d_wind_med_ms": round(float(sub["d_wind"].median()), 2) if w_ok.any() else np.nan,
            "d_wind_iqr_ms": (f"{sub['d_wind'].quantile(0.25):+.2f} to {sub['d_wind'].quantile(0.75):+.2f}"
                              if w_ok.any() else "-"),
            "d_wind_30m_med_ms": (round(float(sub["d_wind_30m"].median()), 2)
                                  if sub["d_wind_30m"].notna().any() else np.nan),
            "pct_wind_drop": (round(100.0 * float((sub.loc[w_ok, "d_wind"] < 0).mean()), 1)
                              if w_ok.any() else np.nan),
            "pct_wind_drop_gt05": (round(100.0 * float((sub.loc[w_ok, "d_wind"] <= -0.5).mean()), 1)
                                   if w_ok.any() else np.nan),
            "pct_wind_drop30_gt05": (round(100.0 * float((sub["d_wind_30m"].dropna() <= -0.5).mean()), 1)
                                     if sub["d_wind_30m"].notna().any() else np.nan),
        })
    return pd.DataFrame(rows)


def fit_sandia_faiman(frame, min_g=400.0, max_g_range=40.0):
    """Fit steady-state Faiman U(v) = u0 + u1*v on calm-irradiance Sandia daytime rows
    (used strictly as a diagnostic/sensitivity check on CAUSE_U_EFF, never to retrain)."""
    g = frame["irradiance"].to_numpy(dtype=float)
    t_mod = frame[BACK_SENSORS].mean(axis=1).to_numpy(dtype=float)
    ta = frame["T_ambient"].to_numpy(dtype=float)
    ws = frame["wind"].to_numpy(dtype=float)

    # 10-min rolling range of G within each segment to pick near-steady-state rows
    g_rng = (frame.groupby("segment")["irradiance"]
             .transform(lambda s: s.rolling(10, min_periods=10).max()
                        - s.rolling(10, min_periods=10).min()).to_numpy())
    ok = (np.isfinite(g) & np.isfinite(t_mod) & np.isfinite(ta) & np.isfinite(ws)
          & np.isfinite(g_rng) & (g >= min_g) & (g_rng <= max_g_range) & (t_mod - ta > 2.0))
    dt = t_mod[ok] - ta[ok]
    u_obs = g[ok] / dt
    v = ws[ok]
    # Weighted OLS matching Driesse's notebook (§1.2) -> equivalently minimize T error via IRLS/OLS
    # Start with OLS on U = u0 + u1 * v, weighted by (dt / u_obs) = dt^2 / G
    w = dt / np.maximum(u_obs, 1.0)
    X = np.column_stack([np.ones_like(v), v])
    sw = np.sqrt(w)
    beta, *_ = np.linalg.lstsq(X * sw[:, None], u_obs * sw, rcond=None)
    u0, u1 = float(beta[0]), float(beta[1])
    v_med = float(np.median(v))
    return {
        "n_steady_rows": int(ok.sum()),
        "u0": round(u0, 2),
        "u1": round(u1, 2),
        "wind_median_ms": round(v_med, 2),
        "u_eff_at_median_wind": round(u0 + u1 * v_med, 2),
        "u_eff_median_obs": round(float(np.median(u_obs)), 2),
    }


def non_irradiance_wind_profile(events):
    """Split valid non_irradiance spikes into steady-irradiance wind-lull events
    (|dG| < 100 W/m2) vs long high-dG climbs (dG >= 100 W/m2, e.g. morning/post-storm
    ramps where event-mean G_ev understates total irradiance gain) and summarize wind."""
    non = events[(events["class"] == "spike") & events["valid"]
                 & (events["cause"] == "non_irradiance")].copy()
    subgroups = [
        ("steady_G_wind_lull (|dG|<100)", non[non["dG"].abs() < 100.0]),
        ("long_ramp_high_dG (dG>=100)", non[non["dG"] >= 100.0]),
        ("all_non_irradiance", non),
    ]
    rows = []
    for name, sub in subgroups:
        n = len(sub)
        if not n:
            continue
        w_ok = sub["d_wind"].notna()
        rows.append({
            "subgroup": name,
            "n": n,
            "share_of_non_irr_pct": round(100.0 * n / max(len(non), 1), 1),
            "size_med_C": round(float(sub["size_C"].median()), 2),
            "dur_med_min": round(float(sub["duration_s"].median() / 60.0), 1),
            "G_ev_med_Wm2": round(float(sub["G_ev"].median()), 1),
            "dG_med_Wm2": round(float(sub["dG"].median()), 1),
            "wind_pre_med_ms": round(float(sub["wind_pre"].median()), 2) if w_ok.any() else np.nan,
            "wind_ev_med_ms": round(float(sub["wind_ev"].median()), 2) if w_ok.any() else np.nan,
            "wind_min_med_ms": round(float(sub["wind_min"].median()), 2) if w_ok.any() else np.nan,
            "d_wind_med_ms": round(float(sub["d_wind"].median()), 2) if w_ok.any() else np.nan,
            "pct_wind_drop": (round(100.0 * float((sub.loc[w_ok, "d_wind"] < 0).mean()), 1)
                              if w_ok.any() else np.nan),
            "pct_wind_drop_gt05": (round(100.0 * float((sub.loc[w_ok, "d_wind"] <= -0.5).mean()), 1)
                                   if w_ok.any() else np.nan),
            "pct_before_0900": round(100.0 * float((sub["start"].str[11:13].astype(int) < 9).mean()), 1),
        })
    return pd.DataFrame(rows)


def main():
    import argparse
    import json
    import pathlib

    from analysis import sandia_ingest

    ap = argparse.ArgumentParser(description="Sandia 2020 natural spike rate and wind report")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default="out/transfer_sandia")
    a = ap.parse_args()

    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df = sandia_ingest.read_sandia(a.nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = label_1min(frame, site=df.attrs["site"])

    m_tbl = monthly_spike_rates(ev, frame)
    w_tbl = cause_wind_summary(ev, frame)
    ni_tbl = non_irradiance_wind_profile(ev)
    sens_tbl = ev_mod.cause_sensitivity(ev)
    faiman = fit_sandia_faiman(frame)

    ev.to_csv(out / "sandia_events.csv", index=False)
    m_tbl.to_csv(out / "monthly_spike_rates.csv", index=False)
    w_tbl.to_csv(out / "cause_wind_summary.csv", index=False)
    ni_tbl.to_csv(out / "non_irradiance_profile.csv", index=False)
    sens_tbl.to_csv(out / "cause_sensitivity.csv", index=False)
    (out / "sandia_faiman_fit.json").write_text(json.dumps(faiman, indent=2), encoding="utf-8")

    print("=== Monthly natural spike rates (Feb-Dec 2020, real data, Sandia 2020) ===")
    print(m_tbl.to_string(index=False))
    print("\n=== Cause and wind summary ===")
    print(w_tbl.to_string(index=False))
    print("\n=== Non-irradiance wind breakdown ===")
    print(ni_tbl.to_string(index=False))


if __name__ == "__main__":
    main()
