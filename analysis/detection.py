"""Train, tune and test the detectors of the paper on one ingested data set.

  (a) Threshold        rise over 10 min >= theta_a, no irradiance gate
  (b) CUSUM            on the temperature increment (detect/cusum_inc.py)
  (d) Irradiance step  relative rise of irradiance over 2 min >= x: the one-line rule a
                       reviewer would try first. It never looks at temperature.
  (c) NASIM-GBT        hybrid, no wind (detect/gbt.py); positives = first 10 min of every spike

Split: chronological, whole local days (config.PAPER_SPLIT). Every setting is chosen on
the validation days only (best event F1, ties -> fewer false alarms per day); the test
days are scored once. The array versions of the alarm rules below are the same logic as
the streaming classes that the C code mirrors (tests/test_analysis.py checks equality).

Two reviewer checks on top (docs/paper/12 sec. 3, R2 and R3):
  * `curves`: every setting of every detector scored on validation and test days, i.e.
    delay and recall against false alarms per day;
  * `matched`: per false-alarm budget (config.MATCH_FA_PER_DAY) each detector gets the
    setting with the shortest median delay among those that stay within the budget AND
    still find config.MATCH_MIN_RECALL of the spikes ON THE VALIDATION DAYS; that
    setting is then scored on the test days. So no detector buys its lead with alarms.
"""
import itertools

import numpy as np
import pandas as pd

import config
from analysis import events as ev_mod
from analysis import metrics
from data.schema import BACK_SENSORS
from detect import gbt
from detect.baselines import irradiance_step_alarms, short_slope_alarms
from detect.features import N2, N10, feature_names

SILENCE_N = gbt.SILENCE_N
THR_GRID = [round(x, 1) for x in np.arange(1.0, 4.01, 0.1)]
KAPPA_GRID = [0.005, 0.01, 0.02, 0.03, 0.05, 0.08]
H_GRID = [0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0]
DG_DT_GRID = [30.0, 50.0, 75.0, 100.0, 150.0, 200.0, 250.0, 300.0, 400.0, 500.0]
SLOPE_GRID = [round(x, 2) for x in np.arange(0.25, 2.01, 0.05)]
P_GRID = [round(x, 2) for x in np.arange(0.05, 0.96, 0.05)] + [0.97, 0.98, 0.99, 0.995]
NAMES = feature_names(False, True)
STEP = "Irradiance step"
DG_DT = "Irradiance step (dG/dt)"
SLOPE = "Short-window slope"
SWEPT = ["Threshold (tuned)", "CUSUM", STEP, DG_DT, SLOPE, "NASIM-GBT"]  # detectors with a setting
DIFF_KEYS = ("F1", "delay_median_min", "FA_per_day", "recall",
             "delay_median_min_irradiance", "delay_median_min_non_irradiance",
             "delay_median_min_mixed")


def split_days(dates, fractions=config.PAPER_SPLIT):
    dates = sorted(dates)
    n_tr = int(round(fractions[0] * len(dates)))
    n_va = int(round(fractions[1] * len(dates)))
    return {"train": dates[:n_tr], "val": dates[n_tr:n_tr + n_va], "test": dates[n_tr + n_va:]}


def filtered_temperature(frame):
    """Causal 3-sample median of the mean back-sheet temperature, restarted per segment."""
    t = frame[BACK_SENSORS].mean(axis=1)
    out = t.groupby(frame["segment"]).transform(lambda s: s.rolling(3).median())
    return out.to_numpy()


def alarm_rule(score, thr, seg, persist=1):
    """Alarm when score >= thr for `persist` samples in a row, then 10 min of silence."""
    out = np.zeros(len(score), dtype=bool)
    quiet = run = 0
    for i in range(len(score)):
        if i == 0 or seg[i] != seg[i - 1]:
            quiet = run = 0
        if quiet > 0:
            quiet -= 1
        if score[i] != score[i]:
            run = 0
            continue
        run = run + 1 if score[i] >= thr else 0
        if quiet == 0 and run >= persist:
            out[i], quiet, run = True, SILENCE_N, 0
    return out


def cusum_inc_alarms(t, seg, kappa, h):
    """Array form of detect.cusum_inc.CusumIncDetector."""
    out = np.zeros(len(t), dtype=bool)
    prev, S, n, quiet = None, 0.0, 0, 0
    for i in range(len(t)):
        if i == 0 or seg[i] != seg[i - 1]:
            prev, S, n, quiet = None, 0.0, 0, 0
        if t[i] != t[i]:
            continue
        if prev is None:
            prev = t[i]
            continue
        S = max(0.0, S + (t[i] - prev) - kappa)
        prev = t[i]
        n += 1
        if quiet > 0:
            quiet -= 1
        if n >= N10 and quiet == 0 and S >= h:
            out[i], S, quiet = True, 0.0, SILENCE_N
    return out


def training_events(events, excluded):
    """Event table for detect.gbt.sample_targets: valid spikes are positives; everything
    else that is not plain background is neutral."""
    e = events[["start", "end", "class"]].copy()
    e.loc[~events["valid"], "class"] = "minor"
    if excluded is not None and len(excluded):
        x = pd.DataFrame({"start": excluded["start"].dt.strftime(ev_mod.FMT),
                          "end": excluded["end"].dt.strftime(ev_mod.FMT), "class": "excluded"})
        e = pd.concat([e, x], ignore_index=True)
    return e


class Scorer:
    """Scores alarm arrays on one part (validation or test) of the frame."""

    def __init__(self, frame, events, excluded, dates):
        self.mask = frame["date"].isin(dates).to_numpy()
        self.ts = frame.loc[self.mask, "t_local"].to_numpy()
        self.temp = ev_mod.smooth(frame.loc[self.mask, BACK_SENSORS].mean(axis=1).to_numpy())
        self.events = events[events["date_local"].isin(dates)].reset_index(drop=True)
        self.excluded, self.dates = excluded, sorted(dates)
        self.obs_h = metrics.observation_hours(self.ts, excluded)   # valid hours per day

    def __call__(self, alarms):
        m, fa, neutral = metrics.score(self.ts, alarms[self.mask], self.events,
                                       self.excluded, self.temp)
        table = metrics.per_day(m, fa, self.dates, self.obs_h)
        return {**metrics.summarise(table, m), "alarms_neutral": neutral}, table, m


def _best(scored):
    """scored: [(setting, alarms, validation summary, test summary)]. The entry with the
    best validation F1, then the fewest validation false alarms (first one on a tie)."""
    best = None
    for item in scored:
        key = (item[2]["F1"], -item[2]["FA_per_day"])
        if best is None or key > best[0]:
            best = (key, item)
    return best[1]


def _matched(scored, budget, cause=None):
    """The entry with the shortest validation median delay (equivalently longest lead) among
    those with validation false alarms per day <= budget and validation recall >= MATCH_MIN_RECALL
    (overall when cause is None, or per-cause recall_{cause} when cause is set); None if no
    setting qualifies. Ties -> higher recall, then fewer false alarms."""
    rec_key = "recall" if cause is None else f"recall_{cause}"
    dly_key = "delay_median_min" if cause is None else f"delay_median_min_{cause}"
    best = None
    for item in scored:
        v = item[2]
        if not (v["FA_per_day"] <= budget + 1e-12
                and np.isfinite(v[rec_key]) and v[rec_key] >= config.MATCH_MIN_RECALL
                and np.isfinite(v[dly_key])):
            continue
        key = (-v[dly_key], v[rec_key], -v["FA_per_day"])
        if best is None or key > best[0]:
            best = (key, item)
    return None if best is None else best[1]


def lead_vs_fa_curves_by_cause(curves, causes=metrics.CAUSES, min_recall=config.MATCH_MIN_RECALL,
                               part="test"):
    """Pareto frontier of longest lead time (min before 3 degC crossing) achievable at or
    below each false-alarm rate, split by cause and detector, subject to per-cause recall
    >= min_recall."""
    out = []
    fa_col = f"{part}_FA_per_day"
    for cause in causes:
        lead_col = f"{part}_lead_median_min_{cause}"
        dly_col = f"{part}_delay_median_min_{cause}"
        rec_col = f"{part}_recall_{cause}"
        if lead_col not in curves.columns or rec_col not in curves.columns:
            continue
        for det, g in curves.groupby("detector", sort=False):
            c = g[(g[rec_col] >= min_recall) & g[lead_col].notna() & g[fa_col].notna()]
            if c.empty:
                continue
            c = c.sort_values([fa_col, lead_col], ascending=[True, False])
            best = None
            for _, r in c.iterrows():
                v = float(r[lead_col])
                if best is None or v > best:
                    best = v
                    out.append({
                        "cause": cause, "detector": det, "setting": r["setting"],
                        "FA_per_day": float(r[fa_col]), "lead_median_min": v,
                        "delay_median_min": float(r[dly_col]), "recall": float(r[rec_col]),
                    })
    cols = ["cause", "detector", "setting", "FA_per_day", "lead_median_min",
            "delay_median_min", "recall"]
    return pd.DataFrame(out, columns=cols)


def run(frame, events, excluded=None, seed=0, n_boot=2000, log=print):
    """Returns a dict: results (one row per detector, test days), tuned settings, alarms,
    per-detector (day table, matches) for the test days, the trained model and the split."""
    parts = split_days(frame["date"].unique())
    seg = frame["segment"].to_numpy()
    val = Scorer(frame, events, excluded, parts["val"])
    test = Scorer(frame, events, excluded, parts["test"])

    log("features ...")
    X = gbt.build_features(frame, use_wind=False, hybrid=True)
    rise = X[:, NAMES.index("rise_10m")]
    t_f = filtered_temperature(frame)
    g_arr = frame["irradiance"].to_numpy(dtype=float)

    # Every setting is run once on the whole frame and scored on the validation and the
    # test days. Detector state restarts with each segment and a segment never spans two
    # days, so the alarms on one part do not depend on the other parts.
    def sweep(candidates):
        return [(s, al, val(al)[0], test(al)[0]) for s, al in candidates]

    alarms, tuned, scored = {}, {}, {}
    alarms["Threshold (fixed 3.0)"] = alarm_rule(rise, config.SPIKE_THETA_C, seg)
    scored["Threshold (tuned)"] = sweep((x, alarm_rule(rise, x, seg)) for x in THR_GRID)
    thr, alarms["Threshold (tuned)"] = _best(scored["Threshold (tuned)"])[:2]
    tuned["threshold_rise_C"] = thr

    log("CUSUM grid ...")
    scored["CUSUM"] = sweep(((k, hh), cusum_inc_alarms(t_f, seg, k, hh))
                            for k, hh in itertools.product(KAPPA_GRID, H_GRID))
    (kappa, h), alarms["CUSUM"] = _best(scored["CUSUM"])[:2]
    tuned["cusum_kappa_C_per_sample"], tuned["cusum_h_C"] = kappa, h

    g_step = X[:, NAMES.index("g_change_2m")]
    scored[STEP] = sweep((x, alarm_rule(g_step, x, seg)) for x in config.G_STEP_GRID)
    tuned["irradiance_step_rel"], alarms[STEP] = _best(scored[STEP])[:2]

    scored[DG_DT] = sweep((x, irradiance_step_alarms(g_arr, seg, x, window_n=N2))
                          for x in DG_DT_GRID)
    tuned["irradiance_step_dg_dt_wm2"], alarms[DG_DT] = _best(scored[DG_DT])[:2]

    scored[SLOPE] = sweep((x, short_slope_alarms(t_f, seg, x, window_n=N2))
                          for x in SLOPE_GRID)
    tuned["short_slope_2m_C"], alarms[SLOPE] = _best(scored[SLOPE])[:2]

    log("NASIM-GBT training ...")
    train_mask = frame["date"].isin(parts["train"]).to_numpy()
    y, use = gbt.sample_targets(frame[train_mask], training_events(
        events[events["date_local"].isin(parts["train"])], excluded))
    model = gbt.train(X[train_mask], y, use, seed, names=NAMES,
                      weighting=config.GBT_CLASS_WEIGHT)
    ok = ~np.isnan(X).any(axis=1)
    p = np.full(len(frame), np.nan)
    p[ok] = model.booster_.predict(X[ok])
    scored["NASIM-GBT"] = sweep((x, alarm_rule(p, x, seg, config.GBT_PERSIST)) for x in P_GRID)
    p_thr, alarms["NASIM-GBT"] = _best(scored["NASIM-GBT"])[:2]
    tuned["nasim_p_threshold"] = p_thr

    rows, detail = [], {}
    for name, al in alarms.items():
        s, table, m = test(al)
        ci = metrics.bootstrap(table, m, n=n_boot, seed=seed)
        rows.append({"detector": name, **s,
                     **{f"{k}_lo": v[0] for k, v in ci.items()},
                     **{f"{k}_hi": v[1] for k, v in ci.items()}})
        detail[name] = (table, m)
        log(f"  {name:32s} F1={s['F1']:.2f}  FA/day={s['FA_per_day']:.2f}  "
            f"delay={s['delay_median_min']:.1f} min")
    diffs = {b: metrics.bootstrap_difference(detail["NASIM-GBT"], detail[b], DIFF_KEYS,
                                             n=n_boot, seed=seed)
             for b in ("Threshold (tuned)", "CUSUM", STEP, DG_DT, SLOPE)}

    keep = (["FA_per_day", "recall", "F1", "FP", "delay_median_min", "lead_median_min",
             "remaining_median"]
            + [f"{m}_{c}" for c in metrics.CAUSES
               for m in ("delay_median_min", "lead_median_min", "recall")])
    curves = pd.DataFrame([{"detector": name, "setting": str(s), "tuned_F1": al is alarms[name],
                            **{f"val_{k}": v[k] for k in keep}, **{f"test_{k}": t[k] for k in keep}}
                           for name in SWEPT for s, al, v, t in scored[name]])
    log("matched false-alarm rates ...")
    rows_m = []
    for budget in config.MATCH_FA_PER_DAY:
        picks = {name: _matched(scored[name], budget) for name in SWEPT}
        ref = None if picks["NASIM-GBT"] is None else test(picks["NASIM-GBT"][1])[1:]
        for name in SWEPT:
            row = {"budget_FA_per_day": budget, "detector": name}
            if picks[name] is not None:
                s, al, v, t = picks[name]
                row.update({"setting": str(s), "val_FA_per_day": v["FA_per_day"],
                            "val_recall": v["recall"], **{f"test_{k}": t[k] for k in keep},
                            "test_spikes": t["spikes"],
                            **{f"test_n_{c}": t[f"n_{c}"] for c in metrics.CAUSES}})
                if ref is not None and name != "NASIM-GBT":
                    diff = metrics.bootstrap_difference(ref, test(al)[1:],
                                                        ("delay_median_min", "recall"),
                                                        n=n_boot, seed=seed)
                    for key, short in (("delay_median_min", "delay"), ("recall", "recall")):
                        d = diff[key]
                        row.update({f"nasim_minus_{short}": d[0], f"nasim_minus_{short}_lo": d[1],
                                    f"nasim_minus_{short}_hi": d[2]})
            rows_m.append(row)

    rows_mc = []
    for budget in config.MATCH_FA_PER_DAY:
        for cause in metrics.CAUSES:
            dly_k, lead_k, rec_k = (f"delay_median_min_{cause}", f"lead_median_min_{cause}",
                                    f"recall_{cause}")
            picks_c = {name: _matched(scored[name], budget, cause=cause) for name in SWEPT}
            ref_c = None if picks_c["NASIM-GBT"] is None else test(picks_c["NASIM-GBT"][1])[1:]
            for name in SWEPT:
                row = {"budget_FA_per_day": budget, "cause": cause, "detector": name,
                       "setting": np.nan, "val_FA_per_day": np.nan, "val_recall": np.nan,
                       "test_FA_per_day": np.nan, "test_n": np.nan, "test_recall": np.nan,
                       "test_delay_median_min": np.nan, "test_lead_median_min": np.nan,
                       "test_lead_median_min_lo": np.nan, "test_lead_median_min_hi": np.nan,
                       "test_delay_median_min_lo": np.nan, "test_delay_median_min_hi": np.nan}
                if picks_c[name] is not None:
                    s, al, v, t = picks_c[name]
                    t_tbl, t_m = test(al)[1:]
                    ci = metrics.bootstrap(t_tbl, t_m, keys=(lead_k, dly_k), n=n_boot, seed=seed)
                    row.update({
                        "setting": str(s), "val_FA_per_day": v["FA_per_day"],
                        "val_recall": v[rec_k], "test_FA_per_day": t["FA_per_day"],
                        "test_n": t[f"n_{cause}"], "test_recall": t[rec_k],
                        "test_delay_median_min": t[dly_k], "test_lead_median_min": t[lead_k],
                        "test_lead_median_min_lo": ci[lead_k][0],
                        "test_lead_median_min_hi": ci[lead_k][1],
                        "test_delay_median_min_lo": ci[dly_k][0],
                        "test_delay_median_min_hi": ci[dly_k][1],
                    })
                    if ref_c is not None and name != "NASIM-GBT":
                        diff = metrics.bootstrap_difference(ref_c, (t_tbl, t_m), (lead_k, dly_k),
                                                            n=n_boot, seed=seed)
                        for key, short in ((lead_k, "lead"), (dly_k, "delay")):
                            d = diff[key]
                            row.update({f"nasim_minus_{short}": d[0],
                                        f"nasim_minus_{short}_lo": d[1],
                                        f"nasim_minus_{short}_hi": d[2]})
                rows_mc.append(row)

    counts = {k: int(((events["class"] == "spike") & events["valid"]
                      & events["date_local"].isin(v)).sum()) for k, v in parts.items()}
    return {"results": pd.DataFrame(rows), "tuned": tuned, "alarms": alarms, "detail": detail,
            "differences": diffs, "curves": curves, "matched": pd.DataFrame(rows_m),
            "matched_by_cause": pd.DataFrame(rows_mc),
            "model": model, "p": p, "X": X, "parts": parts,
            "spikes_per_part": counts}
