"""Control-loop analysis (step 6): per event and per arm. PROPOSAL; labelled SYNTHETIC until
real data exists (pass --real only for files from the rig).

Inputs: a folder with the logger's day files (CSV v5, analysis/ingest.py reads them) and
the firmware's /ctrl_events.csv. Every event is analysed in the arm it was ASSIGNED
(intention to treat): events that a pump fault or a reboot ended early stay in, with their
`end` code; an event without rows in its windows is left out and counted.

Per event (t0 = the trigger time in the events file; T = mean of T1..T5):
  drop_C        temperature drop, the MAIN outcome: mean T over PRE_S before t0 minus mean
                T over POST_S after t0 (just after the spray). Positive = cooler.
  effect_C      drop minus the mean drop of the arm-0 events (no spray) of the same load
                mode: randomization makes arm 0 the counterfactual of every arm.
  gain_J        the energy the cooling gave back over GAIN_S from t0, against the mean
                arm-0 course of the same load mode, ALWAYS gamma-based (decision MAIN
                2026-11-22: logged power cannot show the temperature effect - the daily
                charge controller does not hold the MPP, and the dropped 3 ohm resistor sat
                on the flat-current part of the I-V curve below ~950 W/m2):
                    gain = |gamma| * P_ref(G) * cooling(t) dt, P_ref = P_NOM_W * G / 1000
                    [EST: the 100 W listing], gamma = config.GAMMA_LIT (-0.40 %/degC, assumed)
                    with the sensitivity range config.GAMMA_LIT_RANGE in gain_lo_J / gain_hi_J.
                cooling(t) = (T0 course - this event's course), both relative to their PRE mean.
  pump_J        from the events file (pump_Wh x 3600, the pump INA226)
  net_J         gain_J - pump_J
  litres        from the events file (empty while FLOW_PULSES_PER_L is not measured)

    python -m control.analyze                  the simulation (control/sim.py), SYNTHETIC
    python -m control.analyze <folder> --real  real files (labels drop "SYNTHETIC")
"""
import argparse
import pathlib
import re

import numpy as np
import pandas as pd
from scipy import stats

import config
from analysis import ingest
from data.schema import BACK_SENSORS, CTRL_EVENTS_COLUMNS, CTRL_ORIGINS

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out/control/analysis"
PRE_S = 180            # [ASSUMPTION] window before the trigger
SPRAY_S = 60           # pv_config.h CTRL_SPRAY_S
POST_S = (SPRAY_S, SPRAY_S + 120)   # [ASSUMPTION] the 2 min right after the spray
GAIN_S = 15 * 60       # [ASSUMPTION] = the lockout: the cooling has decayed by then (tau ~6 min)
P_NOM_W = 100.0        # [EST] seller listing Pmax; the reference power of the gamma method
MIN_CONTROLS = 3       # arm-0 events needed for a counterfactual
SYN = "SYNTHETIC"


def read_events(folder):
    """/ctrl_events.csv and its further parts, line by line and by position, so that a damaged line hides no other one
    (0x00 and bytes that are not text end a line: what comes behind them can belong to another one).
    Lines written before 2026-12-10 lack the last two columns (data/schema.py)."""
    path = pathlib.Path(folder) / "ctrl_events.csv"
    lines = [line.strip() for f in ingest.card_files(path) or [path] for line in
             re.split("[\r\n\x00\ufffd]", f.read_text(encoding="utf-8", errors="replace"))]
    cells, width = [line.split(",") for line in sorted(lines, key=len, reverse=True)], len(CTRL_EVENTS_COLUMNS)
    e = pd.DataFrame([c + [""] * (width - len(c)) for c in cells if len(c) <= width],
                     columns=CTRL_EVENTS_COLUMNS, dtype=str)
    e["t0"] = pd.to_datetime(e["date"] + " " + e["time"], utc=True, errors="coerce", format="%Y-%m-%d %H:%M:%S")
    clock = e["t0"].notna() & (e["time"].str.len() == 8)
    skipped = ((e["event_id"] + e["arm"] == "") & e["origin"].isin(CTRL_ORIGINS)
               & (clock | (e["date"] + e["time"] == "")))
    e = e[skipped | clock & e["event_id"].str.fullmatch(r"\d+")]
    # Each once, by its longest line. No two events start in one second, but two alarms can be skipped in one.
    more = (e["uptime_ms"] + e["origin"]).where(e["event_id"] == "", "")
    e = e[~e.assign(more=more).duplicated(["date", "time", "more"])]
    e = e.sort_values(["t0", "uptime_ms"]).reset_index(drop=True)
    for c in ("duty_pct", "score", "G", "bat_V", "sprayed_s", "litres", "pump_Wh", "pump_J", "mean_pump_I"):
        e[c] = pd.to_numeric(e[c], errors="coerce")
    return e


def _courses(rows, t0, gain_s=GAIN_S):
    """Rows from t0 - PRE_S to t0 + gain_s, indexed by seconds from t0 (10 s steps)."""
    lo, hi = t0 - pd.Timedelta(seconds=PRE_S), t0 + pd.Timedelta(seconds=gain_s)
    w = rows[(rows["t_utc"] >= lo) & (rows["t_utc"] <= hi)]
    if "probe_flag" in w.columns:
        w = w[w["probe_flag"].fillna(0) == 0]
    if w.empty:
        return None
    s = ((w["t_utc"] - t0).dt.total_seconds() / 10).round().astype(int) * 10
    out = pd.DataFrame({"T": w[BACK_SENSORS].mean(axis=1).to_numpy(),
                        "G": w["irradiance"].to_numpy()}, index=s.to_numpy())
    return out[~out.index.duplicated()]


def _pre_charge_limited(rows, t0, pre_s=PRE_S):
    """C6: evaluate battery charge-limiting strictly from rows BEFORE t0 (t_utc < t0),
    never from post-alarm voltages that spraying can alter."""
    if "bat_V" not in rows.columns:
        return False
    lo = t0 - pd.Timedelta(seconds=pre_s)
    pre = rows[(rows["t_utc"] >= lo) & (rows["t_utc"] < t0)].sort_values("t_utc")
    if pre.empty:
        return False
    return bool(ingest.charge_limited(pre).any())


def per_event(rows, events, gamma=config.GAMMA_LIT, gamma_range=config.GAMMA_LIT_RANGE,
              washout_min=25.0, washout_tol_c=1.0):
    """One line per started event (skipped alarms are counted, not analysed). The numbers of the events start again
    at 1 when the logger loses its saved state, so nothing here goes by them."""
    ev = events[events["event_id"] != ""].copy()
    ev = ev.sort_values("t0").reset_index(drop=True)
    grid = np.arange(0, GAIN_S + 1, 10)
    recs, courses = [], {}
    prev_by_day = {}
    for k, e in ev.iterrows():
        t0 = e["t0"]
        t_local = t0.tz_convert(config.TZ)
        local_day = t_local.strftime("%Y-%m-%d")
        tod_h = t_local.hour + t_local.minute / 60.0 + t_local.second / 3600.0
        prev = prev_by_day.get(local_day)
        prev_duty = np.nan if prev is None else prev["duty_pct"]
        gap_min = np.nan if prev is None else (t0 - prev["t0"]).total_seconds() / 60.0
        pre_cl = _pre_charge_limited(rows, t0)

        c = _courses(rows, t0)
        pre = None if c is None else c.loc[c.index < 0]
        post = None if c is None else c.loc[(c.index >= POST_S[0]) & (c.index <= POST_S[1])]
        if c is None or pre.empty or post.empty:
            recs.append(dict(usable=False, tod_h=tod_h,
                             prev_duty_pct=prev_duty, gap_from_prev_min=gap_min,
                             pre_charge_limited=pre_cl, carryover_flagged=False))
            prev_by_day[local_day] = {"t0": t0, "duty_pct": float(e["duty_pct"]), "t_pre": np.nan}
            continue
        t_pre = float(pre["T"].mean())
        carryover = bool(
            prev is not None and pd.notna(prev["duty_pct"]) and prev["duty_pct"] > 0
            and (gap_min < washout_min
                 or (pd.notna(prev["t_pre"]) and (t_pre - prev["t_pre"]) < -washout_tol_c))
        )
        c = c.reindex(grid)
        courses[k] = pd.DataFrame({"dT": c["T"] - t_pre, "G": c["G"]})
        recs.append(dict(usable=True, t_pre=t_pre,
                         drop_C=t_pre - float(post["T"].mean()), tod_h=tod_h,
                         prev_duty_pct=prev_duty, gap_from_prev_min=gap_min,
                         pre_charge_limited=pre_cl, carryover_flagged=carryover))
        prev_by_day[local_day] = {"t0": t0, "duty_pct": float(e["duty_pct"]), "t_pre": t_pre}
    out = ev.assign(event_id=ev["event_id"].astype(int)).join(pd.DataFrame(recs))
    wh_j = out["pump_Wh"].fillna(0.0) * 3600
    if "pump_J" in out.columns:
        out["pump_J"] = pd.to_numeric(out["pump_J"], errors="coerce").fillna(wh_j)
    else:
        out["pump_J"] = wh_j
    for col in ("effect_C", "gain_J", "gain_lo_J", "gain_hi_J", "net_J"):
        out[col] = np.nan
    out["net_method"] = ""
    for mode, g in out[out["usable"]].groupby("load_mode"):
        controls = g.index[g["duty_pct"] == 0]
        if len(controls) < MIN_CONTROLS:
            continue
        out.loc[g.index, "effect_C"] = g["drop_C"] - g.loc[g["duty_pct"] == 0, "drop_C"].mean()
        dT0 = pd.concat([courses[k]["dT"] for k in controls], axis=1).mean(axis=1)
        for k, e in g.iterrows():
            c = courses[k]
            cooling = (dT0 - c["dT"]).fillna(0.0)
            p_ref = P_NOM_W * c["G"].fillna(0.0) / 1000
            gam = {name: abs(x) * (p_ref * cooling).sum() * 10
                   for name, x in (("c", gamma), ("lo", gamma_range[0]), ("hi", gamma_range[1]))}
            gain = gam["c"]
            g_lo, g_hi = sorted((gam["lo"], gam["hi"]))
            method = f"gamma {gamma * 100:+.2f} %/degC"
            out.loc[k, ["gain_J", "gain_lo_J", "gain_hi_J", "net_J", "net_method"]] = [
                gain, g_lo, g_hi, gain - e["pump_J"], method]
    return out


def ancova(ev, exclude_pre_charge_limited=True, exclude_carryover=False, ref_arm=0.0):
    """Primary control-loop outcome model (ANCOVA):
        drop_C ~ C(duty_pct, ref=0) + t_pre + G + tod_h + prev_duty_pct
    Uses strictly pre-alarm exclusions (C6: pre_charge_limited) and optional carry-over
    exclusion (C5: carryover_flagged)."""
    u = ev[ev["usable"]].copy()
    n_pre_cl = int(u["pre_charge_limited"].fillna(False).sum()) if "pre_charge_limited" in u else 0
    n_carry = int(u["carryover_flagged"].fillna(False).sum()) if "carryover_flagged" in u else 0
    if exclude_pre_charge_limited and "pre_charge_limited" in u:
        u = u[~u["pre_charge_limited"].fillna(False)]
    if exclude_carryover and "carryover_flagged" in u:
        u = u[~u["carryover_flagged"].fillna(False)]
    if "prev_duty_pct" in u:
        u["prev_duty_pct"] = u["prev_duty_pct"].fillna(0.0)
    else:
        u["prev_duty_pct"] = 0.0
    req = ["drop_C", "duty_pct", "t_pre", "G", "tod_h", "prev_duty_pct"]
    u = u.dropna(subset=[c for c in req if c in u.columns]).copy()
    arms = sorted(u["duty_pct"].unique())
    if ref_arm not in arms or len(arms) < 2:
        return {"arms": pd.DataFrame(), "covariates": {}, "residual_sd_C": np.nan, "r2": np.nan,
                "df": 0, "n_used": len(u), "n_excluded_pre_charge_limited": n_pre_cl,
                "n_excluded_carryover": n_carry}

    treat_arms = [a for a in arms if a != ref_arm]
    cols = [np.ones(len(u))]
    col_names = ["intercept"]
    for a in treat_arms:
        cols.append((u["duty_pct"] == a).astype(float).to_numpy())
        col_names.append(f"arm_{a:g}")
    cov_names = []
    for cname in ("t_pre", "G", "tod_h", "prev_duty_pct"):
        if cname in u.columns:
            arr = u[cname].to_numpy(dtype=float)
            if np.nanstd(arr) > 1e-12:
                cols.append(arr)
                col_names.append(cname)
                cov_names.append(cname)
    X = np.column_stack(cols)
    y = u["drop_C"].to_numpy(dtype=float)
    df = len(y) - X.shape[1]
    if df <= 0:
        return {"arms": pd.DataFrame(), "covariates": {}, "residual_sd_C": np.nan, "r2": np.nan,
                "df": df, "n_used": len(u), "n_excluded_pre_charge_limited": n_pre_cl,
                "n_excluded_carryover": n_carry}

    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    rss = float(np.sum(resid ** 2))
    tss = float(np.sum((y - y.mean()) ** 2))
    sd = float(np.sqrt(rss / df))
    r2 = 1.0 - rss / tss if tss > 0 else np.nan
    cov = (sd ** 2) * np.linalg.pinv(X.T @ X)
    se = np.sqrt(np.maximum(np.diag(cov), 0.0))
    t_crit = float(stats.t.ppf(0.975, df))

    arm_rows = [{"duty_pct": float(ref_arm), "n": int((u["duty_pct"] == ref_arm).sum()),
                 "effect_C": 0.0, "se_C": 0.0, "ci_lo_C": 0.0, "ci_hi_C": 0.0, "p_value": np.nan}]
    for idx, a in enumerate(treat_arms, start=1):
        est, s_i = float(beta[idx]), float(se[idx])
        t_stat = est / s_i if s_i > 0 else np.nan
        pval = float(2.0 * stats.t.sf(abs(t_stat), df)) if np.isfinite(t_stat) else np.nan
        arm_rows.append({
            "duty_pct": float(a), "n": int((u["duty_pct"] == a).sum()),
            "effect_C": est, "se_C": s_i,
            "ci_lo_C": est - t_crit * s_i, "ci_hi_C": est + t_crit * s_i,
            "p_value": pval,
        })
    cov_out = {name: float(beta[1 + len(treat_arms) + j]) for j, name in enumerate(cov_names)}
    return {"arms": pd.DataFrame(arm_rows), "covariates": cov_out, "residual_sd_C": sd,
            "r2": float(r2), "df": int(df), "n_used": int(len(u)),
            "n_excluded_pre_charge_limited": n_pre_cl, "n_excluded_carryover": n_carry}


def per_arm(ev):
    """Per load mode and duty: n, mean and spread of the outcomes (usable events)."""
    u = ev[ev["usable"]]
    agg = u.groupby(["load_mode", "duty_pct"]).agg(
        n=("event_id", "size"), n_done=("end", lambda s: int((s == "done").sum())),
        drop_C=("drop_C", "mean"), drop_sd=("drop_C", "std"),
        effect_C=("effect_C", "mean"), net_J=("net_J", "mean"), net_sd=("net_J", "std"),
        gain_J=("gain_J", "mean"), gain_lo_J=("gain_lo_J", "mean"), gain_hi_J=("gain_hi_J", "mean"),
        pump_J=("pump_J", "mean"), litres=("litres", "mean"))
    return agg.reset_index()


def figure(ev, path, label=SYN):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    surface, ink, ink2, dot = "#fcfcfb", "#0b0b0b", "#52514e", "#2a78d6"
    u = ev[ev["usable"]]
    duties = sorted(u["duty_pct"].dropna().unique())
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 3.8), facecolor=surface)
    rng = np.random.default_rng(0)
    for ax, col, title, unit in ((axes[0], "drop_C", "Temperature drop after the spray", "degC"),
                                 (axes[1], "net_J", "Net energy per event (gamma-based)", "J")):
        ax.set_facecolor(surface)
        for d in duties:
            y = u.loc[u["duty_pct"] == d, col].dropna()
            if y.empty:
                continue
            x = d + rng.uniform(-2.5, 2.5, len(y))
            ax.scatter(x, y, s=22, color=dot, alpha=0.55, linewidths=0, zorder=2)
            ax.errorbar(d + 6, y.mean(), yerr=y.std() if len(y) > 1 else 0, fmt="o", ms=6,
                        color=ink, capsize=3, lw=1.5, zorder=3)
        ax.axhline(0, color=ink2, lw=0.8, zorder=1)
        ax.set_xticks(duties)
        ax.set_xlabel("pump duty of the arm, % (0 = no spray)", color=ink2)
        ax.set_ylabel(unit, color=ink2)
        ax.set_title(title, color=ink, fontsize=11, loc="left")
        ax.grid(axis="y", color="#e6e5e0", lw=0.6)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.tick_params(colors=ink2)
    fig.suptitle(f"{label}: control-loop events per arm (dots: events; black: mean +/- SD)",
                 color=ink, fontsize=10, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path, dpi=150, facecolor=surface)
    plt.close(fig)
    return path


def report(ev, arms, events, label=SYN):
    skipped = events[events["event_id"] == ""]
    lines = [f"# Control-loop analysis - {label}", "",
             f"{len(ev)} events ({int(ev['usable'].sum())} with data in both windows), "
             f"{len(skipped)} skipped alarms "
             f"({', '.join(f'{k} {v}' for k, v in skipped['skip'].value_counts().items()) or 'none'}).",
             f"Windows: PRE {PRE_S} s before the trigger, POST {POST_S[0]}-{POST_S[1]} s after it; "
             f"energy over {GAIN_S // 60} min. Arm 0 = the counterfactual. Ends: "
             + ", ".join(f"{k} {v}" for k, v in ev["end"].value_counts().items()) + ".", "",
             "| load mode | duty % | n | done | drop degC (mean +/- SD) | vs arm 0 degC | "
             "computed gain J (gamma) | computed gamma range J | pump J | computed net J (mean +/- SD) | litres |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda v, d=2: "" if pd.isna(v) else f"{v:.{d}f}"
    for _, a in arms.iterrows():
        lines.append(f"| {a['load_mode']} | {a['duty_pct']:.0f} | {a['n']} | {a['n_done']} | "
                     f"{f(a['drop_C'])} +/- {f(a['drop_sd'])} | {f(a['effect_C'])} | "
                     f"{f(a['gain_J'], 0)} | {f(a['gain_lo_J'], 0)}..{f(a['gain_hi_J'], 0)} | "
                     f"{f(a['pump_J'], 0)} | {f(a['net_J'], 0)} +/- "
                     f"{f(a['net_sd'], 0)} | {f(a['litres'], 3)} |")
    anc = ancova(ev)
    if not anc["arms"].empty:
        lines += ["", f"## ANCOVA (adjusted for pre-alarm T, G, time of day, previous arm; "
                  f"n={anc['n_used']}, excluded pre-alarm charge-limited={anc['n_excluded_pre_charge_limited']}, "
                  f"residual SD={anc['residual_sd_C']:.2f} degC, R2={anc['r2']:.3f})", "",
                  "| duty % | n | adjusted effect vs arm 0, degC | SE | 95 % CI | p |",
                  "|---|---|---|---|---|---|"]
        for _, r in anc["arms"].iterrows():
            lines.append(f"| {r['duty_pct']:.0f} | {int(r['n'])} | {f(r['effect_C'])} | "
                         f"{f(r['se_C'])} | {f(r['ci_lo_C'])}..{f(r['ci_hi_C'])} | {f(r['p_value'], 4)} |")
    methods = sorted(set(ev["net_method"]) - {""})
    lines += ["", "Net energy method (COMPUTED, never measured): " + "; ".join(methods) + " (central), range "
              f"{config.GAMMA_LIT_RANGE[0] * 100:+.2f} to {config.GAMMA_LIT_RANGE[1] * 100:+.2f} "
              "%/degC; P_ref = 100 W x G / 1000 [EST]." if methods else "",
              "Every number above is " + ("SIMULATION (control/sim.py), not a measurement."
                                         if label == SYN else "from the rig's files.")]
    return "\n".join(lines) + "\n"


def run(folder, out=None, label=SYN):
    out = pathlib.Path(out or OUT)
    out.mkdir(parents=True, exist_ok=True)
    rows = ingest.read_logger(folder)
    events = read_events(folder)
    if (events["event_id"] == "").all():
        raise SystemExit(f"no control event has started yet ({len(events)} skipped alarms in ctrl_events.csv)")
    ev = per_event(rows, events)
    if not ev["usable"].any():
        raise SystemExit(f"none of the {len(ev)} control events has rows before and after it in the day files")
    arms = per_arm(ev)
    ev.drop(columns=["t0"]).to_csv(out / "per_event.csv", index=False)
    arms.to_csv(out / "per_arm.csv", index=False)
    figure(ev, out / "per_arm.png", label)
    text = report(ev, arms, events, label)
    (out / "per_arm.md").write_text(text)
    return ev, arms, text


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", nargs="?", help="logger files + ctrl_events.csv (default: the simulation)")
    ap.add_argument("--real", action="store_true", help="the files come from the rig")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    folder = a.folder
    if folder is None:
        from control import sim
        folder = sim.run().write()
    label = "REAL DATA" if a.real else SYN
    _, _, text = run(folder, a.out, label)
    print(text)


if __name__ == "__main__":
    main()
