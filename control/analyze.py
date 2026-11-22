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
                arm-0 course of the same load mode:
                  load_mode controller (C): gamma-based. The charge controller does not
                    hold the MPP, so logged power cannot show the temperature effect:
                    gain = |gamma| * P_ref(G) * cooling(t) dt, P_ref = P_NOM_W * G / 1000
                    [EST: the 100 W listing], gamma = config.GAMMA_LIT (-0.40 %/degC, assumed)
                    with the sensitivity range config.GAMMA_LIT_RANGE in gain_lo_J / gain_hi_J.
                  load_mode resistor (R): measured power. At a fixed resistor P is not
                    proportional to G, so the irradiance is taken out with an exponent fitted
                    on the same files: log P = a + b log G + c T on the rows outside events
                    (G >= 300 W/m2). P_n(t) = P(t) (G(t0) / G(t))^b is the power at the
                    trigger's irradiance; its course against its PRE mean, minus the mean
                    arm-0 course, integrated. gain_lo_J / gain_hi_J: the gamma method (range)
                    as a cross-check.
                cooling(t) = (T0 course - this event's course), both relative to their PRE mean.
  pump_J        from the events file (pump_Wh x 3600, the pump INA226)
  net_J         gain_J - pump_J
  litres        from the events file (empty while FLOW_PULSES_PER_L is not measured)

    python -m control.analyze                  the simulation (control/sim.py), SYNTHETIC
    python -m control.analyze <folder> --real  real files (labels drop "SYNTHETIC")
"""
import argparse
import pathlib

import numpy as np
import pandas as pd

import config
from analysis import ingest
from data.schema import BACK_SENSORS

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
    path = pathlib.Path(folder) / "ctrl_events.csv"
    e = pd.read_csv(path, dtype=str, keep_default_na=False)
    e["t0"] = pd.to_datetime(e["date"] + " " + e["time"], utc=True)
    for c in ("duty_pct", "score", "G", "bat_V", "sprayed_s", "litres", "pump_Wh"):
        e[c] = pd.to_numeric(e[c], errors="coerce")
    return e


def _courses(rows, t0, gain_s=GAIN_S):
    """Rows from t0 - PRE_S to t0 + gain_s, indexed by seconds from t0 (10 s steps)."""
    lo, hi = t0 - pd.Timedelta(seconds=PRE_S), t0 + pd.Timedelta(seconds=gain_s)
    w = rows[(rows["t_utc"] >= lo) & (rows["t_utc"] <= hi)]
    if w.empty:
        return None
    s = ((w["t_utc"] - t0).dt.total_seconds() / 10).round().astype(int) * 10
    out = pd.DataFrame({"T": w[BACK_SENSORS].mean(axis=1).to_numpy(),
                        "G": w["irradiance"].to_numpy(),
                        "P": w["power"].to_numpy()}, index=s.to_numpy())
    return out[~out.index.duplicated()]


def irradiance_exponent(rows):
    """b of log P = a + b log G + c T, fitted on rows outside events with G >= 300 W/m2 (the
    module at the fixed resistor). NaN if fewer than 100 such rows."""
    r = rows[rows["event_id"].isna() & (rows["irradiance"] >= 300) & (rows["power"] > 0)]
    if len(r) < 100:
        return np.nan
    x = np.column_stack([np.ones(len(r)), np.log(r["irradiance"]), r[BACK_SENSORS].mean(axis=1)])
    coef, *_ = np.linalg.lstsq(x, np.log(r["power"].to_numpy()), rcond=None)
    return float(coef[1])


def per_event(rows, events, gamma=config.GAMMA_LIT, gamma_range=config.GAMMA_LIT_RANGE):
    """One line per started event (skipped alarms are counted, not analysed)."""
    ev = events[events["event_id"] != ""].copy()
    b = {m: irradiance_exponent(rows[rows["load_mode"] == m]) for m in ev["load_mode"].unique()}
    grid = np.arange(0, GAIN_S + 1, 10)
    recs, courses = [], {}
    for _, e in ev.iterrows():
        c = _courses(rows, e["t0"])
        pre = None if c is None else c.loc[c.index < 0]
        post = None if c is None else c.loc[(c.index >= POST_S[0]) & (c.index <= POST_S[1])]
        if c is None or pre.empty or post.empty:
            recs.append(dict(event_id=int(e["event_id"]), usable=False))
            continue
        bx = b.get(e["load_mode"], np.nan)
        g0 = pre["G"].iloc[-1]
        pn = c["P"] * (g0 / c["G"]) ** (bx if bx == bx else 1.0)
        t_pre, pn_pre = pre["T"].mean(), pn[c.index < 0].mean()
        c = c.reindex(grid)
        courses[int(e["event_id"])] = pd.DataFrame({
            "dT": c["T"] - t_pre, "G": c["G"], "dPn": pn.reindex(grid) - pn_pre})
        recs.append(dict(event_id=int(e["event_id"]), usable=True, t_pre=t_pre,
                         drop_C=t_pre - post["T"].mean()))
    out = ev.assign(event_id=ev["event_id"].astype(int)).merge(pd.DataFrame(recs), on="event_id")
    out["pump_J"] = out["pump_Wh"].fillna(0.0) * 3600
    for col in ("effect_C", "gain_J", "gain_lo_J", "gain_hi_J", "net_J"):
        out[col] = np.nan
    out["net_method"] = ""
    for mode, g in out[out["usable"]].groupby("load_mode"):
        ctrl_ids = g.loc[g["duty_pct"] == 0, "event_id"]
        if len(ctrl_ids) < MIN_CONTROLS:
            continue
        out.loc[g.index, "effect_C"] = g["drop_C"] - g.loc[g["duty_pct"] == 0, "drop_C"].mean()
        dT0 = pd.concat([courses[i]["dT"] for i in ctrl_ids], axis=1).mean(axis=1)
        dP0 = pd.concat([courses[i]["dPn"] for i in ctrl_ids], axis=1).mean(axis=1)
        for k, e in g.iterrows():
            c = courses[e["event_id"]]
            cooling = (dT0 - c["dT"]).fillna(0.0)
            p_ref = P_NOM_W * c["G"].fillna(0.0) / 1000
            gam = {name: abs(x) * (p_ref * cooling).sum() * 10
                   for name, x in (("c", gamma), ("lo", gamma_range[0]), ("hi", gamma_range[1]))}
            if mode == "resistor":
                gain = (c["dPn"] - dP0).fillna(0.0).sum() * 10
                method = f"measured power (R; irradiance exponent b = {b[mode]:.2f} fitted)"
            else:
                gain = gam["c"]
                method = f"gamma {gamma * 100:+.2f} %/degC (C)"
            out.loc[k, ["gain_J", "gain_lo_J", "gain_hi_J", "net_J", "net_method"]] = [
                gain, gam["lo"], gam["hi"], gain - e["pump_J"], method]
    return out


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
    methods = sorted(set(u["net_method"]) - {""})
    how = "measured power" if methods and all("(R" in m for m in methods) else \
        "gamma" if methods and all("(C)" in m for m in methods) else "by load mode"
    for ax, col, title, unit in ((axes[0], "drop_C", "Temperature drop after the spray", "degC"),
                                 (axes[1], "net_J", f"Net energy per event ({how})", "J")):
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
             "gain J | gain by gamma J (range) | pump J | net J (mean +/- SD) | litres |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda v, d=2: "" if pd.isna(v) else f"{v:.{d}f}"
    for _, a in arms.iterrows():
        lines.append(f"| {a['load_mode']} | {a['duty_pct']:.0f} | {a['n']} | {a['n_done']} | "
                     f"{f(a['drop_C'])} +/- {f(a['drop_sd'])} | {f(a['effect_C'])} | "
                     f"{f(a['gain_J'], 0)} | {f(a['gain_lo_J'], 0)}..{f(a['gain_hi_J'], 0)} | "
                     f"{f(a['pump_J'], 0)} | {f(a['net_J'], 0)} +/- "
                     f"{f(a['net_sd'], 0)} | {f(a['litres'], 3)} |")
    methods = sorted(set(ev["net_method"]) - {""})
    lines += ["", "Net energy method: " + "; ".join(methods) + "." if methods else "",
              "Every number above is " + ("SIMULATION (control/sim.py), not a measurement."
                                         if label == SYN else "from the rig's files.")]
    return "\n".join(lines) + "\n"


def run(folder, out=None, label=SYN):
    out = pathlib.Path(out or OUT)
    out.mkdir(parents=True, exist_ok=True)
    rows = ingest.read_logger(folder)
    events = read_events(folder)
    ev = per_event(rows, events)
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
