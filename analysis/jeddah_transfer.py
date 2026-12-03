"""Western Region (Jeddah) cross-site test, row B (docs/PREREGISTRATION.md §13).

  python -m analysis.jeddah_transfer checks   # data checks, no labels
  python -m analysis.jeddah_transfer fit      # villa 1 rows up to 2023-05-31 only; freezes all
  python -m analysis.jeddah_transfer test     # scores the Jeddah TEST year ONCE

Rows A and C and every Sandia cell are pending (Sandia file); nothing here reads Sandia data.
"""
import argparse
import hashlib
import json
import math
import pathlib
import subprocess

import numpy as np
import pandas as pd

import config
from analysis import dl_models, jeddah_ingest
from analysis.events import cause_from_fraction
from analysis.jeddah_ingest import DT_S, SITE
from analysis.sandia_learning_curve import _train_gbt_subset
from analysis.sandia_real_train import (H_GRID_DENSE, KAPPA_GRID_DENSE, P_GRID_DENSE,
                                        predict_proba_booster)
from analysis.sandia_spikes import clear_sky_poa_site, solar_angles_site
from analysis.sandia_transfer import NAMES, alarm_rule_1min, cusum_inc_alarms_1min
from sim import thermal

OUT = pathlib.Path("out/jeddah_transfer")            # model files (git-ignored)
DOCS = pathlib.Path("docs/jeddah_transfer")          # frozen selections and results (committed)
TRAIN = ("2022-06-03", "2023-02-28")
VAL = ("2023-03-01", "2023-05-31")
TEST = ("2023-06-01", "2024-06-03")
WINTER = ("2023-10-01", "2024-02-29")                # Oct-Feb subset of the TEST year
CAUSES = ("non_irradiance", "irradiance", "mixed")   # wind-lull class first
N10 = 2                 # 10 min = 2 samples
CHAIN_N = 4             # crossing samples <= 20 min apart are one event
PEAK_N = 6              # peak = max Tm within 30 min after the onset
SILENCE_N = 2           # no new alarm for 10 min
GRACE = pd.Timedelta(minutes=5)
S_SCALE = DT_S / 10.0   # cusum_S keeps the degC*(10-s sample) unit of v1.0
BUDGET = config.PREREG_BUDGET_FA_PER_DAY             # 0.20 false alarms/day
DAY_H = 12.0
KAPPA_GRID = [round(5 * k, 3) for k in KAPPA_GRID_DENSE]   # degC per 5-min sample
LC_SIZES = (14, 30, 60, 90)
LC_SEEDS = (100, 101, 102, 103, 104)
GRU_SEEDS = (0, 1, 2)
GRU_L = 6               # 30-min raw window
GRU_CHANNELS = ["Tm", "Ta", "G", "wind"]
MIN_POS_ROWS = 10       # fewer positive training rows: "not trainable"
N_BOOT, BOOT_SEED = 2000, 0


def days_between(dates, span):
    return [d for d in sorted(set(dates)) if span[0] <= d <= span[1]]


# --- label (§13.2) -----------------------------------------------------------------------

def label(frame, site=SITE):
    """Spike events on a 5-min detector frame. Times are local timestamps."""
    t = frame["t_local"].to_numpy()
    tm, g = (frame[c].to_numpy(dtype=float) for c in ("Tm", "G"))
    wind = frame["wind"].to_numpy(dtype=float)
    seg = frame["segment"].to_numpy()
    cuts = np.flatnonzero(np.r_[True, seg[1:] != seg[:-1], True])
    rows = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        cross = a + N10 + np.flatnonzero(tm[a + N10:b] - tm[a:b - N10] >= config.SPIKE_THETA_C - 1e-9)
        if not len(cross):
            continue
        for chain in np.split(cross, np.flatnonzero(np.diff(cross) > CHAIN_N) + 1):
            i_on, i_last = int(chain[0]), int(chain[-1])
            i_pk = i_on + int(np.argmax(tm[i_on:min(i_on + PEAK_N + 1, b)]))
            i_s = i_on - 1 if tm[i_on - 1] <= tm[i_on - 2] else i_on - 2
            size, dur = tm[i_pk] - tm[i_s], (i_pk - i_s) * DT_S
            d_g = g[i_s:i_pk + 1].mean() - g[max(i_s - N10, a):i_s + 1].min()
            f_g = d_g / config.CAUSE_U_EFF * (1 - math.exp(-dur / (config.CAUSE_TAU_MIN * 60))) / size
            ts_on = pd.Timestamp(t[i_on])
            cos_z, _ = solar_angles_site(ts_on.day_of_year, ts_on.hour * 60.0 + ts_on.minute, site)
            w_pre, w_ev = wind[max(i_s - N10, a):i_s + 1], wind[i_s + 1:i_pk + 1]
            rows.append({
                "date_local": ts_on.strftime("%Y-%m-%d"), "start": pd.Timestamp(t[i_s]),
                "t_on": ts_on, "t_pk": pd.Timestamp(t[i_pk]),
                "end": pd.Timestamp(t[max(i_pk, i_last)]) + GRACE,
                "valid": bool(cos_z >= config.SPIKE_MIN_COS_ZENITH),
                "cause": cause_from_fraction(f_g), "size_C": float(size),
                "duration_min": dur / 60.0, "dG": float(d_g), "f_G": float(f_g),
                "cos_zenith": float(cos_z),
                "wind_pre": float(np.nanmean(w_pre)) if np.isfinite(w_pre).any() else np.nan,
                "wind_ev": float(np.nanmean(w_ev)) if np.isfinite(w_ev).any() else np.nan,
            })
    ev = pd.DataFrame(rows, columns=["date_local", "start", "t_on", "t_pk", "end", "valid", "cause",
                                     "size_C", "duration_min", "dG", "f_G", "cos_zenith",
                                     "wind_pre", "wind_ev"])
    ev.insert(0, "event_id", np.arange(1, len(ev) + 1))
    return ev


def targets(frame, events):
    """y = 1 on the first 10 min of a valid rise (t_s < t <= t_s + 10 min); the rest of the
    event window and neutral events are masked out of training."""
    ts = frame["t_local"].to_numpy()
    y, use = np.zeros(len(ts), dtype=int), np.ones(len(ts), dtype=bool)
    for e in events.itertuples():
        s, end = np.datetime64(e.start), np.datetime64(e.end)
        i0, i1 = np.searchsorted(ts, s, "right"), np.searchsorted(ts, end, "right")
        if e.valid:
            ip = np.searchsorted(ts, s + np.timedelta64(10, "m"), "right")
            y[i0:ip] = 1
            use[ip:i1] = False
        else:
            use[np.searchsorted(ts, s):i1] = False
    return y, use


# --- features (§13.4) --------------------------------------------------------------------

def fit_u(frame, rows=None):
    """Faiman U = median G / (Tm - Ta) on steady rows of the given (training) rows only."""
    g, seg = frame["G"].to_numpy(dtype=float), frame["segment"].to_numpy()
    d_t = (frame["Tm"] - frame["Ta"]).to_numpy(dtype=float)
    win = np.lib.stride_tricks.sliding_window_view(g, N10 + 1)
    rng = np.full(len(g), np.inf)
    rng[N10:] = np.where(seg[N10:] == seg[:-N10], win.max(axis=1) - win.min(axis=1), np.inf)
    ok = (g >= 400.0) & (rng <= 40.0) & (d_t > 2.0)
    if rows is not None:
        ok &= rows
    return float(np.median(g[ok] / d_t[ok]))


def features(frame, u, site=SITE):
    """The 10 v1.0 no-wind features at 5 min; NaN until 10 min of history in the segment."""
    seg = frame["segment"].to_numpy()
    tm, ta, g = (frame[c].to_numpy(dtype=float) for c in ("Tm", "Ta", "G"))
    ts = frame["t_local"]
    doy = ts.dt.day_of_year.to_numpy()
    minute = (ts.dt.hour * 60.0 + ts.dt.minute).to_numpy()
    a_res = 1.0 - math.exp(-DT_S / (config.CUSUM_RES_TAU_MIN * 60.0))
    floor = config.G_FLOOR
    X = np.full((len(frame), len(NAMES)), np.nan)
    for i in range(len(frame)):
        if i == 0 or seg[i] != seg[i - 1]:
            k0, model_t, r_base, S, d = i, tm[i], 0.0, 0.0, 0.0
        else:
            model_t = thermal.step(model_t, g[i - 1], ta[i - 1], config.CUSUM_WIND_CONST,
                                   dt=DT_S, u0=u, u1=0.0)
            r = tm[i] - model_t
            d = r - r_base
            r_base += a_res * (r - r_base)
            S = max(0.0, S + S_SCALE * (d - config.HYBRID_CUSUM_K))
        if i - k0 < N10:
            continue
        cos_z, cos_aoi = solar_angles_site(int(doy[i]), float(minute[i]), site)
        g_cs = clear_sky_poa_site(cos_z, cos_aoi, site["tilt_deg"])
        gw = g[i - N10:i + 1]
        rise1 = tm[i] - tm[i - 1]
        X[i] = (rise1, rise1, tm[i] - tm[i - N10],                 # rise_2m = rise_5m, rise_10m
                (g[i] - g[i - 1]) / max(g[i - 1], floor),          # g_change_2m (1 sample)
                (gw.max() - gw.min()) / max(g[i], floor),          # g_range_10m
                g[i] / max(g_cs, floor), cos_z,                    # kc, cos_zenith
                (tm[i] - ta[i]) / max(g[i], floor) * 1000.0, d, S)  # excess_per_g, cusum_d, cusum_S
    return X


def gru_windows(frame):
    """Raw 30-min windows (N, 6, 4) of Tm, Ta, G, wind and a mask of complete windows."""
    v = frame[GRU_CHANNELS].to_numpy(dtype=np.float32)
    seg = frame["segment"].to_numpy()
    win = np.full((len(v), GRU_L, len(GRU_CHANNELS)), np.nan, dtype=np.float32)
    win[GRU_L - 1:] = np.lib.stride_tricks.sliding_window_view(v, GRU_L, axis=0).transpose(0, 2, 1)
    ok = np.isfinite(win).all(axis=(1, 2))
    ok[GRU_L - 1:] &= seg[GRU_L - 1:] == seg[:len(v) - GRU_L + 1]
    return win, ok


# --- alarms ------------------------------------------------------------------------------

def score_alarms(score, thr, seg):
    return alarm_rule_1min(score, thr, seg, persist=1, silence_n=SILENCE_N)


def cusum_alarms(tm, seg, kappa, h):
    return cusum_inc_alarms_1min(tm, seg, kappa, h, warmup_n=N10, silence_n=SILENCE_N)


# --- scoring and bootstrap (§13.6) -------------------------------------------------------

def score(frame, alarms, events, dates, per_event=False):
    """Per-day counts and per-event matches on the given local dates.
    Default (the scorer of the primary result): an alarm inside two overlapping event windows
    is credited to the earlier event only. `per_event=True` is the §13.6 rule as written
    (every event whose window holds the alarm is detected); used for the labelled second look."""
    dates = sorted(dates)
    in_d = frame["date"].isin(dates).to_numpy()
    t_al = frame["t_local"].to_numpy()[in_d & alarms]
    ev = events[events["date_local"].isin(dates)]
    sp, neu = ev[ev["valid"]].reset_index(drop=True), ev[~ev["valid"]]
    s0, s1 = sp["start"].to_numpy(), sp["end"].to_numpy()
    n0, n1 = neu["start"].to_numpy(), neu["end"].to_numpy()
    first, fa = {}, []
    for t in t_al:
        k = np.flatnonzero((s0 < t) & (t <= s1))
        if len(k):
            for j in (k if per_event else k[:1]):
                first.setdefault(int(j), t)
        elif not np.any((n0 <= t) & (t <= n1)):
            fa.append(t)
    m = sp[["date_local", "cause", "t_on", "t_pk"]].copy()
    t_first = np.array([first.get(k, np.datetime64("NaT", "ns")) for k in range(len(sp))],
                       dtype="datetime64[ns]")
    m["t_alarm"] = t_first
    m["detected"] = ~np.isnat(t_first)
    m["lead_min"] = (sp["t_pk"].to_numpy() - t_first) / np.timedelta64(1, "m")

    day = pd.DataFrame(index=pd.Index(dates, name="date"))
    day["obs_h"] = frame.loc[in_d, "date"].value_counts().reindex(dates, fill_value=0) * DT_S / 3600
    fa_days = pd.Series(pd.to_datetime(fa)).dt.strftime("%Y-%m-%d")
    day["fp"] = fa_days.value_counts().reindex(dates, fill_value=0).to_numpy()
    for c in CAUSES:
        mc = m[m["cause"] == c]
        day[f"n_{c}"] = mc["date_local"].value_counts().reindex(dates, fill_value=0).to_numpy()
        day[f"tp_{c}"] = (mc.loc[mc["detected"], "date_local"].value_counts()
                          .reindex(dates, fill_value=0).to_numpy())
    return day, m


def pool(a, b):
    """Villa 1 + villa 2: counts of one calendar day are added, events are stacked."""
    return a[0].add(b[0], fill_value=0), pd.concat([a[1], b[1]], ignore_index=True)


def _arrays(day, m):
    pos = {d: i for i, d in enumerate(day.index)}
    det = m[m["detected"]]
    return {"n": day[[f"n_{c}" for c in CAUSES]].to_numpy(dtype=float),
            "tp": day[[f"tp_{c}" for c in CAUSES]].to_numpy(dtype=float),
            "fp": day["fp"].to_numpy(dtype=float), "h": day["obs_h"].to_numpy(dtype=float),
            "ev_day": det["date_local"].map(pos).to_numpy(dtype=int),
            "lead": det["lead_min"].to_numpy(dtype=float)}


def _stats(a, w):
    """All metrics when day i is counted w[i] times."""
    n, tp, fp, h = w @ a["n"], w @ a["tp"], w @ a["fp"], w @ a["h"]
    lead = np.repeat(a["lead"], w[a["ev_day"]].astype(int))
    with np.errstate(divide="ignore", invalid="ignore"):
        rec, prec = tp.sum() / n.sum(), np.float64(tp.sum()) / (tp.sum() + fp)
        out = {"recall": rec, "precision": prec, "F1": 2 * prec * rec / (prec + rec),
               "FA_per_day": fp / (h / DAY_H),
               "lead_median_min": np.median(lead) if len(lead) else np.nan,
               "after_peak": np.mean(lead < 0) if len(lead) else np.nan}
        out.update({f"recall_{c}": tp[j] / n[j] for j, c in enumerate(CAUSES)})
    return {k: float(v) for k, v in out.items()}


def summarise(day, m):
    out = _stats(_arrays(day, m), np.ones(len(day)))
    out.update({"n_events": int(len(m)), "days": int((day["obs_h"] > 0).sum()),
                **{f"n_{c}": int((m["cause"] == c).sum()) for c in CAUSES}})
    return out


def bootstrap(scored, ref=None, n=N_BOOT, seed=BOOT_SEED):
    """Day-block bootstrap. `scored`: name -> (day, m), all on the same days.
    Returns name -> metric -> [lo, hi] and, with `ref`, name -> metric -> [mean, lo, hi]
    of (name - ref) on the same resampled days."""
    arr = {k: _arrays(*v) for k, v in scored.items()}
    n_days = len(next(iter(scored.values()))[0])
    rng = np.random.default_rng(seed)
    draws = {k: [] for k in arr}
    for _ in range(n):
        w = np.bincount(rng.integers(0, n_days, n_days), minlength=n_days).astype(float)
        for k, a in arr.items():
            draws[k].append(_stats(a, w))
    draws = {k: pd.DataFrame(v) for k, v in draws.items()}
    ci = {k: {c: [float(np.nanpercentile(d[c], 2.5)), float(np.nanpercentile(d[c], 97.5))]
              for c in d} for k, d in draws.items()}
    diff = {}
    if ref is not None:
        for k, d in draws.items():
            if k != ref:
                x = d - draws[ref]
                diff[k] = {c: [float(np.nanmean(x[c])), float(np.nanpercentile(x[c], 2.5)),
                               float(np.nanpercentile(x[c], 97.5))] for c in x}
    return ci, diff


def pick(scored):
    """Operating point on VAL (§13.6). `scored`: [(setting, stats)] ordered loose -> strict.
    Highest recall with FA/day <= budget; ties -> wind-lull recall -> fewest FA -> stricter."""
    def key(s):
        lull = s["recall_non_irradiance"]
        return (s["recall"], lull if lull == lull else -1.0, -s["FA_per_day"])
    ok = [x for x in scored if x[1]["FA_per_day"] <= BUDGET + 1e-12 and x[1]["recall"] == x[1]["recall"]]
    if ok:
        best = max(reversed(ok), key=lambda x: key(x[1]))
        return best[0], best[1], True
    best = min(reversed(scored), key=lambda x: (x[1]["FA_per_day"], -x[1]["recall"]))
    return best[0], best[1], False


def tune(frame, events, dates, alarm_fn, settings):
    return pick([(s, summarise(*score(frame, alarm_fn(s), events, dates))) for s in settings])


# --- data checks (no labels) -------------------------------------------------------------

def checks():
    import pvlib

    out = {}
    for villa in (1, 2):
        raw = jeddah_ingest.read_raw(villa)
        frame, counts = jeddah_ingest.detector_frame(villa)
        d_ex = (frame["Tm"] - frame["Ta"]).to_numpy()
        seg, g = frame["segment"].to_numpy(), frame["G"].to_numpy()
        ch = np.full(len(frame), np.nan)
        ch[N10:] = np.where(seg[N10:] == seg[:-N10], d_ex[N10:] - d_ex[:-N10], np.nan)
        ok = (g > 600) & np.isfinite(ch) & frame["wind"].notna().to_numpy()
        peak = frame.loc[frame.groupby("date")["G"].idxmax()]
        peak = peak[peak["G"] >= 600]
        noon = pvlib.solarposition.sun_rise_set_transit_spa(
            pd.DatetimeIndex(peak["date"]).tz_localize("Etc/GMT-3"), SITE["lat"], SITE["lon"])["transit"]
        off = (peak["t_local"].to_numpy() - noon.dt.tz_localize(None).to_numpy()) / np.timedelta64(1, "m")
        tm = raw["Tm"].dropna()
        out[f"villa{villa}"] = {
            "first_row": str(raw["t_local"].min()), "last_row": str(raw["t_local"].max()),
            "rows_dropped": counts, "usable_daytime_rows": len(frame),
            "usable_days": int(frame["date"].nunique()),
            "missing_values_raw": {c: int(raw[c].isna().sum()) for c in jeddah_ingest.VALUES},
            "share_whole_degree_Tm": float((tm == tm.round()).mean()),
            "tz_check_median_peak_minus_solar_noon_min": float(np.median(off)),
            "tz_check_days": len(off),
            "wind_check_corr": float(np.corrcoef(frame["wind"].to_numpy()[ok], ch[ok])[0, 1]),
            "wind_check_rows": int(ok.sum()),
            "wind_median_ms": float(frame["wind"].median()),
        }
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / "data_checks.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


# --- fit: villa 1, rows up to the end of VAL only ----------------------------------------

def _sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def fit_nasim(frame, events, y, use, sub_days, val_days):
    """One NASIM-GBT on `sub_days` (own Faiman fit), alarm threshold chosen on VAL."""
    rows = frame["date"].isin(sub_days).to_numpy()
    u = fit_u(frame, rows)
    X = features(frame, u)
    fit_rows = use & rows
    n_pos = int(y[fit_rows & np.isfinite(X).all(axis=1)].sum())
    model = _train_gbt_subset(X, y, fit_rows) if n_pos >= MIN_POS_ROWS else None
    if model is None:
        return None, {"trainable": False, "u": u, "n_pos_rows": n_pos, "days": len(sub_days)}
    p = predict_proba_booster(model.booster_, X)
    seg = frame["segment"].to_numpy()
    thr, val, met = tune(frame, events, val_days, lambda s: score_alarms(p, s, seg), P_GRID_DENSE)
    return model, {"trainable": True, "u": u, "n_pos_rows": n_pos, "days": len(sub_days),
                   "p_thr": thr, "val": val, "val_met_budget": met}


def fit():
    frame, _ = jeddah_ingest.detector_frame(1)
    frame = frame[frame["date"] <= VAL[1]].reset_index(drop=True)   # TEST rows never enter
    events = label(frame)
    y, use = targets(frame, events)
    tr, va = days_between(frame["date"], TRAIN), days_between(frame["date"], VAL)
    tm, seg = frame["Tm"].to_numpy(dtype=float), frame["segment"].to_numpy()
    OUT.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(parents=True, exist_ok=True)
    spikes = events[events["valid"]]
    frozen = {
        "code_commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                      text=True).stdout.strip(),
        "splits": {"TRAIN": TRAIN, "VAL": VAL, "TEST": TEST, "train_days": len(tr), "val_days": len(va)},
        "spikes": {name: {"all": int(len(s)), **{c: int((s["cause"] == c).sum()) for c in CAUSES}}
                   for name, s in (("TRAIN", spikes[spikes["date_local"].isin(tr)]),
                                   ("VAL", spikes[spikes["date_local"].isin(va)]))},
        "seeds": {"gbt": 0, "learning_curve": LC_SEEDS, "gru": GRU_SEEDS, "bootstrap": BOOT_SEED},
    }

    grid = [(k, h) for h in H_GRID_DENSE for k in KAPPA_GRID]       # loose -> strict in h
    (kappa, h), val, met = tune(frame, events, va, lambda s: cusum_alarms(tm, seg, *s), grid)
    frozen["cusum"] = {"kappa": kappa, "h": h, "val": val, "val_met_budget": met}
    print("CUSUM", frozen["cusum"])

    subsets = {"all": tr}
    for n in LC_SIZES:
        for s in LC_SEEDS:
            subsets[f"n{n}_s{s}"] = sorted(np.random.default_rng(s).choice(tr, n, replace=False).tolist())
    frozen["nasim"] = {}
    for name, sub in subsets.items():
        model, rec = fit_nasim(frame, events, y, use, sub, va)
        if model is not None:
            path = OUT / f"nasim_{name}.txt"
            model.booster_.save_model(str(path))
            rec["sha256"] = _sha(path)
        rec["first_day"], rec["last_day"] = sub[0], sub[-1]
        frozen["nasim"][name] = rec
        print("NASIM", name, {k: rec.get(k) for k in ("u", "n_pos_rows", "p_thr", "val_met_budget")})

    win, ok = gru_windows(frame)
    cut = tr[int(0.8 * len(tr))]                                    # last 20 % of TRAIN days: early stopping
    d = frame["date"].to_numpy()
    r_fit, r_es = use & ok & (d < cut), use & ok & (d >= cut) & (d <= TRAIN[1])
    mean, std = dl_models.fit_scaler(win, r_fit)
    Xs = dl_models.apply_scaler(win, mean, std)
    frozen["gru"] = {}
    for s in GRU_SEEDS:
        net = dl_models.CausalGRUNet(in_ch=len(GRU_CHANNELS), hidden_dim=32, head_dim=32, seed=s)
        info = dl_models.train_network(net, Xs[r_fit], y[r_fit], Xs[r_es], y[r_es], weighting="none",
                                       epochs=25, batch_size=512, lr=2e-3, weight_decay=1e-4,
                                       patience=5, seed=s)
        p = np.where(ok, net.predict_proba(np.nan_to_num(Xs)), np.nan)
        thr, val, met = tune(frame, events, va, lambda t: score_alarms(p, t, seg), P_GRID_DENSE)
        path = OUT / f"gru_seed{s}.npz"
        np.savez(path, mean=mean, std=std, **net.clone_weights())
        frozen["gru"][str(s)] = {"p_thr": thr, "val": val, "val_met_budget": met,
                                 "n_params": net.n_params(), "best_epoch": info["best_epoch"],
                                 "early_stop_from": cut, "sha256": _sha(path)}
        print("GRU", s, frozen["gru"][str(s)])
    (DOCS / "frozen_val_selections.json").write_text(json.dumps(frozen, indent=1))


# --- test: the Jeddah TEST year, once ----------------------------------------------------

def _cell(scored, ref="NASIM-GBT", base="CUSUM"):
    """Point values, 95 % CIs and paired differences (NASIM - CUSUM, every other - NASIM)."""
    ci, vs_cusum = bootstrap({k: scored[k] for k in (ref, base)}, ref=base)
    ci_all, vs_nasim = bootstrap(scored, ref=ref)
    return {"stats": {k: summarise(*v) for k, v in scored.items()}, "ci": ci_all,
            "nasim_minus_cusum": vs_cusum[ref],
            "minus_nasim": {k: v for k, v in vs_nasim.items() if k.startswith("GRU")}}


def test(force=False):
    import lightgbm as lgb

    marker = DOCS / "TEST_EVALUATED.json"
    if marker.exists() and not force:
        raise SystemExit(f"{marker} exists: the Jeddah TEST year was already evaluated (§13.7).")
    frozen = json.loads((DOCS / "frozen_val_selections.json").read_text())
    for name, rec in list(frozen["nasim"].items()) + [(f"gru_seed{s}", r) for s, r in frozen["gru"].items()]:
        f = OUT / (f"nasim_{name}.txt" if name in frozen["nasim"] else f"{name}.npz")
        if rec.get("sha256") and _sha(f) != rec["sha256"]:
            raise SystemExit(f"{f} does not match its frozen SHA-256")

    scored, curve, summary, months = {}, [], {}, []
    for villa in (1, 2):
        frame, _ = jeddah_ingest.detector_frame(villa)
        events = label(frame)
        events.to_csv(OUT / f"events_villa{villa}.csv", index=False)
        tm, seg = frame["Tm"].to_numpy(dtype=float), frame["segment"].to_numpy()
        spans = {"TEST": days_between(frame["date"], TEST), "Oct-Feb": days_between(frame["date"], WINTER)}
        sp = events[events["valid"]]
        summary[f"villa{villa}"] = {
            name: {"days": len(dd), "spikes": int(sp["date_local"].isin(dd).sum()),
                   **{c: int((sp["date_local"].isin(dd) & (sp["cause"] == c)).sum()) for c in CAUSES}}
            for name, dd in {"all": sorted(frame["date"].unique()), **spans}.items()}
        summary[f"villa{villa}"]["neutral_low_sun"] = int((~events["valid"]).sum())
        summary[f"villa{villa}"]["wind_by_cause"] = {
            c: {"wind_pre_median": float(s["wind_pre"].median()), "wind_ev_median": float(s["wind_ev"].median()),
                "share_wind_drop": float((s["wind_ev"] < s["wind_pre"]).mean())}
            for c in CAUSES for s in [sp[sp["cause"] == c]] if len(s)}
        summary[f"villa{villa}"]["cause_sensitivity"] = {
            f"{lo:.2f}/{hi:.2f}": {c: int((sp["f_G"].map(lambda f: cause_from_fraction(f, lo, hi)) == c).sum())
                                   for c in CAUSES} for lo, hi in config.CAUSE_SENSITIVITY}
        mon = sp.assign(month=sp["date_local"].str[:7]).groupby(["month", "cause"]).size().unstack(fill_value=0)
        n_days = frame.assign(month=frame["date"].str[:7]).groupby("month")["date"].nunique()
        mon = mon.reindex(n_days.index, fill_value=0).assign(days=n_days)   # keep months without spikes
        months.append(mon.assign(villa=villa).reset_index())

        alarms = {"CUSUM": cusum_alarms(tm, seg, frozen["cusum"]["kappa"], frozen["cusum"]["h"])}
        feats = {}
        for name, rec in frozen["nasim"].items():
            if not rec["trainable"]:
                continue
            if rec["u"] not in feats:
                feats[rec["u"]] = features(frame, rec["u"])
            p = predict_proba_booster(lgb.Booster(model_file=str(OUT / f"nasim_{name}.txt")), feats[rec["u"]])
            alarms["NASIM-GBT" if name == "all" else f"lc_{name}"] = score_alarms(p, rec["p_thr"], seg)
        alarms["Threshold (3 degC / 10 min)"] = score_alarms(feats[frozen["nasim"]["all"]["u"]][:, 2],
                                                            config.SPIKE_THETA_C - 1e-9, seg)
        win, ok = gru_windows(frame)
        for s, rec in frozen["gru"].items():
            w = np.load(OUT / f"gru_seed{s}.npz")
            net = dl_models.CausalGRUNet(in_ch=len(GRU_CHANNELS), hidden_dim=32, head_dim=32, seed=int(s))
            net.load_weights(w)
            p = np.where(ok, net.predict_proba(np.nan_to_num(dl_models.apply_scaler(win, w["mean"], w["std"]))), np.nan)
            alarms[f"GRU seed {s}"] = score_alarms(p, rec["p_thr"], seg)
        for span, dd in spans.items():
            for det, al in alarms.items():
                scored[(span, f"villa{villa}", det)] = score(frame, al, events, dd)

    for span in ("TEST", "Oct-Feb"):
        for det in {k[2] for k in scored}:
            scored[(span, "pooled", det)] = pool(scored[(span, "villa1", det)], scored[(span, "villa2", det)])
    cells = {}
    for span in ("TEST", "Oct-Feb"):
        for where in ("pooled", "villa1", "villa2"):
            here = {k[2]: v for k, v in scored.items() if k[:2] == (span, where)}
            cells[f"{span} / {where}"] = _cell({k: v for k, v in here.items() if not k.startswith("lc_")})
            if span == "TEST":
                for det, v in here.items():
                    if det.startswith("lc_") or det == "NASIM-GBT":
                        name = "all" if det == "NASIM-GBT" else det[3:]
                        curve.append({"model": name, "where": where, "train_days": frozen["nasim"][name]["days"],
                                      **summarise(*v)})
    results = {"data_summary": summary, "cells": cells, "learning_curve": curve}
    (DOCS / "results.json").write_text(json.dumps(results, indent=1))
    pd.concat(months).to_csv(DOCS / "spikes_per_month.csv", index=False)
    marker.write_text(json.dumps({"evaluated": pd.Timestamp.now().isoformat(timespec="seconds"),
                                  "frozen_code_commit": frozen["code_commit"]}))
    c = cells["TEST / pooled"]
    print("H1 wind-lull recall, NASIM - CUSUM [mean, lo, hi]:", c["nasim_minus_cusum"]["recall_non_irradiance"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["checks", "fit", "test"])
    ap.add_argument("--force", action="store_true", help="test: evaluate again (breaks §13.7)")
    args = ap.parse_args()
    {"checks": checks, "fit": fit, "test": lambda: test(args.force)}[args.step]()
