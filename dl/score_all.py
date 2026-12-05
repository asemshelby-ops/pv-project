"""Step 4: score a new data set with every detector under the pre-registered rules
(docs/DL_READINESS_PREREG.md §1, §2, §4, §6 H4; D1 labelling at 1 min).

  python -m dl.score_all --data out/dl_readiness/<name>.parquet      # from python -m dl.ingest
         [--split folds.json] [--labels labels.csv] [--unlock-test [--force]]

Folds (prereg D3): complete days, chronological, 50 % fit, 15 % tune (selection), 15 % validation
(the locked report), 20 % TEST.
`--split` gives explicit date ranges {"fit": [first, last], "tune": .., "val": .., "test": ..}
(used to reproduce Steps 2-3). TEST is locked unless --unlock-test: then the working tree must be
clean, and the commit and time are written to out/dl_readiness/<dataset>/TEST_EVALUATED.json,
which blocks a second unlock unless --force (a reported deviation).
Output: out/dl_readiness/<dataset>/<run time>/results.md, results.json, fig_scores.png.
"""
import argparse
import datetime
import json
import pathlib
import subprocess
import time

import numpy as np
import pandas as pd

import config
from analysis import jeddah_transfer as jt
from analysis.sandia_real_train import H_GRID_DENSE, KAPPA_GRID_DENSE, P_GRID_DENSE
from analysis.sandia_transfer import cusum_inc_alarms_1min
from data.schema import BACK_SENSORS
from dl import baselines as b
from dl import diagnostics as dg
from dl import ingest

OUT = pathlib.Path("out/dl_readiness")
RULE, RULE_RT, CUSUM = "Threshold rule (10 min, 3.0 °C)", "Threshold rule re-tuned (D2 method)", "CUSUM"
NASIM, NASIM_REF = "NASIM-GBT", "NASIM-GBT default settings (reference)"
EXTRA = (RULE_RT, NASIM_REF)          # not pre-registered for Step 4: shown, never used for H4
CIRCULARITY = ("Label source = the temperature-rise rule. The threshold rule is (close to) a copy of the "
               "label definition (5 min: the same 3 °C / 10 min rise; 1 min: endpoint rise vs rise above "
               "the 10-min minimum), so its recall is partly by construction.")
END_DEFAULT = pd.Timedelta(minutes=30)   # [ASSUMPTION] event window when --labels gives no end


# --- folds and the TEST lock ---------------------------------------------------------------

def default_split(df):
    """prereg D3: complete days, chronological, 50 / 15 / 15 / 20 %."""
    days = ingest.complete_days(df)
    a, b_, c = (int(f * len(days)) for f in (0.5, 0.65, 0.8))
    return {"fit": days[:a], "tune": days[a:b_], "val": days[b_:c], "test": days[c:]}


def split_from_file(path, days):
    """Date ranges -> the days with data inside each; folds must be disjoint and in time order."""
    rng = json.loads(pathlib.Path(path).read_text())
    folds = {k: [d for d in days if v[0] <= d <= v[1]] for k, v in rng.items()}
    order = [folds[k] for k in ("fit", "tune", "val", "test") if folds.get(k)]
    if any(x[-1] >= y[0] for x, y in zip(order, order[1:])):
        raise SystemExit(f"{path}: folds overlap or are not in time order")
    return folds


def scored_folds(folds, unlock):
    """Folds that get numbers: tune (the selection fold), val if given, TEST only when unlocked."""
    return [k for k in ("tune", "val", "test") if folds.get(k) and (k != "test" or unlock)]


def _git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout


def unlock_test(dataset_dir, run_dir, force, git=_git):
    if git("status", "--porcelain").strip():
        raise SystemExit("refusing --unlock-test: the working tree is not clean; commit first")
    marker = dataset_dir / "TEST_EVALUATED.json"
    if marker.exists() and not force:
        raise SystemExit(f"{marker} exists: TEST was already scored once (prereg §1); "
                         "--force re-runs it and must be reported as a deviation")
    rec = {"commit": git("rev-parse", "HEAD").strip(), "forced_rerun": marker.exists(),
           "time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "run_dir": str(run_dir)}
    dataset_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(rec, indent=1))          # written before scoring: the unlock is on record
    return rec


# --- labels --------------------------------------------------------------------------------

def external_events(path, tz):
    """--labels CSV: `start` (required), `end` (optional, default start + 30 min); local time or
    with an offset, read like the data (dl.ingest.parse_time). Every row is a valid spike."""
    raw = pd.read_csv(path)
    if "start" not in raw:
        raise SystemExit(f"{path}: needs a 'start' column")
    start = pd.Series(ingest.parse_time(raw["start"], tz)[0])
    end = pd.Series(ingest.parse_time(raw["end"], tz)[0]) if "end" in raw else start + END_DEFAULT
    ev = pd.DataFrame({"start": start, "t_on": start, "t_theta": start, "t_pk": end, "end": end,
                       "date_local": start.dt.strftime("%Y-%m-%d"), "valid": True, "class": "spike",
                       "cause": "external", "origin": "external", "size_C": np.nan})
    ev = ev.dropna(subset=["start"]).sort_values("start").reset_index(drop=True)
    if (ev["end"] <= ev["start"]).any():
        raise SystemExit(f"{path}: every 'end' must be after its 'start'")
    ev.insert(0, "event_id", np.arange(1, len(ev) + 1))
    return ev


# --- data -> detector frame (the Step 2 path at 5 min, the D1 path at 1 min) ----------------

def frame_1min(df):
    """Internal rows -> the Sandia layout the 1-min tools read (T1 = Tm, other sensors empty,
    so their mean is Tm); daytime rows, a new segment after a gap > 90 s or at a new day."""
    f = df.dropna(subset=["Tm", "Ta", "G"]).reset_index(drop=True)
    hms = f["t_local"].dt.strftime("%H:%M:%S")
    f = f[(hms >= config.DAY_START) & (hms < config.DAY_END)].reset_index(drop=True)
    out = pd.DataFrame({"t_local": f["t_local"], "date": f["t_local"].dt.strftime("%Y-%m-%d"),
                        "time": f["t_local"].dt.strftime("%H:%M:%S"), "T_ambient": f["Ta"], "irradiance": f["G"], "wind": f["wind"]})
    for c in BACK_SENSORS:
        out[c] = f["Tm"] if c == BACK_SENSORS[0] else np.nan
    step = out["t_local"].diff().dt.total_seconds()
    new = step.isna() | (step > 90.0) | (out["date"] != out["date"].shift())
    out["segment"] = (new.cumsum() - 1).to_numpy()
    return out


def detector_data(df, folds, keep, events):
    """The d dict of dl.baselines.prepare (5 min) or dl.diagnostics.prepare_1min (1 min, D1)."""
    dt, site = df.attrs["dt_s"], df.attrs["site"]
    if dt <= 60:
        if dt < 60:
            df = ingest.to_5min(df, dt, bin_s=60)
        dg.MINOR_NEGATIVE = True                                    # D1 labelling at 1 min
        return dg.prepare_1min(frame_1min(df), site, folds["fit"], folds["tune"], keep, events=events)
    frame, ev = ingest.label_5min(df)
    return b.prepare(lambda: (frame, ev if events is None else events, site, folds["fit"], folds["tune"], keep))


# --- detectors -------------------------------------------------------------------------------

def cusum_of(d, setting):
    one = d.get("res") == "1 min"
    tm = (d["frame"][BACK_SENSORS].mean(axis=1) if one else d["frame"]["Tm"]).to_numpy(dtype=float)
    return (cusum_inc_alarms_1min if one else jt.cusum_alarms)(tm, d["seg"], *setting)


def detectors(d):
    """name -> {score, thr, grid} (or {alarms} for CUSUM), sizes, and the tune-fold selections."""
    out, sel = {}, {}
    out[RULE] = {"score": dg.rise_w(d, 10), "thr": config.SPIKE_THETA_C - 1e-9, "grid": dg.THETAS - 1e-9}
    per_sample = 1.0 if d.get("res") == "1 min" else 5.0             # the Jeddah grid, degC per sample
    grid = [(round(k * per_sample, 4), h) for h in H_GRID_DENSE for k in KAPPA_GRID_DENSE]
    (k, h), st, met = jt.pick([(s, dg.point(*dg.evaluate(d, cusum_of(d, s), d["days"]["tune"]))) for s in grid])
    out[CUSUM], sel[CUSUM] = {"alarms": cusum_of(d, (k, h))}, {"kappa": k, "h": h, "tune": st, "met": met}
    for kind in (dg.THR, b.NASIM, b.GRU, b.CNN):
        best, trials = dg.retune(d, kind)
        sel[kind] = {"best": {x: v for x, v in best.items() if x != "_p"}, "trials": trials}
        if kind == dg.THR:
            out[RULE_RT] = {"score": dg.rise_w(d, best["settings"]["window"]), "thr": best["thr"],
                            "grid": dg.THETAS - 1e-9}
        elif kind == b.NASIM:
            out[NASIM] = {"score": best["_p"], "thr": best["thr"], "grid": P_GRID_DENSE,
                          "size_kb": best["tune"]["size_kb"]}
        else:
            for s in b.DL_SEEDS:
                p = best["_p"] if s == 0 else b.dl_fit(d, kind, best["settings"], s)[0]
                out[f"{kind} s{s}"] = {"score": p, "thr": best["thr"] if s == 0 else dg.tune_threshold(d, p)[0],
                                       "grid": P_GRID_DENSE, "size_kb": best["tune"]["size_kb"]}
    p, info = b.gbt_fit(d, b.SPACES[b.NASIM][0])
    out[NASIM_REF] = {"score": p, "thr": dg.tune_threshold(d, p)[0], "grid": P_GRID_DENSE, "size_kb": info["size_kb"]}
    return out, sel


# --- scoring and verdicts --------------------------------------------------------------------

def score_fold(d, dets, days):
    """Per detector on one fold: recall, FA/day, median delay (detected only), secondary matched
    recall (FA/day <= 0.10, threshold swept on this fold), and the tables for the bootstrap."""
    stats, tables = {}, {}
    for name, x in dets.items():
        alarms = x["alarms"] if "alarms" in x else dg.alarms_of(d, x["score"], x["thr"])
        ev, day = dg.evaluate(d, alarms, days)
        det = ev.loc[ev["detected"], "delay_min"]
        st = {**dg.point(ev, day), "delay_median_min_detected_only": float(det.median()) if len(det) else np.nan}
        if "grid" in x:
            st["matched_recall_fa010_secondary"] = dg.best_at(
                [(t, dg.point(*dg.evaluate(d, dg.alarms_of(d, x["score"], t), days))) for t in x["grid"]], dg.CAP)[1]["recall"]
        stats[name], tables[name] = st, (ev, day)
    return stats, tables


def verdict(a, ref, diff, fa_a, size_kb=None):
    """prereg §6 H4: a beats ref if the recall difference CI is above 0 AND a's FA/day <= 0.20 on
    the scored fold; ref beats a if the CI is below 0; otherwise no difference shown."""
    lo, hi = diff[1], diff[2]
    if lo > 0 and fa_a <= jt.BUDGET + 1e-12:
        out = f"{a} beats {ref}"
        return out + ("; better on the PC, not deployable on the ESP32" if size_kb and size_kb > b.SIZE_KB_ESP32 else "")
    if hi < 0:
        return f"{ref} beats {a}"
    return f"{a} vs {ref}: no difference shown"


def group_of(name):
    return name.rsplit(" s", 1)[0] if name.startswith((b.GRU, b.CNN)) else name


def compare(stats, tables, days, better_dl, size):
    dr = dg.draws(tables, days)
    groups = {}
    for k in dr:
        groups.setdefault(group_of(k), []).append(k)
    gd = {g: dg.mean_frame([dr[k] for k in ks]) for g, ks in groups.items()}
    fa = {g: float(np.mean([stats[k]["FA_per_day"] for k in ks])) for g, ks in groups.items()}
    rows = {}
    for g in groups:                                    # one row per pair: no mirrored duplicates
        if g not in (NASIM, RULE, RULE_RT):
            rows[f"{g} − {NASIM}"] = (g, NASIM, dg.ci(gd[g] - gd[NASIM]))
    for r in (RULE, RULE_RT):
        rows[f"{NASIM} − {r}"] = (NASIM, r, dg.ci(gd[NASIM] - gd[r]))
    out = {}
    for label, (a, ref, c) in rows.items():
        out[label] = {"recall_diff": c["recall"], "FA_diff": c["FA_per_day"], "FA_a": fa[a], "FA_ref": fa[ref],
                      "verdict": verdict(a, ref, c["recall"], fa[a], size.get(a)),
                      "primary_H4": a == better_dl, "pre_registered": a not in EXTRA and ref not in EXTRA}
    return out, {g: dg.ci(f) for g, f in gd.items()}


# --- report ---------------------------------------------------------------------------------

def write_report(run_dir, res):
    lines = [f"# dl.score_all — {res['dataset']}", "",
             f"Run {res['run']} · commit `{res['commit']}` · resolution {res['resolution']} · "
             f"label source: **{res['label_source']}**", ""]
    if res["circularity_note"]:
        lines += [f"> {res['circularity_note']}", ""]
    lines += [f"TEST: **{'UNLOCKED' if res['test_unlock'] else 'locked'}**"
              + (f" (commit {res['test_unlock']['commit']}, {res['test_unlock']['time_utc']}"
                 f"{', FORCED re-run = deviation' if res['test_unlock']['forced_rerun'] else ''})" if res["test_unlock"] else ""),
              "", "Folds (whole days, chronological): " + ", ".join(
                  f"{k} {len(v)} days ({v[0]} … {v[-1]})" for k, v in res["folds"].items() if v), ""]
    lines += ["Data contract: " + "; ".join(f"{k}: {v}" for k, v in res["quality_verdict"].items()) +
              f"; flat Tm runs ≥ 60 min: {res['flat_runs']}", ""]
    if res["underpowered"]:
        lines += ["**Underpowered:** below the provisional minimum (prereg H4).", ""]
    lines += [f"Rows marked * are not pre-registered for Step 4 (reference only). Delay = rise start → first alarm, "
              f"median over detected spikes only. Matched = secondary: best recall at FA/day ≤ 0.10 with the "
              f"threshold swept on that fold itself. The tune fold is the selection fold (optimistic). "
              f"Verdict rule as pre-registered (H4): A beats B needs the CI above 0 AND A's FA/day ≤ 0.20 on "
              f"that fold; B beats A needs only the CI below 0, so read the FA/day column too.", ""]
    for fold in res["scored"]:
        st = res["stats"][fold]
        lines += [f"## {fold} fold ({len(res['folds'][fold])} days)" + (" — selection fold" if fold == "tune" else ""), "",
                  "| Detector | Recall | FA/day | Delay, min (detected only) | Matched recall FA ≤ 0.10 (sec.) | Size KB |",
                  "|---|---|---|---|---|---|"]
        for k, s in st.items():
            sz, m = res["sizes"].get(group_of(k)), s.get("matched_recall_fa010_secondary")
            lines.append(f"| {k}{' *' if k in EXTRA else ''} | {100 * s['recall']:.1f} % | {s['FA_per_day']:.3f} | "
                         f"{'—' if s['delay_median_min_detected_only'] != s['delay_median_min_detected_only'] else f"{s['delay_median_min_detected_only']:.1f}"} | {'—' if m is None else f'{100 * m:.1f} %'} | "
                         f"{'—' if sz is None else f'{sz:.1f}'} |")
        lines += ["", "| Comparison A − B (DL = mean of 3 seeds) | Recall difference (95 % CI) | FA/day A / B | Verdict (prereg H4 rule) |",
                  "|---|---|---|---|"]
        for k, v in res["comparisons"][fold].items():
            r = v["recall_diff"]
            tag = " **(H4 primary)**" if v["primary_H4"] and fold == "test" else ""
            lines.append(f"| {k}{'' if v['pre_registered'] else ' *'}{tag} | {100 * r[0]:+.1f} pp "
                         f"({100 * r[1]:+.1f} to {100 * r[2]:+.1f}) | {v['FA_a']:.3f} / {v['FA_ref']:.3f} | {v['verdict']} |")
        lines.append("")
    lines += [f"Better DL model by tune fold (H4): **{res['better_dl']}**. "
              "H4 is decided on the TEST fold only; folds other than TEST are descriptive.", ""]
    (run_dir / "results.md").write_text("\n".join(lines), encoding="utf-8")


def figure(run_dir, res):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    folds = res["scored"]
    names = list(res["stats"][folds[0]])
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.5))
    w = 0.8 / len(folds)
    for i, f in enumerate(folds):
        x = np.arange(len(names)) + i * w
        ax[0].bar(x, [res["stats"][f][n]["recall"] for n in names], w, label=f)
        ax[1].bar(x, [res["stats"][f][n]["FA_per_day"] for n in names], w, label=f)
    ax[1].axhline(jt.BUDGET, color="red", ls=":", label="budget 0.20")
    for a, yl in zip(ax, ("Recall, all spikes", "False alarms per day")):
        a.set_xticks(np.arange(len(names)) + 0.4 - w / 2, names, rotation=60, ha="right", fontsize=7)
        a.set_ylabel(yl)
        a.legend(fontsize=8)
    fig.suptitle(f"{res['dataset']} — tune vs scored folds (FA drift across seasons)")
    fig.tight_layout()
    fig.savefig(run_dir / "fig_scores.png", dpi=150)


def run(data, split=None, labels=None, unlock=False, force=False):
    t0 = time.time()
    data = pathlib.Path(data)
    df = pd.read_parquet(data)
    q = ingest.quality(df)
    days = sorted(df["t_local"].dt.strftime("%Y-%m-%d").unique())
    folds = split_from_file(split, days) if split else default_split(df)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dataset_dir = OUT / data.stem
    run_dir = dataset_dir / stamp
    rec = unlock_test(dataset_dir, run_dir, force) if unlock else None
    scored = scored_folds(folds, unlock)
    keep = sorted(set().union(*(folds[k] for k in scored if k != "tune")))
    events = external_events(labels, df.attrs["site"]["tz_hours"]) if labels else None
    d = detector_data(df, folds, keep, events)
    dets, sel = detectors(d)
    better = max((b.GRU, b.CNN), key=lambda k: b.key(sel[k]["best"]["tune"], sel[k]["best"]["met"]))
    sizes = {g: x.get("size_kb") for g, x in ((group_of(n), x) for n, x in dets.items())}
    res = {"dataset": data.stem, "run": stamp, "commit": _git("rev-parse", "--short", "HEAD").strip(),
           "resolution": "1 min" if d.get("res") == "1 min" else "5 min",
           "label_source": f"external file {labels}" if labels else "temperature-rise rule (prereg §2, D1 at 1 min)",
           "circularity_note": None if labels else CIRCULARITY, "test_unlock": rec,
           "folds": folds, "scored": scored, "quality_verdict": q["verdict"], "flat_runs": q["flat_Tm_runs_ge_60min"],
           "underpowered": any(v.startswith("WARNING") for v in q["verdict"].values()),
           "selected": sel, "better_dl": better, "sizes": sizes, "stats": {}, "comparisons": {}, "ci": {}}
    for fold in scored:
        stats, tables = score_fold(d, dets, folds[fold])
        res["comparisons"][fold], res["ci"][fold] = compare(stats, tables, folds[fold], better, sizes)
        res["stats"][fold] = stats
        print(fold, {k: round(v["recall"], 3) for k, v in stats.items()}, flush=True)
    res["minutes"] = round((time.time() - t0) / 60, 1)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(res, indent=1, default=str))
    write_report(run_dir, res)
    figure(run_dir, res)
    print(f"wrote {run_dir}")
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True, help="parquet written by python -m dl.ingest")
    ap.add_argument("--split", help="JSON of date ranges per fold (default: prereg D3 50/15/15/20 %% of complete days)")
    ap.add_argument("--labels", help="CSV of spike starts (and ends) not derived from the temperature rule")
    ap.add_argument("--unlock-test", action="store_true", help="score TEST once (clean tree, recorded)")
    ap.add_argument("--force", action="store_true", help="with --unlock-test: re-run TEST (a deviation)")
    a = ap.parse_args(argv)
    if a.force and not a.unlock_test:
        raise SystemExit("--force only goes with --unlock-test")
    run(a.data, a.split, a.labels, a.unlock_test, a.force)


if __name__ == "__main__":
    main()
