"""Step 2: fair DL baselines vs NASIM-GBT (docs/DL_READINESS_PREREG.md §1-§6, H2.1, H2.2).

  python -m dl.baselines [--only jeddah|sandia]

Jeddah villa 1 and Sandia at 5 min. fit / tune / report folds of prereg §1; the report folds
are VALIDATION ONLY; the Jeddah and Sandia TEST days are dropped before anything is computed.
Results: docs/dl_readiness/step2/<dataset>.json and results.md.
"""
import argparse
import itertools
import json
import math
import pathlib
import time

import lightgbm as lgb
import numpy as np
import pandas as pd

import config
from analysis import dl_models, jeddah_after
from analysis import jeddah_transfer as jt
from analysis.sandia_real_train import H_GRID_DENSE, P_GRID_DENSE, predict_proba_booster
from analysis.sandia_transfer import split_chronological_halves
from dl import ingest

DOCS = pathlib.Path("docs/dl_readiness/step2")
L = 6                         # 30-min window at 5 min
N_TRIALS = 8
DL_SEEDS = (0, 1, 2)
SIZE_KB_ESP32 = 64.0          # [EST] prereg §5.6
NASIM, GRU, CNN, GRUW = "NASIM-GBT", "GRU", "1D-CNN", "GRU+wind"
SPACES = {   # prereg §4: (default, {name: values})
    NASIM: ({"trees": 50, "depth": 4, "leaves": 15, "lr": 0.1, "min_child": 50},
            {"trees": [50, 100, 200], "depth": [3, 4], "leaves": [7, 15], "lr": [0.05, 0.1, 0.2],
             "min_child": [20, 50, 100]}),
    GRU: ({"hidden": 32, "head": 32, "lr": 2e-3, "wd": 1e-4},
          {"hidden": [16, 32, 64], "head": [16, 32], "lr": [1e-3, 2e-3, 5e-3], "wd": [1e-4, 1e-3]}),
    CNN: ({"channels": (24, 24, 24), "dilations": (1, 1, 1), "lr": 2e-3, "wd": 1e-4},
          {"channels": [(16, 16, 16), (24, 24, 24), (32, 32, 32)], "dilations": [(1, 1, 1), (1, 2, 4)],
           "lr": [1e-3, 2e-3, 5e-3], "wd": [1e-4, 1e-3]}),
}
SPACES[GRUW] = SPACES[GRU]


# --- data ----------------------------------------------------------------------------------

def jeddah():
    df = pd.read_parquet("out/dl_readiness/jeddah_v1.parquet")     # python -m dl.ingest (contract §6)
    frame, events = ingest.label_5min(df)
    tr = jt.days_between(frame["date"], jt.TRAIN)
    cut = int(0.8 * len(tr))
    return frame, events, df.attrs["site"], tr[:cut], tr[cut:], jt.days_between(frame["date"], jt.VAL)


def sandia():
    frame, site, parts = jeddah_after.sandia_frame()
    pool = parts["val"]                                             # train-and-tune half
    n_fit = int(jeddah_after.SANDIA_FIT_SHARE * len(pool))
    fit_days, report = pool[:n_fit], pool[n_fit:]
    cut = int(0.8 * len(fit_days))
    return frame, jt.label(frame, site), site, fit_days[:cut], fit_days[cut:], report


def prepare(loader):
    """Rows of fit + tune + report days only (TEST never enters), targets, features, windows."""
    frame, events, site, fit, tune, report = loader()
    days = set(fit) | set(tune) | set(report)
    frame = frame[frame["date"].isin(days)].reset_index(drop=True)
    events = events[events["date_local"].isin(days)].reset_index(drop=True)
    y, use = jt.targets(frame, events)
    seg = frame["segment"].to_numpy()
    u = jt.fit_u(frame, frame["date"].isin(fit).to_numpy())
    X = jt.features(frame, u, site)
    ok = np.isfinite(X).all(axis=1)
    raw = frame[["Tm", "Ta", "G"]].to_numpy(dtype=float)
    wind = frame[["wind"]].to_numpy(dtype=float)
    ok_w = ok & np.isfinite(wind[:, 0])
    rows = {k: frame["date"].isin(v).to_numpy() for k, v in (("fit", fit), ("tune", tune), ("report", report))}
    return {"frame": frame, "events": events, "site": site, "y": y, "use": use, "seg": seg, "u": u,
            "X": X, "ok": ok, "W": windows(np.hstack([X, raw]), ok, seg),
            "W_wind": windows(np.hstack([X, raw, wind]), ok_w, seg), "ok_wind": ok_w,
            "days": {"fit": fit, "tune": tune, "report": report}, "rows": rows}


def windows(feats, ok, seg, n=L):
    """Causal windows (N, n, C) ending at each row. Steps before the first valid row of the
    segment repeat that first valid row (edge padding), so a window is defined wherever the
    current row is valid - the same rows NASIM can alarm on. Invalid rows are NaN."""
    idx = np.arange(len(feats))
    first = pd.Series(np.where(ok, idx, len(feats))).groupby(seg).transform("min").to_numpy()
    take = np.maximum(idx[:, None] - np.arange(n - 1, -1, -1)[None, :], first[:, None])
    w = feats[np.minimum(take, len(feats) - 1)].astype(np.float32)
    w[~ok] = np.nan
    return w


# --- one trial -----------------------------------------------------------------------------

def gbt_fit(d, prm):
    fit, tune = d["rows"]["fit"] & d["use"] & d["ok"], d["rows"]["tune"] & d["use"] & d["ok"]
    y = d["y"]
    n_pos = int(y[fit].sum())
    clf = lgb.LGBMClassifier(n_estimators=prm["trees"], max_depth=prm["depth"], num_leaves=prm["leaves"],
                             learning_rate=prm["lr"], min_child_samples=prm["min_child"],
                             scale_pos_weight=math.sqrt((fit.sum() - n_pos) / max(n_pos, 1)),
                             random_state=0, deterministic=True, force_row_wise=True, n_jobs=1, verbose=-1)
    clf.fit(d["X"][fit], y[fit], eval_X=(d["X"][tune],), eval_y=(y[tune],),
            callbacks=[lgb.early_stopping(20, verbose=False)])
    b = clf.booster_
    t = b.trees_to_dataframe()
    n_int = int(t["split_feature"].notna().sum())
    size = (3 * n_int + (len(t) - n_int)) * 4 / 1024
    return predict_proba_booster(b, d["X"]), {"size_kb": size, "trees": int(b.num_trees()),
                                              "best_iteration": int(clf.best_iteration_ or b.num_trees())}


def dl_fit(d, kind, prm, seed):
    W, ok = (d["W_wind"], d["ok_wind"]) if kind == GRUW else (d["W"], d["ok"])
    fit, tune = d["rows"]["fit"] & d["use"] & ok, d["rows"]["tune"] & d["use"] & ok
    mean, std = dl_models.fit_scaler(W, fit)
    Xs = np.nan_to_num(dl_models.apply_scaler(W, mean, std))
    c = W.shape[2]
    if kind == CNN:
        net = dl_models.CausalConv1DNet(in_ch=c, channels=prm["channels"], dilations=prm["dilations"],
                                        kernel_size=3, head_dim=32, seed=seed)
    else:
        net = dl_models.CausalGRUNet(in_ch=c, hidden_dim=prm["hidden"], head_dim=prm["head"], seed=seed)
    info = dl_models.train_network(net, Xs[fit], d["y"][fit], Xs[tune], d["y"][tune], weighting="sqrt",
                                   epochs=60, batch_size=512, lr=prm["lr"], weight_decay=prm["wd"],
                                   patience=8, seed=seed)
    p = np.where(ok, net.predict_proba(Xs), np.nan)
    return p, {"size_kb": net.weight_bytes_f32() / 1024, "n_params": net.n_params(),
               "best_epoch": info["best_epoch"], "train_s": round(info["train_seconds"], 1)}


def operating_point(d, p, days):
    return jt.tune(d["frame"], d["events"], days, lambda s: jt.score_alarms(p, s, d["seg"]), P_GRID_DENSE)


def key(stats, met):
    """Ranking of a tuned trial: meets the budget, then the jt.pick order."""
    lull = stats["recall_non_irradiance"]
    return (met, stats["recall"], lull if lull == lull else -1.0, -stats["FA_per_day"])


def trial_settings(kind):
    default, space = SPACES[kind]
    grid = [dict(zip(space, v)) for v in itertools.product(*space.values())]
    others = [g for g in grid if g != default]
    pick = np.random.default_rng(0).choice(len(others), N_TRIALS - 1, replace=False)
    return [default] + [others[i] for i in sorted(pick)]


def search(d, kind):
    """8 trials (seed 0), then the best setting with every seed. Returns (record, {seed: p})."""
    trials = []
    for prm in trial_settings(kind):
        p, info = gbt_fit(d, prm) if kind == NASIM else dl_fit(d, kind, prm, 0)
        thr, st, met = operating_point(d, p, d["days"]["tune"])
        trials.append({"settings": prm, "thr": thr, "tune": st, "met": met, **info, "_p": p})
        print(kind, prm, "tune recall %.3f FA/day %.3f" % (st["recall"], st["FA_per_day"]), flush=True)
    best = max(trials, key=lambda t: key(t["tune"], t["met"]))
    preds = {0: (best["_p"], best["thr"], best)}
    if kind != NASIM:
        for s in DL_SEEDS[1:]:
            p, info = dl_fit(d, kind, best["settings"], s)
            thr, st, met = operating_point(d, p, d["days"]["tune"])
            preds[s] = (p, thr, {"thr": thr, "tune": st, "met": met, **info})
    rec = {"trials": [{k: v for k, v in t.items() if k != "_p"} for t in trials],
           "best": {k: v for k, v in best.items() if k != "_p"},
           "seeds": {s: {k: v for k, v in r.items() if k not in ("_p", "settings", "trials")}
                     for s, (_, _, r) in preds.items()}}
    return rec, {s: (p, thr) for s, (p, thr, _) in preds.items()}


# --- report fold -----------------------------------------------------------------------------

def delays(m, events):
    """Median minutes from the rise start to the first alarm, detected events only."""
    det = m[m["detected"]].merge(events[["t_on", "start"]], on="t_on", how="left")
    x = (det["t_alarm"] - det["start"]).dt.total_seconds() / 60.0
    return float(x.median()) if len(x) else float("nan")


def mean_diff(scored, a, b, n=jt.N_BOOT, seed=jt.BOOT_SEED):
    """Day-block bootstrap of mean(models a) - mean(models b) on the same resampled days
    (the same draws as jt.bootstrap). Returns metric -> [bootstrap mean, lo, hi] (pre-registered)
    and "observed" -> {metric: difference on the scored days themselves} (D4)."""
    arr = {k: jt._arrays(*scored[k]) for k in (*a, *b)}
    n_days = len(scored[b[0]][0])
    cols = ("recall", "recall_non_irradiance", "FA_per_day")
    diff = lambda st: {c: np.mean([st[k][c] for k in a]) - np.mean([st[k][c] for k in b]) for c in cols}
    rng, out = np.random.default_rng(seed), []
    for _ in range(n):
        w = np.bincount(rng.integers(0, n_days, n_days), minlength=n_days).astype(float)
        out.append(diff({k: jt._stats(v, w) for k, v in arr.items()}))
    x = pd.DataFrame(out)
    res = {c: [float(x[c].mean()), float(x[c].quantile(0.025)), float(x[c].quantile(0.975))] for c in x}
    obs = diff({k: jt._stats(v, np.ones(n_days)) for k, v in arr.items()})
    res["observed"] = {c: float(v) for c, v in obs.items()}
    return res


def run(name, loader):
    t0 = time.time()
    d = prepare(loader)
    days, seg = d["days"], d["seg"]
    tm = d["frame"]["Tm"].to_numpy(dtype=float)
    grid = [(k, h) for h in H_GRID_DENSE for k in jt.KAPPA_GRID]
    (kap, h), cu_tune, cu_met = jt.tune(d["frame"], d["events"], days["tune"],
                                        lambda s: jt.cusum_alarms(tm, seg, *s), grid)
    alarms = {"Threshold (3 degC / 10 min)": jt.score_alarms(d["X"][:, 2], config.SPIKE_THETA_C - 1e-9, seg),
              "CUSUM": jt.cusum_alarms(tm, seg, kap, h)}
    out = {"dataset": name, "prereg_commit": "466a18f", "u": d["u"],
           "days": {k: [len(v), v[0], v[-1]] for k, v in days.items()},
           "cusum": {"kappa": kap, "h": h, "tune": cu_tune, "met": cu_met}, "models": {}, "sizes": {}}
    for kind in (NASIM, GRU, CNN, GRUW):
        rec, preds = search(d, kind)
        out["models"][kind] = rec
        out["sizes"][kind] = rec["best"]["size_kb"]
        for s, (p, thr) in preds.items():
            alarms[kind if kind == NASIM else f"{kind} s{s}"] = jt.score_alarms(p, thr, seg)
    # H2.1: the better DL model by its best tune-fold trial, chosen before the report fold
    better = max((GRU, CNN), key=lambda k: key(out["models"][k]["best"]["tune"], out["models"][k]["best"]["met"]))
    out["better_dl_by_tune"] = better

    scored = {k: jt.score(d["frame"], a, d["events"], days["report"]) for k, a in alarms.items()}
    out["report_validation_only"] = {k: {**jt.summarise(*v), "delay_from_start_min": delays(v[1], d["events"])}
                                     for k, v in scored.items()}
    out["report_ci"], _ = jt.bootstrap(scored)
    seeds = lambda k: [f"{k} s{s}" for s in DL_SEEDS]
    out["paired"] = {f"{k} (mean of 3 seeds) - NASIM-GBT": mean_diff(scored, seeds(k), [NASIM])
                     for k in (GRU, CNN, GRUW)}
    out["paired"]["GRU+wind - GRU (seed means)"] = mean_diff(scored, seeds(GRUW), seeds(GRU))
    out["minutes"] = round((time.time() - t0) / 60, 1)
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / f"{name}.json").write_text(json.dumps(out, indent=1, default=str))
    return out


# --- markdown ------------------------------------------------------------------------------

def pct(x):
    return "—" if x != x else f"{100 * x:.1f} %"


def table(out):
    r, ci, models = out["report_validation_only"], out["report_ci"], out["models"]
    rows = ["| Detector | Recall, all (95 % CI) | Wind-lull recall | FA/day | Delay from rise start, median | Size | ESP32 (≤ 64 KB) |",
            "|---|---|---|---|---|---|---|"]
    for k, s in r.items():
        base = k.split(" s")[0]
        size = out["sizes"].get(base)
        lo, hi = ci[k]["recall"]
        rows.append(f"| {k} | {pct(s['recall'])} ({pct(lo)}–{pct(hi)}) | {pct(s['recall_non_irradiance'])} | "
                    f"{s['FA_per_day']:.3f} | {s['delay_from_start_min']:.0f} min | "
                    + (f"{size:.1f} KB | {'fits' if size <= SIZE_KB_ESP32 else 'too large'} |" if size else "— | — |"))
    for kind in (GRU, CNN, GRUW):
        m = [r[f"{kind} s{s}"] for s in DL_SEEDS]
        rows.append(f"| **{kind}, mean of 3 seeds** | {pct(np.mean([x['recall'] for x in m]))} | "
                    f"{pct(np.mean([x['recall_non_irradiance'] for x in m]))} | "
                    f"{np.mean([x['FA_per_day'] for x in m]):.3f} | | | |")
    obs = any("observed" in v for v in out["paired"].values())   # D4 runs only
    rows += ["", "| Paired difference (report fold, day-block bootstrap) | Recall, all | Wind-lull recall | FA/day |"
             + (" Recall, all: observed (D4) |" if obs else ""), "|---|---|---|---|" + ("---|" if obs else "")]
    for k, v in out["paired"].items():
        f = lambda c, pp=True: (f"{100 * v[c][0]:+.1f} pp ({100 * v[c][1]:+.1f} to {100 * v[c][2]:+.1f})" if pp
                                else f"{v[c][0]:+.3f} ({v[c][1]:+.3f} to {v[c][2]:+.3f})")
        rows.append(f"| {k} | {f('recall')} | {f('recall_non_irradiance')} | {f('FA_per_day', False)} |"
                    + (f" {100 * v['observed']['recall']:+.1f} pp |" if obs else ""))
    rows += ["", "| Model | Selected setting (best of 8 tune-fold trials) | Tune recall | Tune FA/day |", "|---|---|---|---|"]
    for k, m in models.items():
        b = m["best"]
        rows.append(f"| {k} | {b['settings']} | {pct(b['tune']['recall'])} | {b['tune']['FA_per_day']:.3f} |")
    return "\n".join(rows)


def write_md(outs):
    lines = ["# Step 2 — fair DL baselines (VALIDATION ONLY)", "",
             "Pre-registration: `docs/DL_READINESS_PREREG.md` (commit `466a18f`). Report folds are",
             "validation-only numbers; no TEST day was loaded. Generated by `python -m dl.baselines`.", ""]
    for o in outs:
        dd = o["days"]
        lines += [f"## {o['dataset']}", "",
                  f"fit {dd['fit'][0]} days ({dd['fit'][1]} … {dd['fit'][2]}), tune {dd['tune'][0]} days, "
                  f"report {dd['report'][0]} days ({dd['report'][1]} … {dd['report'][2]}). "
                  f"Better DL model by tune fold (H2.1): **{o['better_dl_by_tune']}**. "
                  f"CUSUM κ = {o['cusum']['kappa']}, h = {o['cusum']['h']}. Run time {o['minutes']} min.", "",
                  table(o), ""]
    (DOCS / "results.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    global DOCS
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["jeddah", "sandia"])
    ap.add_argument("--out", default=str(DOCS), help="output folder (D4 re-run: docs/dl_readiness/step2_D4)")
    a = ap.parse_args(argv)
    DOCS = pathlib.Path(a.out)
    names = [a.only] if a.only else ["jeddah", "sandia"]
    for n in names:
        run(n, {"jeddah": jeddah, "sandia": sandia}[n])
    write_md([json.loads((DOCS / f"{n}.json").read_text()) for n in ("jeddah", "sandia")
              if (DOCS / f"{n}.json").exists()])


if __name__ == "__main__":
    main()
