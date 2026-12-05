"""Step 3 diagnostics, VALIDATION FOLDS ONLY (docs/DL_READINESS_PREREG.md §6 3a/3b and §6a).

  python -m dl.diagnostics resolution   # 3a: Sandia 1 min vs 5 min  x  all vs 14 fit days
  python -m dl.diagnostics curve        # 3b: Jeddah learning curve + figure

Settings are the Step 2 selections (docs/dl_readiness/step2/<dataset>.json), never re-tuned.
TEST days are never loaded (b.prepare keeps fit + tune + report days only).
"""
import argparse
import json
import pathlib
import time

import numpy as np
import pandas as pd

import config
from analysis import detection, sandia_ingest, sandia_spikes, sandia_transfer
from analysis import jeddah_transfer as jt
from analysis.sandia_learning_curve import fast_alarm_rule_1min
from analysis.sandia_real_train import P_GRID_DENSE
from data.schema import BACK_SENSORS
from detect import gbt
from dl import baselines as b

DOCS = pathlib.Path("docs/dl_readiness/step3")
SUB_SEEDS = (100, 101, 102)
SIZES = (7, 14, 30, 60, 90, 180)
CAP = 0.10                                   # secondary matched-FA level (§6a.3)
THETAS = np.round(np.arange(2.0, 5.001, 0.1), 1)
THR = "Threshold rule"
RISE_1M = sandia_transfer.NAMES.index("rise_10m")
# D2 (prereg §6b): the rule's own 8-trial space, sampled like every other model
b.SPACES[THR] = ({"window": 10, "theta": 3.0}, {"window": [5, 10, 15, 20], "theta": [2.0, 2.5, 3.0, 3.5, 4.0]})


def step2_settings(name):
    o = json.loads((b.DOCS / f"{name}.json").read_text())
    return {k: o["models"][k]["best"]["settings"] for k in (b.NASIM, b.GRU)}


# --- the 1-min arm (§6a.4): existing Sandia tools, same dict layout as b.prepare ----------------

MINOR_NEGATIVE = False   # deviation D1 (prereg §8): minor rises are ordinary negatives in training


def prepare_1min(frame, site, fit, tune, report, events=None):
    days = set(fit) | set(tune) | set(report)
    frame = frame[frame["date"].isin(days)].reset_index(drop=True)
    frame.attrs["site"] = site
    events = sandia_spikes.label_1min(frame, site) if events is None else events
    scored = events[events["class"] == "spike"].reset_index(drop=True)   # parity: minor rises not neutral
    y, use = gbt.sample_targets(frame, detection.training_events(scored if MINOR_NEGATIVE else events, None))
    X, _ = sandia_transfer.build_features_1min(frame, site=site)
    ok = np.isfinite(X).all(axis=1)
    seg = frame["segment"].to_numpy()
    raw = np.c_[frame[BACK_SENSORS].mean(axis=1), frame["T_ambient"], frame["irradiance"]]
    rows = {k: frame["date"].isin(v).to_numpy() for k, v in (("fit", fit), ("tune", tune), ("report", report))}
    return {"res": "1 min", "frame": frame, "events": scored, "seg": seg, "y": y, "use": use, "X": X,
            "ok": ok, "W": b.windows(np.hstack([X, raw]), ok, seg, n=30), "rows": rows,
            "days": {"fit": fit, "tune": tune, "report": report}, "_scorers": {}}


def alarms_of(d, score, thr):
    if d.get("res") == "1 min":
        return fast_alarm_rule_1min(score, thr, d["seg"])
    return jt.score_alarms(score, thr, d["seg"])


def evaluate(d, alarms, days):
    """Common per-event table (date_local, cause, detected, delay_min, lead_min) and per-day
    table (fp, obs_h) for either resolution."""
    if d.get("res") == "1 min":
        key = tuple(days)
        if key not in d["_scorers"]:
            d["_scorers"][key] = sandia_transfer.Scorer1Min(d["frame"], d["events"], list(days))
        _, table, m = d["_scorers"][key](alarms)
        ev = m[["date_local", "cause", "detected"]].assign(
            delay_min=m["delay_s"] / 60.0, lead_min=(m["length_s"] - m["delay_s"]) / 60.0)
    else:
        table, m = jt.score(d["frame"], alarms, d["events"], days)
        start = m[["t_on"]].merge(d["events"][["t_on", "start"]], on="t_on", how="left")["start"]
        ev = m[["date_local", "cause", "detected"]].assign(
            delay_min=((m["t_alarm"] - start.to_numpy()).dt.total_seconds() / 60.0).to_numpy(),
            lead_min=m["lead_min"].to_numpy())
    return ev.reset_index(drop=True), table[["fp", "obs_h"]]


def point(ev, day):
    lull = ev["cause"] == "non_irradiance"
    return {"recall": float(ev["detected"].mean()) if len(ev) else np.nan,
            "recall_non_irradiance": float(ev.loc[lull, "detected"].mean()) if lull.any() else np.nan,
            "FA_per_day": float(day["fp"].sum() / (day["obs_h"].sum() / jt.DAY_H))}


def best_at(results, cap):
    """(setting, stats) list -> highest recall with FA/day <= cap (ties: wind-lull, fewer FA)."""
    ok = [r for r in results if r[1]["FA_per_day"] <= cap + 1e-12]
    if not ok:
        return None, {"recall": 0.0, "recall_non_irradiance": 0.0, "FA_per_day": np.nan}
    return max(ok, key=lambda r: (r[1]["recall"], np.nan_to_num(r[1]["recall_non_irradiance"], nan=-1),
                                  -r[1]["FA_per_day"]))


def tune_threshold(d, p):
    """Operating point on the tune fold (prereg §2), either resolution."""
    days = d["days"]["tune"]
    return jt.pick([(t, point(*evaluate(d, alarms_of(d, p, t), days))) for t in P_GRID_DENSE])


def run_model(d, score, thr, grid):
    """Report fold at the tune-chosen threshold, plus the secondary matched-FA point (§6a.3)."""
    days = d["days"]["report"]
    ev, day = evaluate(d, alarms_of(d, score, thr), days)
    sweep = [(t, point(*evaluate(d, alarms_of(d, score, t), days))) for t in grid]
    thr_m, st_m = best_at(sweep, CAP)
    return {"thr": thr, **point(ev, day), "matched_thr": thr_m,
            "matched_recall": st_m["recall"], "matched_FA_per_day": st_m["FA_per_day"]}, (ev, day)


def models_on(d, settings, seeds, with_threshold):
    """NASIM-GBT (deterministic, one model), GRU per seed and optionally the threshold rule."""
    out, tables = {}, {}
    p, info = b.gbt_fit(d, settings[b.NASIM])
    out[b.NASIM], tables[b.NASIM] = run_model(d, p, tune_threshold(d, p)[0], P_GRID_DENSE)
    out[b.NASIM]["size_kb"] = info["size_kb"]
    for s in seeds:
        p, info = b.dl_fit(d, b.GRU, settings[b.GRU], s)
        k = f"{b.GRU} s{s}"
        out[k], tables[k] = run_model(d, p, tune_threshold(d, p)[0], P_GRID_DENSE)
        out[k].update(size_kb=info["size_kb"], best_epoch=info["best_epoch"])
    if with_threshold:
        rise = d["X"][:, RISE_1M if d.get("res") == "1 min" else 2]
        out[THR], tables[THR] = run_model(d, rise, config.SPIKE_THETA_C - 1e-9, THETAS - 1e-9)
    return out, tables


def subsets(fit):
    return [sorted(np.random.default_rng(s).choice(fit, n, replace=False).tolist())
            for n in (14,) for s in SUB_SEEDS]


# --- bootstrap over report days -----------------------------------------------------------

def draws(tables, days, n=jt.N_BOOT, seed=jt.BOOT_SEED):
    """name -> DataFrame (row 0 = point estimate, rows 1..n = day-block resamples, the same
    resampled days for every name): recall, wind-lull recall, FA/day, median delay and lead."""
    days = sorted(days)
    pos = {x: i for i, x in enumerate(days)}
    rng = np.random.default_rng(seed)
    W = np.vstack([np.ones(len(days))] + [np.bincount(rng.integers(0, len(days), len(days)),
                                                      minlength=len(days)) for _ in range(n)])
    out = {}
    for k, (ev, day) in tables.items():
        we = W[:, ev["date_local"].map(pos).to_numpy()]
        det = ev["detected"].to_numpy()
        lull = (ev["cause"] == "non_irradiance").to_numpy()
        day = day.reindex(days)
        rows = {"recall": (we * det).sum(1) / we.sum(1),
                "recall_non_irradiance": (we * (det & lull)).sum(1) / (we * lull).sum(1),
                "FA_per_day": W @ day["fp"].to_numpy() / (W @ day["obs_h"].to_numpy() / jt.DAY_H)}
        for c in ("delay_min", "lead_min"):
            x, wx = ev.loc[det, c].to_numpy(), we[:, det].astype(int)
            rows[c] = [np.median(np.repeat(x, w)) if w.sum() else np.nan for w in wx]
        out[k] = pd.DataFrame(rows)
    return out


def ci(frame):
    return {c: [float(frame[c].iloc[0]), float(frame[c].iloc[1:].quantile(0.025)),
                float(frame[c].iloc[1:].quantile(0.975))] for c in frame}


def mean_frame(frames):
    return sum(frames) / len(frames)


# --- 3a ------------------------------------------------------------------------------------

def resolution():
    t0 = time.time()
    st = step2_settings("sandia")
    f5, e5, site5, fit, tune, report = b.sandia()
    df = sandia_ingest.read_sandia()
    f1 = sandia_ingest.detector_frame(df)
    subs = subsets(fit)
    makers = {"5 min": lambda fd: b.prepare(lambda: (f5, e5, site5, fd, tune, report)),
              "1 min": lambda fd: prepare_1min(f1, df.attrs["site"], fd, tune, report)}
    res, tabs = {}, {}
    for r, make in makers.items():
        out, t = models_on(make(fit), st, b.DL_SEEDS, with_threshold=True)
        for k, v in out.items():
            res[f"{k} | {r} | all"], tabs[f"{k} | {r} | all"] = v, t[k]
        for i, sub in enumerate(subs):
            out, t = models_on(make(sub), st, (0,), with_threshold=False)
            for k, v in out.items():
                res[f"{k} | {r} | 14d#{i}"], tabs[f"{k} | {r} | 14d#{i}"] = v, t[k]
        print(r, "done", round((time.time() - t0) / 60, 1), "min", flush=True)
    dr = draws(tabs, report)
    group = {}
    for r in makers:
        group[f"{THR} | {r}"] = [f"{THR} | {r} | all"]
        group[f"{b.NASIM} | {r} | all"] = [f"{b.NASIM} | {r} | all"]
        group[f"{b.GRU} | {r} | all"] = [f"{b.GRU} s{s} | {r} | all" for s in b.DL_SEEDS]
        for m in (b.NASIM, b.GRU):
            group[f"{m} | {r} | 14 days"] = [f"{m}{'' if m == b.NASIM else ' s0'} | {r} | 14d#{i}" for i in range(3)]
    gd = {g: mean_frame([dr[k] for k in ks]) for g, ks in group.items()}
    gsec = {g: float(np.mean([res[k]["matched_recall"] for k in ks])) for g, ks in group.items()}
    effects = {}
    for m in (b.GRU, b.NASIM):
        effects[f"{m}: resolution effect = 1 min all - 5 min all"] = ci(gd[f"{m} | 1 min | all"] - gd[f"{m} | 5 min | all"])
        effects[f"{m}: amount effect = 5 min all - 5 min 14 days"] = ci(gd[f"{m} | 5 min | all"] - gd[f"{m} | 5 min | 14 days"])
        effects[f"{m}: amount effect at 1 min = 1 min all - 1 min 14 days"] = ci(gd[f"{m} | 1 min | all"] - gd[f"{m} | 1 min | 14 days"])
    for r in makers:
        effects[f"NASIM-GBT - threshold rule, {r}"] = ci(gd[f"{b.NASIM} | {r} | all"] - gd[f"{THR} | {r}"])
        effects[f"GRU - NASIM-GBT, {r}, all days"] = ci(gd[f"{b.GRU} | {r} | all"] - gd[f"{b.NASIM} | {r} | all"])
    out = {"prereg": "466a18f + addendum 34faee8", "settings_from_step2": st, "subsets_14d": subs,
           "days": {"fit": [len(fit), fit[0], fit[-1]], "tune": [len(tune), tune[0], tune[-1]],
                    "report": [len(report), report[0], report[-1]]},
           "runs": res, "groups": {g: {**ci(f), "matched_recall_secondary": gsec[g]} for g, f in gd.items()},
           "effects": effects, "minutes": round((time.time() - t0) / 60, 1)}
    DOCS.mkdir(parents=True, exist_ok=True)
    out["deviation_D1_minor_negative"] = MINOR_NEGATIVE
    name = "resolution_D1_minor_negative.json" if MINOR_NEGATIVE else "resolution.json"
    (DOCS / name).write_text(json.dumps(out, indent=1, default=str))
    return out


# --- D2: 1-min re-tune (prereg §6b D2) ------------------------------------------------------

def rise_w(d, w):
    """T[k] - T[k - w min] within a segment, on the unsmoothed module temperature
    (1 min: back-sheet mean, = rise_10m for w = 10; 5 min: Tm, w / 5 samples)."""
    one = d.get("res") == "1 min"
    tm = (d["frame"][BACK_SENSORS].mean(axis=1) if one else d["frame"]["Tm"]).to_numpy(dtype=float)
    n = w if one else w // 5
    seg, out = d["seg"], np.full(len(tm), np.nan)
    out[n:] = np.where(seg[n:] == seg[:-n], tm[n:] - tm[:-n], np.nan)
    return out


def retune(d, kind):
    """8 trials on the tune days, ranked like b.search. Returns (best trial with its scores, all trials)."""
    trials = []
    for prm in b.trial_settings(kind):
        if kind == THR:
            p, thr = rise_w(d, prm["window"]), prm["theta"] - 1e-9
            st = point(*evaluate(d, alarms_of(d, p, thr), d["days"]["tune"]))
            met = st["FA_per_day"] <= jt.BUDGET + 1e-12
        else:
            p, info = b.gbt_fit(d, prm) if kind == b.NASIM else b.dl_fit(d, kind, prm, 0)
            thr, st, met = tune_threshold(d, p)
            st = {**st, "size_kb": info["size_kb"]}
        trials.append({"settings": prm, "thr": thr, "tune": st, "met": met, "_p": p})
        print("D2", kind, prm, "tune recall %.3f FA/day %.3f" % (st["recall"], st["FA_per_day"]), flush=True)
    best = max(trials, key=lambda t: b.key(t["tune"], t["met"]))
    return best, [{k: v for k, v in t.items() if k != "_p"} for t in trials]


def retune_1min():
    global MINOR_NEGATIVE
    MINOR_NEGATIVE = True                       # D1 labelling throughout D2
    t0 = time.time()
    st = step2_settings("sandia")
    _, _, _, fit, tune, report = b.sandia()
    df = sandia_ingest.read_sandia()
    d = prepare_1min(sandia_ingest.detector_frame(df), df.attrs["site"], fit, tune, report)
    names = {THR: "Rule fixed (10 min, 3.0)", b.NASIM: "NASIM 5-min settings"}
    out, t = models_on(d, st, b.DL_SEEDS, with_threshold=True)
    res = {names.get(k, k.replace(b.GRU, "GRU 5-min settings")): v for k, v in out.items()}
    tabs = {names.get(k, k.replace(b.GRU, "GRU 5-min settings")): v for k, v in t.items()}
    sel = {}
    for kind in (THR, b.NASIM, b.GRU):
        best, trials = retune(d, kind)
        sel[kind] = {"best": {k: v for k, v in best.items() if k != "_p"}, "trials": trials}
        if kind == THR:
            w = best["settings"]["window"]
            res["Rule re-tuned"], tabs["Rule re-tuned"] = run_model(d, rise_w(d, w), best["thr"], THETAS - 1e-9)
        elif kind == b.NASIM:
            res["NASIM re-tuned"], tabs["NASIM re-tuned"] = run_model(d, best["_p"], best["thr"], P_GRID_DENSE)
        else:
            for s in b.DL_SEEDS:
                p = best["_p"] if s == 0 else b.dl_fit(d, b.GRU, best["settings"], s)[0]
                thr = best["thr"] if s == 0 else tune_threshold(d, p)[0]
                res[f"GRU re-tuned s{s}"], tabs[f"GRU re-tuned s{s}"] = run_model(d, p, thr, P_GRID_DENSE)
    dr = draws(tabs, report)
    group = {k: [k] for k in ("Rule fixed (10 min, 3.0)", "Rule re-tuned", "NASIM 5-min settings", "NASIM re-tuned")}
    for g in ("GRU 5-min settings", "GRU re-tuned"):
        group[g] = [f"{g} s{s}" for s in b.DL_SEEDS]
    gd = {g: mean_frame([dr[k] for k in ks]) for g, ks in group.items()}
    pairs = [("NASIM re-tuned", "Rule re-tuned"), ("NASIM re-tuned", "Rule fixed (10 min, 3.0)"),
             ("NASIM 5-min settings", "Rule fixed (10 min, 3.0)"), ("NASIM re-tuned", "NASIM 5-min settings"),
             ("GRU re-tuned", "Rule re-tuned"), ("GRU re-tuned", "NASIM re-tuned")]
    effects = {f"{a} - {c}": ci(gd[a] - gd[c]) for a, c in pairs}
    lo, hi = effects["NASIM re-tuned - Rule re-tuned"]["recall"][1:]
    verdict = ("(a) the rule beats NASIM at 1 min" if hi < 0 else
               "(c) NASIM beats the rule at 1 min" if lo > 0 else "(b) no detectable difference after re-tuning")
    out = {"prereg": "D2 a3a42ac", "settings_from_step2": st, "selected": sel, "runs": res,
           "groups": {g: {**ci(f), "matched_recall_secondary": float(np.mean([res[k]["matched_recall"] for k in ks]))}
                      for g, (f, ks) in {g: (gd[g], group[g]) for g in group}.items()},
           "effects": effects, "verdict": verdict, "minutes": round((time.time() - t0) / 60, 1)}
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / "retune_D2.json").write_text(json.dumps(out, indent=1, default=str))
    print(verdict, effects["NASIM re-tuned - Rule re-tuned"]["recall"], flush=True)
    return out


# --- 3b ------------------------------------------------------------------------------------

def curve():
    t0 = time.time()
    st = step2_settings("jeddah")
    frame, events, site, fit, tune, report = b.jeddah()
    runs = []
    plan = [(n, i, sorted(np.random.default_rng(s).choice(fit, n, replace=False).tolist()))
            for n in SIZES for i, s in enumerate(SUB_SEEDS)] + [(len(fit), 0, fit)]
    for n, i, fd in plan:
        d = b.prepare(lambda: (frame, events, site, fd, tune, report))
        seeds = b.DL_SEEDS if n == len(fit) else (0,)
        out, _ = models_on(d, st, seeds, with_threshold=(n == len(fit)))
        for k, v in out.items():
            runs.append({"days": n, "subset": i, "model": k.split(" s")[0] if k.startswith(b.GRU) else k,
                         "seed": k.split(" s")[1] if k.startswith(b.GRU) else None, **v})
        print("days", n, "subset", i, {k: round(v["recall"], 3) for k, v in out.items()},
              round((time.time() - t0) / 60, 1), "min", flush=True)
    df = pd.DataFrame(runs)
    summ = (df.groupby(["model", "days"])[["recall", "recall_non_irradiance", "FA_per_day", "matched_recall"]]
            .agg(["median", "min", "max"]))
    needs = needed_days(df)
    DOCS.mkdir(parents=True, exist_ok=True)
    df.to_csv(DOCS / "learning_curve_runs.csv", index=False)
    out = {"prereg": "466a18f + addendum 34faee8", "settings_from_step2": st, "needs": needs,
           "summary": {f"{m} | {n}": {f"{a}_{s}": float(summ.loc[(m, n), (a, s)]) for a, s in summ.columns}
                       for m, n in summ.index}, "minutes": round((time.time() - t0) / 60, 1)}
    (DOCS / "learning_curve.json").write_text(json.dumps(out, indent=1, default=str))
    figure(df)
    return out


def needed_days(df):
    """§6 3b rule (and its matched-FA secondary version): smallest size at which the GRU's
    median recall is within 5 pp of NASIM-GBT's, the GRU's median FA/day <= 0.20."""
    med = df.groupby(["model", "days"])[["recall", "FA_per_day", "matched_recall"]].median()
    out = {"primary": "not reached", "secondary_matched_FA_0.10": "not reached"}
    for n in sorted(df["days"].unique()):
        g, a = med.loc[(b.GRU, n)], med.loc[(b.NASIM, n)]
        if out["primary"] == "not reached" and g["recall"] >= a["recall"] - 0.05 and g["FA_per_day"] <= jt.BUDGET:
            out["primary"] = int(n)
        if out["secondary_matched_FA_0.10"] == "not reached" and g["matched_recall"] >= a["matched_recall"] - 0.05:
            out["secondary_matched_FA_0.10"] = int(n)
    return out


def figure(df):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    for m in (b.NASIM, b.GRU):
        g = df[df["model"] == m].groupby("days")
        for a, col in zip(ax, ("recall", "FA_per_day")):
            med, lo, hi = g[col].median(), g[col].min(), g[col].max()
            a.plot(med.index, med.to_numpy(), marker="o", label=m)
            a.fill_between(med.index, lo.to_numpy(), hi.to_numpy(), alpha=0.2)
    thr = df[df["model"] == THR].iloc[0]
    ax[0].axhline(thr["recall"], color="grey", ls="--", label="Threshold rule (no training)")
    ax[1].axhline(thr["FA_per_day"], color="grey", ls="--")
    ax[1].axhline(jt.BUDGET, color="red", ls=":", label="budget 0.20")
    for a, yl in zip(ax, ("Recall, all valid spikes", "False alarms per day")):
        a.set_xscale("log")
        a.set_xlabel("Training days (Jeddah villa 1, 5 min)")
        a.set_ylabel(yl)
        a.legend(fontsize=8)
    ax[0].set_title("Report fold = validation only (92 days)")
    fig.tight_layout()
    fig.savefig(DOCS / "fig_learning_curve.png", dpi=150)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["resolution", "curve", "retune"])
    ap.add_argument("--minor-negative", action="store_true", help="deviation D1 (prereg §8), 1-min arm only")
    a = ap.parse_args(argv)
    global MINOR_NEGATIVE
    MINOR_NEGATIVE = a.minor_negative
    {"resolution": resolution, "curve": curve, "retune": retune_1min}[a.what]()


if __name__ == "__main__":
    main()
