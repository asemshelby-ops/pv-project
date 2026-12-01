"""Alarm-time spike cause classification and size/duration regression on Sandia PSEL 2020
(pre-registered in docs/PREREGISTRATION.md §9).

All 18 features are strictly causal, use ZERO wind inputs, and require ZERO extra ring
buffers beyond the 10-minute T and G rings already maintained on the ESP32 logger.
Training & tuning use ONLY `val` (`2020-02-01`–`2020-07-16`) via leak-free 5-fold blocked
whole-day OOF NASIM alarms (`p_oof >= 0.81, persist = 2`); `test` (`2020-07-17`–`2020-12-31`)
is evaluated ONCE per task using strictly frozen `val` artifacts.
"""
import json
import pathlib

import lightgbm as lgb
import numpy as np
import pandas as pd

from analysis import sandia_ingest, sandia_real_train, sandia_spikes, sandia_transfer
from data.schema import BACK_SENSORS

DEFAULT_OUT = pathlib.Path("out/cause_size_sandia")
REAL_TRAIN_VAL_DIR = sandia_real_train.DEFAULT_OUT / "val_artifacts"

# Fixed deterministic class ordering matching m2cgen multiclass output[0..2]
CAUSE_CLASSES = ("non_irradiance", "irradiance", "mixed")
CAUSE_TO_IDX = {c: i for i, c in enumerate(CAUSE_CLASSES)}

# 18 strictly causal, zero-wind, zero-extra-RAM alarm-time features (§9.2)
EXTRA_NAMES = [
    "g_now",
    "dg_2m",
    "dg_5m",
    "dg_10m",
    "g_rise_10m",
    "g_drop_10m",
    "t_excess",
    "accel_2m_5m",
]
ALL_NAMES = list(sandia_transfer.NAMES) + list(EXTRA_NAMES)
assert "wind" not in " ".join(ALL_NAMES).lower()

# Bounded ESP32-sized hyperparameter grids (§9.3)
CAUSE_N_ESTIMATORS = (15, 25)
CAUSE_CLASS_WEIGHTS = ("balanced", None)
CAUSE_MAX_DEPTH = 3
CAUSE_NUM_LEAVES = 8
CAUSE_MIN_CHILD = 20
CAUSE_LR = 0.1
TRAIN_SEED = 0


# --- 1. Strictly causal 18-feature alarm-time extractor (NO wind input) -------------------

def build_alarm_features_1min(frame, site=None):
    """Compute the 18 zero-wind causal 1-minute features computable by the ESP32 at alarm time.

    Columns 0..9 are the exact 10 `sandia_transfer.NAMES` features; columns 10..17 are the 8
    additional zero-wind features derived from the exact same 10-min T and G ring buffers.
    Returns `(X18, t_filt)`.
    """
    site = site or frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    X10, t_filt = sandia_transfer.build_features_1min(frame, site=site)
    n = len(frame)
    X18 = np.full((n, len(ALL_NAMES)), np.nan, dtype=np.float64)
    X18[:, :10] = X10

    seg = frame["segment"].to_numpy()
    ta = frame["T_ambient"].to_numpy(dtype=np.float64)
    g = frame["irradiance"].to_numpy(dtype=np.float64)
    n2, n5, n10 = sandia_transfer.N2_1M, sandia_transfer.N5_1M, sandia_transfer.N10_1M

    g_hist = []
    for i in range(n):
        if i == 0 or seg[i] != seg[i - 1]:
            g_hist.clear()
        g_hist.append(g[i])
        if len(g_hist) <= n10 or not np.isfinite(X10[i]).all():
            continue
        g0 = g_hist[-1]
        g_win = g_hist[-(n10 + 1):]
        g_max = max(g_win)
        g_min = min(g_win)
        X18[i, 10] = g0                                    # g_now
        X18[i, 11] = g0 - g_hist[-1 - n2]                  # dg_2m
        X18[i, 12] = g0 - g_hist[-1 - n5]                  # dg_5m
        X18[i, 13] = g0 - g_hist[-1 - n10]                 # dg_10m
        X18[i, 14] = g0 - g_min                            # g_rise_10m
        X18[i, 15] = g_max - g0                            # g_drop_10m
        X18[i, 16] = t_filt[i] - ta[i]                     # t_excess
        X18[i, 17] = X10[i, 0] - 0.4 * X10[i, 1]           # accel_2m_5m
    return X18, t_filt


# --- 2. Match NASIM first alarms to labelled spikes ---------------------------------------

def extract_alarm_events(frame, events, alarms, X18):
    """Extract first-alarm feature rows & ground-truth targets for every detected valid spike.

    Uses exact `analysis/metrics.py:score` matching (`start <= t_al <= end + 2 min`).
    Also returns a separate DataFrame of unmatched false-alarm feature rows for diagnostics.
    """
    ts = pd.to_datetime(frame["t_local"]).to_numpy()
    t_mean = frame[BACK_SENSORS].mean(axis=1).to_numpy(dtype=np.float64)
    al_idx = np.flatnonzero(np.asarray(alarms, dtype=bool))

    is_spike = (events["class"] == "spike") & events["valid"]
    sp = events[is_spike].reset_index(drop=True)
    other = events[~is_spike].reset_index(drop=True)

    s0 = pd.to_datetime(sp["start"]).to_numpy()
    s1 = pd.to_datetime(sp["end"]).to_numpy()
    t_th = pd.to_datetime(sp["t_theta"]).to_numpy()
    grace = np.timedelta64(2, "m")
    n0 = pd.to_datetime(other["start"]).to_numpy() if len(other) else np.array([], dtype="datetime64[ns]")
    n1 = pd.to_datetime(other["end"]).to_numpy() if len(other) else np.array([], dtype="datetime64[ns]")

    first_alarm_idx = {}
    fa_indices = []
    neutral_count = 0
    for idx in al_idx:
        t = ts[idx]
        k = np.flatnonzero((s0 <= t) & (t <= s1 + grace))
        if len(k):
            first_alarm_idx.setdefault(int(k[0]), int(idx))
        elif len(n0) and np.any((n0 <= t) & (t <= n1)):
            neutral_count += 1
        else:
            fa_indices.append(int(idx))

    i_pk_all = np.clip(np.searchsorted(ts, s1), 0, max(len(ts) - 1, 0))
    sec = np.timedelta64(1, "s")

    rows = []
    for k in sorted(first_alarm_idx):
        ia = first_alarm_idx[k]
        if not np.isfinite(X18[ia]).all():
            continue
        t_al = ts[ia]
        ipk = int(i_pk_all[k])
        rem_rise = max(0.0, float(t_mean[ipk] - t_mean[ia]))
        time_to_pk = max(0.0, float((s1[k] - t_al) / sec) / 60.0)
        delay_m = float((t_al - s0[k]) / sec) / 60.0
        lead_m = float((t_th[k] - t_al) / sec) / 60.0
        cause = str(sp.at[k, "cause"])
        rec = {
            "event_id": int(sp.at[k, "event_id"]),
            "row_idx": int(ia),
            "date_local": str(sp.at[k, "date_local"]),
            "t_alarm": pd.Timestamp(t_al).strftime("%Y-%m-%d %H:%M:%S"),
            "start": str(sp.at[k, "start"]),
            "end": str(sp.at[k, "end"]),
            "cause": cause,
            "cause_idx": CAUSE_TO_IDX[cause],
            "size_C": float(sp.at[k, "size_C"]),
            "T_alarm": float(t_mean[ia]),
            "T_peak": float(t_mean[ipk]),
            "remaining_rise_C": rem_rise,
            "time_to_peak_min": time_to_pk,
            "delay_min": delay_m,
            "lead_min": lead_m,
            "d_wind": float(sp.at[k, "d_wind"]) if "d_wind" in sp.columns else np.nan,
        }
        for fi, fname in enumerate(ALL_NAMES):
            rec[fname] = float(X18[ia, fi])
        rows.append(rec)

    fa_rows = []
    for ia in fa_indices:
        if not np.isfinite(X18[ia]).all():
            continue
        frec = {
            "row_idx": int(ia),
            "date_local": str(frame.at[ia, "date"]),
            "t_alarm": pd.Timestamp(ts[ia]).strftime("%Y-%m-%d %H:%M:%S"),
            "T_alarm": float(t_mean[ia]),
        }
        for fi, fname in enumerate(ALL_NAMES):
            frec[fname] = float(X18[ia, fi])
        fa_rows.append(frec)

    return pd.DataFrame(rows), pd.DataFrame(fa_rows), int(neutral_count)


# --- 3. Step 2: Cause classification models, baselines & metrics --------------------------

def train_cause_gbt_esp32(X, y_idx, n_estimators=25, class_weight="balanced",
                          seed=TRAIN_SEED, names=None):
    """Train small ESP32-sized 3-class LightGBM cause classifier (depth 3, <= 8 leaves)."""
    clf = lgb.LGBMClassifier(
        objective="multiclass",
        num_class=len(CAUSE_CLASSES),
        n_estimators=int(n_estimators),
        max_depth=CAUSE_MAX_DEPTH,
        num_leaves=CAUSE_NUM_LEAVES,
        learning_rate=CAUSE_LR,
        min_child_samples=CAUSE_MIN_CHILD,
        class_weight=class_weight,
        random_state=seed,
        deterministic=True,
        force_row_wise=True,
        n_jobs=1,
        verbose=-1,
    )
    clf.fit(np.asarray(X, dtype=np.float64), np.asarray(y_idx, dtype=int),
            feature_name=list(names or ALL_NAMES))
    return clf


def predict_cause_booster(booster, X):
    """Return `(pred_idx, proba_Nx3)` from a LightGBM multiclass Booster."""
    proba = np.asarray(booster.predict(np.asarray(X, dtype=np.float64)), dtype=np.float64)
    if proba.ndim == 1:
        proba = proba.reshape(-1, len(CAUSE_CLASSES))
    return np.argmax(proba, axis=1).astype(int), proba


def predict_two_threshold_rule(x, tau_lo, tau_hi):
    """2-threshold scalar cause rule: <= tau_lo -> non_irradiance (0); >= tau_hi -> irr (1); else mixed (2)."""
    x = np.asarray(x, dtype=np.float64)
    pred = np.full(len(x), CAUSE_TO_IDX["mixed"], dtype=int)
    pred[x <= tau_lo] = CAUSE_TO_IDX["non_irradiance"]
    pred[x >= tau_hi] = CAUSE_TO_IDX["irradiance"]
    return pred


def cause_metrics(y_true, y_pred):
    """Compute balanced accuracy, 3x3 confusion matrix, per-class recall/prec/F1, binary wind-lull."""
    yt = np.asarray(y_true, dtype=int)
    yp = np.asarray(y_pred, dtype=int)
    k = len(CAUSE_CLASSES)
    cm = np.zeros((k, k), dtype=np.int64)
    for t, p in zip(yt, yp):
        cm[t, p] += 1

    recalls, precs, f1s = {}, {}, {}
    valid_recs = []
    for ci, cname in enumerate(CAUSE_CLASSES):
        tp = int(cm[ci, ci])
        row_s = int(cm[ci].sum())
        col_s = int(cm[:, ci].sum())
        r = tp / row_s if row_s > 0 else np.nan
        p = tp / col_s if col_s > 0 else np.nan
        f1 = 2.0 * p * r / (p + r) if (np.isfinite(p) and np.isfinite(r) and (p + r) > 0) else 0.0
        recalls[cname] = float(r)
        precs[cname] = float(p)
        f1s[cname] = float(f1)
        if np.isfinite(r):
            valid_recs.append(r)

    bal_acc = float(np.mean(valid_recs)) if valid_recs else np.nan
    acc = float((yt == yp).mean()) if len(yt) else np.nan
    macro_f1 = float(np.mean(list(f1s.values())))

    # Binary non_irradiance (0) vs irradiance-involved (1 or 2)
    bt = (yt == 0)
    bp = (yp == 0)
    bin_acc = float((bt == bp).mean()) if len(yt) else np.nan
    bin_sens = float((bt & bp).sum() / bt.sum()) if bt.sum() else np.nan
    bin_spec = float(((~bt) & (~bp)).sum() / (~bt).sum()) if (~bt).sum() else np.nan

    out = {
        "n": int(len(yt)),
        "balanced_accuracy": bal_acc,
        "accuracy": acc,
        "macro_f1": macro_f1,
        "binary_non_irr_accuracy": bin_acc,
        "binary_non_irr_sensitivity": bin_sens,
        "binary_non_irr_specificity": bin_spec,
        "confusion_matrix": cm.tolist(),
    }
    for cname in CAUSE_CLASSES:
        out[f"recall_{cname}"] = recalls[cname]
        out[f"precision_{cname}"] = precs[cname]
        out[f"f1_{cname}"] = f1s[cname]
    return out


def fit_two_threshold_rule(x, y_idx, lo_grid, hi_grid):
    """Tune `(tau_lo, tau_hi)` strictly on `val` to maximize balanced accuracy."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y_idx, dtype=int)
    best_key = None
    best_cfg = None
    for tlo in lo_grid:
        for thi in hi_grid:
            if thi < tlo:
                continue
            yp = predict_two_threshold_rule(x, tlo, thi)
            m = cause_metrics(y, yp)
            key = (
                m["balanced_accuracy"],
                m["recall_non_irradiance"] if np.isfinite(m["recall_non_irradiance"]) else -1.0,
                m["macro_f1"],
                -(thi - tlo),
            )
            if best_key is None or key > best_key:
                best_key = key
                best_cfg = (float(tlo), float(thi), m)
    return best_cfg


def oof_cause_gbt(val_alarm_df, val_dates, n_estimators=25, class_weight="balanced",
                  n_folds=5, seed=TRAIN_SEED):
    """5-fold blocked whole-day OOF predictions for Cause-GBT on `val_alarm_df`."""
    folds = sandia_real_train.blocked_day_folds(val_dates, n_folds=n_folds)
    X = val_alarm_df[ALL_NAMES].to_numpy(dtype=np.float64)
    y = val_alarm_df["cause_idx"].to_numpy(dtype=int)
    dates = val_alarm_df["date_local"].to_numpy()

    pred_oof = np.full(len(val_alarm_df), -1, dtype=int)
    proba_oof = np.full((len(val_alarm_df), len(CAUSE_CLASSES)), np.nan, dtype=np.float64)
    for fdays in folds:
        hold = np.isin(dates, fdays)
        tr = ~hold
        if not hold.any():
            continue
        clf = train_cause_gbt_esp32(X[tr], y[tr], n_estimators=n_estimators,
                                    class_weight=class_weight, seed=seed)
        pi, pr = predict_cause_booster(clf.booster_, X[hold])
        pred_oof[hold] = pi
        proba_oof[hold] = pr
    return pred_oof, proba_oof, folds


def oof_two_threshold_rule(val_alarm_df, val_dates, col, lo_grid, hi_grid, n_folds=5):
    """5-fold blocked whole-day OOF evaluation of a 2-threshold scalar baseline."""
    folds = sandia_real_train.blocked_day_folds(val_dates, n_folds=n_folds)
    x = val_alarm_df[col].to_numpy(dtype=np.float64)
    y = val_alarm_df["cause_idx"].to_numpy(dtype=int)
    dates = val_alarm_df["date_local"].to_numpy()
    pred_oof = np.full(len(val_alarm_df), -1, dtype=int)
    for fdays in folds:
        hold = np.isin(dates, fdays)
        tr = ~hold
        if not hold.any():
            continue
        tlo, thi, _ = fit_two_threshold_rule(x[tr], y[tr], lo_grid, hi_grid)
        pred_oof[hold] = predict_two_threshold_rule(x[hold], tlo, thi)
    return pred_oof


def day_bootstrap_cause(dates_all, event_dates, y_true, y_pred, y_ref=None, n_boot=2000, seed=0):
    """Whole-day percentile bootstrap 95% CIs (and optional paired diff `pred - ref`)."""
    import warnings

    days = sorted(dates_all)
    day_to_i = {d: i for i, d in enumerate(days)}
    n_days = len(days)
    k = len(CAUSE_CLASSES)

    # Pre-aggregate per-day 3x3 confusion matrices for exact, ultra-fast resampling
    cm_day = np.zeros((n_days, k, k), dtype=np.int64)
    cm_ref = np.zeros((n_days, k, k), dtype=np.int64) if y_ref is not None else None
    for d, t, p in zip(event_dates, y_true, y_pred):
        di = day_to_i.get(d)
        if di is not None:
            cm_day[di, int(t), int(p)] += 1
    if y_ref is not None:
        for d, t, p in zip(event_dates, y_true, y_ref):
            di = day_to_i.get(d)
            if di is not None:
                cm_ref[di, int(t), int(p)] += 1

    keys = (
        "balanced_accuracy", "accuracy", "macro_f1",
        "recall_non_irradiance", "recall_irradiance", "recall_mixed",
        "binary_non_irr_accuracy",
    )

    def _from_cm(cm):
        tot = cm.sum()
        if tot == 0:
            return {kk: np.nan for kk in keys}
        rows = cm.sum(axis=1)
        cols = cm.sum(axis=0)
        tp = np.diag(cm)
        recs = np.where(rows > 0, tp / np.maximum(rows, 1), np.nan)
        precs = np.where(cols > 0, tp / np.maximum(cols, 1), np.nan)
        f1s = np.where(np.isfinite(recs) & np.isfinite(precs) & ((recs + precs) > 0),
                       2.0 * precs * recs / np.maximum(precs + recs, 1e-12), 0.0)
        bin_ok = cm[0, 0] + cm[1:, 1:].sum()
        return {
            "balanced_accuracy": float(np.nanmean(recs)),
            "accuracy": float(tp.sum() / tot),
            "macro_f1": float(np.mean(f1s)),
            "recall_non_irradiance": float(recs[0]),
            "recall_irradiance": float(recs[1]),
            "recall_mixed": float(recs[2]),
            "binary_non_irr_accuracy": float(bin_ok / tot),
        }

    rng = np.random.default_rng(seed)
    draws = {kk: np.empty(n_boot, dtype=np.float64) for kk in keys}
    diffs = {kk: np.empty(n_boot, dtype=np.float64) for kk in keys} if y_ref is not None else None
    for b in range(n_boot):
        idx = rng.integers(0, n_days, n_days)
        ma = _from_cm(cm_day[idx].sum(axis=0))
        for kk in keys:
            draws[kk][b] = ma[kk]
        if cm_ref is not None:
            mb = _from_cm(cm_ref[idx].sum(axis=0))
            for kk in keys:
                diffs[kk][b] = ma[kk] - mb[kk]

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ci = {kk: (float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5)))
              for kk, v in draws.items()}
        diff_ci = (
            {kk: (float(np.nanmean(v)), float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5)))
             for kk, v in diffs.items()}
            if diffs is not None else None
        )
    return ci, diff_ci


def build_val_oof_alarm_dataset(val_frame, val_events, site, nasim_cfg, seed=TRAIN_SEED):
    """Build leak-free `val` alarm dataset using 5-fold blocked OOF NASIM-GBT alarms."""
    X18_val, _ = build_alarm_features_1min(val_frame, site=site)
    p_oof, _ = sandia_real_train.oof_probabilities(
        val_frame, val_events, X18_val[:, :10],
        weighting=nasim_cfg["weighting"], n_folds=5, seed=seed,
    )
    seg = val_frame["segment"].to_numpy()
    val_alarms = sandia_transfer.alarm_rule_1min(
        p_oof, float(nasim_cfg["p_thr"]), seg, persist=int(nasim_cfg["persist"])
    )
    val_al_df, val_fa_df, val_neutral = extract_alarm_events(val_frame, val_events, val_alarms, X18_val)
    return val_al_df, val_fa_df, val_neutral, X18_val


def build_test_alarm_dataset(test_frame, test_events, site, nasim_model_path, nasim_cfg):
    """Build `test` alarm dataset using the single frozen Step 2 `val`-trained NASIM-GBT."""
    X18_test, _ = build_alarm_features_1min(test_frame, site=site)
    booster = lgb.Booster(model_file=str(nasim_model_path))
    p_test = sandia_real_train.predict_proba_booster(booster, X18_test[:, :10])
    seg = test_frame["segment"].to_numpy()
    test_alarms = sandia_transfer.alarm_rule_1min(
        p_test, float(nasim_cfg["p_thr"]), seg, persist=int(nasim_cfg["persist"])
    )
    test_al_df, test_fa_df, test_neutral = extract_alarm_events(test_frame, test_events, test_alarms, X18_test)
    return test_al_df, test_fa_df, test_neutral, X18_test, test_alarms


def train_cause_on_val(val_alarm_df, val_dates, out_dir=DEFAULT_OUT, seed=TRAIN_SEED, log=print):
    """Step 2a (val-only): select & fit Cause-GBT and dG/dt baseline strictly on `val`."""
    art_dir = pathlib.Path(out_dir) / "val_artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)
    y_val = val_alarm_df["cause_idx"].to_numpy(dtype=int)

    # 1. Bounded 5-fold blocked whole-day OOF CV for Cause-GBT
    variants = []
    oof_store = {}
    for n_est in CAUSE_N_ESTIMATORS:
        for cw in CAUSE_CLASS_WEIGHTS:
            pred_oof, proba_oof, folds = oof_cause_gbt(
                val_alarm_df, val_dates, n_estimators=n_est, class_weight=cw,
                n_folds=5, seed=seed,
            )
            m = cause_metrics(y_val, pred_oof)
            key = (int(n_est), "balanced" if cw == "balanced" else "none")
            oof_store[key] = (pred_oof, proba_oof)
            variants.append({
                "n_estimators": int(n_est),
                "total_trees": int(n_est) * len(CAUSE_CLASSES),
                "class_weight": key[1],
                "val_oof_balanced_accuracy": m["balanced_accuracy"],
                "val_oof_accuracy": m["accuracy"],
                "val_oof_macro_f1": m["macro_f1"],
                "val_oof_recall_non_irradiance": m["recall_non_irradiance"],
                "val_oof_recall_irradiance": m["recall_irradiance"],
                "val_oof_recall_mixed": m["recall_mixed"],
            })

    best_var = max(
        variants,
        key=lambda r: (
            r["val_oof_balanced_accuracy"],
            r["val_oof_recall_non_irradiance"],
            -r["n_estimators"],
        ),
    )
    chosen_n = int(best_var["n_estimators"])
    chosen_cw = None if best_var["class_weight"] == "none" else "balanced"
    log(f"[Step 2 / cause val-only] Selected Cause-GBT: n_estimators={chosen_n} "
        f"({chosen_n * 3} depth-3 trees), class_weight={best_var['class_weight']} "
        f"(val OOF bal_acc={best_var['val_oof_balanced_accuracy']:.3f}, "
        f"non_irr rec={best_var['val_oof_recall_non_irradiance']:.3f})")

    # Fit single final Cause-GBT on all `val` alarm events
    X_val = val_alarm_df[ALL_NAMES].to_numpy(dtype=np.float64)
    final_clf = train_cause_gbt_esp32(
        X_val, y_val, n_estimators=chosen_n, class_weight=chosen_cw, seed=seed
    )
    model_path = art_dir / "cause_gbt_sandia.txt"
    final_clf.booster_.save_model(str(model_path))

    # Feature importance
    gain = final_clf.booster_.feature_importance(importance_type="gain")
    splits = final_clf.booster_.feature_importance(importance_type="split")
    feat_imp = [
        {"feature": f, "gain": round(float(g), 2), "splits": int(s)}
        for f, g, s in zip(ALL_NAMES, gain, splits)
    ]

    # Save val OOF cause predictions (used by Step 3 for leak-free predicted-cause conformal intervals)
    best_pred_oof, best_proba_oof = oof_store[(chosen_n, best_var["class_weight"])]
    val_oof_df = val_alarm_df.copy()
    val_oof_df["cause_oof_pred_idx"] = best_pred_oof
    val_oof_df["cause_oof_pred"] = [CAUSE_CLASSES[i] for i in best_pred_oof]
    for ci, cname in enumerate(CAUSE_CLASSES):
        val_oof_df[f"cause_oof_p_{cname}"] = best_proba_oof[:, ci]
    val_oof_df.to_csv(art_dir / "val_alarm_events_with_cause_oof.csv", index=False)

    # 2. Primary baseline: 2-threshold dG/dt (`dg_2m`) rule tuned on `val`
    dg_lo_grid = np.arange(-200.0, 200.1, 10.0)
    dg_hi_grid = np.arange(-200.0, 400.1, 10.0)
    dg_tlo, dg_thi, dg_val_m = fit_two_threshold_rule(
        val_alarm_df["dg_2m"].to_numpy(), y_val, dg_lo_grid, dg_hi_grid
    )
    dg_oof_pred = oof_two_threshold_rule(val_alarm_df, val_dates, "dg_2m", dg_lo_grid, dg_hi_grid)
    dg_oof_m = cause_metrics(y_val, dg_oof_pred)

    # 3. Diagnostic baseline: 2-threshold 10-min `g_rise_10m` rule tuned on `val`
    gr_lo_grid = np.arange(0.0, 300.1, 10.0)
    gr_hi_grid = np.arange(0.0, 600.1, 10.0)
    gr_tlo, gr_thi, gr_val_m = fit_two_threshold_rule(
        val_alarm_df["g_rise_10m"].to_numpy(), y_val, gr_lo_grid, gr_hi_grid
    )
    gr_oof_pred = oof_two_threshold_rule(val_alarm_df, val_dates, "g_rise_10m", gr_lo_grid, gr_hi_grid)
    gr_oof_m = cause_metrics(y_val, gr_oof_pred)

    frozen = {
        "n_val_alarm_events": int(len(val_alarm_df)),
        "val_cause_counts": {c: int((val_alarm_df["cause"] == c).sum()) for c in CAUSE_CLASSES},
        "cause_gbt_selected": {
            "n_estimators": chosen_n,
            "total_trees": chosen_n * len(CAUSE_CLASSES),
            "class_weight": best_var["class_weight"],
            "max_depth": CAUSE_MAX_DEPTH,
            "num_leaves": CAUSE_NUM_LEAVES,
        },
        "cause_oof_variant_comparison": variants,
        "cause_feature_importance": feat_imp,
        "dg_dt_baseline": {
            "feature": "dg_2m",
            "tau_lo": dg_tlo,
            "tau_hi": dg_thi,
            "val_in_sample_balanced_accuracy": dg_val_m["balanced_accuracy"],
            "val_oof_balanced_accuracy": dg_oof_m["balanced_accuracy"],
            "val_oof_recall_non_irradiance": dg_oof_m["recall_non_irradiance"],
        },
        "g_rise_10m_diagnostic": {
            "feature": "g_rise_10m",
            "tau_lo": gr_tlo,
            "tau_hi": gr_thi,
            "val_in_sample_balanced_accuracy": gr_val_m["balanced_accuracy"],
            "val_oof_balanced_accuracy": gr_oof_m["balanced_accuracy"],
            "val_oof_recall_non_irradiance": gr_oof_m["recall_non_irradiance"],
        },
    }
    (art_dir / "frozen_cause_val.json").write_text(json.dumps(frozen, indent=2), encoding="utf-8")
    return {"model": final_clf, "model_path": model_path, "frozen": frozen, "val_oof_df": val_oof_df}


def eval_cause_once_on_test(test_alarm_df, test_fa_df, test_dates,
                            val_artifacts_dir=None, out_dir=DEFAULT_OUT,
                            n_boot=2000, seed=0, log=print):
    """Step 2b: evaluate frozen Cause-GBT and dG/dt baseline ONCE on held-out `test`."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    art_dir = pathlib.Path(val_artifacts_dir) if val_artifacts_dir else (out_dir / "val_artifacts")
    frozen = json.loads((art_dir / "frozen_cause_val.json").read_text(encoding="utf-8"))
    booster = lgb.Booster(model_file=str(art_dir / "cause_gbt_sandia.txt"))

    X_test = test_alarm_df[ALL_NAMES].to_numpy(dtype=np.float64)
    y_test = test_alarm_df["cause_idx"].to_numpy(dtype=int)
    ev_dates = test_alarm_df["date_local"].to_numpy()

    pred_gbt, proba_gbt = predict_cause_booster(booster, X_test)
    dg_cfg = frozen["dg_dt_baseline"]
    pred_dg = predict_two_threshold_rule(test_alarm_df["dg_2m"].to_numpy(), dg_cfg["tau_lo"], dg_cfg["tau_hi"])
    gr_cfg = frozen["g_rise_10m_diagnostic"]
    pred_gr = predict_two_threshold_rule(test_alarm_df["g_rise_10m"].to_numpy(), gr_cfg["tau_lo"], gr_cfg["tau_hi"])

    preds = {
        "Cause-GBT": pred_gbt,
        "dG/dt baseline (dg_2m)": pred_dg,
        "Diagnostic 10-min POA rise (g_rise_10m)": pred_gr,
    }
    rows = []
    details = {}
    for name, yp in preds.items():
        m = cause_metrics(y_test, yp)
        ci, diff_ci = day_bootstrap_cause(
            test_dates, ev_dates, y_test, yp,
            y_ref=(pred_dg if name != "dG/dt baseline (dg_2m)" else None),
            n_boot=n_boot, seed=seed,
        )
        row = {
            "model": name,
            "n_events": m["n"],
            "balanced_accuracy": m["balanced_accuracy"],
            "balanced_accuracy_lo": ci["balanced_accuracy"][0],
            "balanced_accuracy_hi": ci["balanced_accuracy"][1],
            "accuracy": m["accuracy"],
            "accuracy_lo": ci["accuracy"][0],
            "accuracy_hi": ci["accuracy"][1],
            "macro_f1": m["macro_f1"],
            "macro_f1_lo": ci["macro_f1"][0],
            "macro_f1_hi": ci["macro_f1"][1],
            "recall_non_irradiance": m["recall_non_irradiance"],
            "recall_non_irradiance_lo": ci["recall_non_irradiance"][0],
            "recall_non_irradiance_hi": ci["recall_non_irradiance"][1],
            "precision_non_irradiance": m["precision_non_irradiance"],
            "f1_non_irradiance": m["f1_non_irradiance"],
            "recall_irradiance": m["recall_irradiance"],
            "recall_irradiance_lo": ci["recall_irradiance"][0],
            "recall_irradiance_hi": ci["recall_irradiance"][1],
            "precision_irradiance": m["precision_irradiance"],
            "f1_irradiance": m["f1_irradiance"],
            "recall_mixed": m["recall_mixed"],
            "recall_mixed_lo": ci["recall_mixed"][0],
            "recall_mixed_hi": ci["recall_mixed"][1],
            "precision_mixed": m["precision_mixed"],
            "f1_mixed": m["f1_mixed"],
            "binary_non_irr_accuracy": m["binary_non_irr_accuracy"],
            "binary_non_irr_sensitivity": m["binary_non_irr_sensitivity"],
            "binary_non_irr_specificity": m["binary_non_irr_specificity"],
        }
        if diff_ci is not None:
            m_ref = cause_metrics(y_test, pred_dg)
            for kk in ("balanced_accuracy", "accuracy", "macro_f1",
                       "recall_non_irradiance", "recall_irradiance", "recall_mixed"):
                row[f"diff_vs_dgdt_{kk}"] = float(m[kk] - m_ref[kk])
                row[f"diff_vs_dgdt_{kk}_lo"] = diff_ci[kk][1]
                row[f"diff_vs_dgdt_{kk}_hi"] = diff_ci[kk][2]
        rows.append(row)
        details[name] = {
            "metrics": m,
            "ci": {k: list(v) for k, v in ci.items()},
            "paired_diff_vs_dgdt": ({k: list(v) for k, v in diff_ci.items()} if diff_ci else None),
        }

    # Diagnostic: predictions on unmatched test false alarms
    fa_diag = {"n_false_alarms": int(len(test_fa_df)), "pred_cause_counts": {}}
    if len(test_fa_df):
        fa_pred, _ = predict_cause_booster(booster, test_fa_df[ALL_NAMES].to_numpy(dtype=np.float64))
        fa_diag["pred_cause_counts"] = {
            c: int((fa_pred == ci).sum()) for ci, c in enumerate(CAUSE_CLASSES)
        }

    # Save per-event test predictions (used by Step 3 for predicted-cause conformal intervals)
    pred_df = test_alarm_df.copy()
    pred_df["cause_pred_gbt_idx"] = pred_gbt
    pred_df["cause_pred_gbt"] = [CAUSE_CLASSES[i] for i in pred_gbt]
    for ci, cname in enumerate(CAUSE_CLASSES):
        pred_df[f"cause_p_{cname}"] = proba_gbt[:, ci]
    pred_df["cause_pred_dgdt"] = [CAUSE_CLASSES[i] for i in pred_dg]
    pred_df["cause_pred_grise10m"] = [CAUSE_CLASSES[i] for i in pred_gr]
    pred_df.to_csv(out_dir / "test_cause_predictions.csv", index=False)

    res_df = pd.DataFrame(rows)
    res_df.to_csv(out_dir / "test_cause_results.csv", index=False)

    # Pre-registered §9.6 verdict
    gbt_row = res_df[res_df["model"] == "Cause-GBT"].iloc[0]
    verdict = {
        "balanced_accuracy": float(gbt_row["balanced_accuracy"]),
        "balanced_accuracy_ci": [float(gbt_row["balanced_accuracy_lo"]),
                                 float(gbt_row["balanced_accuracy_hi"])],
        "diff_vs_dgdt_balanced_accuracy": float(gbt_row["diff_vs_dgdt_balanced_accuracy"]),
        "diff_vs_dgdt_balanced_accuracy_ci": [float(gbt_row["diff_vs_dgdt_balanced_accuracy_lo"]),
                                              float(gbt_row["diff_vs_dgdt_balanced_accuracy_hi"])],
        "beats_dgdt_strictly": bool(gbt_row["diff_vs_dgdt_balanced_accuracy_lo"] > 0.0),
        "exceeds_060": bool(gbt_row["balanced_accuracy"] > 0.60),
        "passes_prereg_9_6": bool((gbt_row["diff_vs_dgdt_balanced_accuracy_lo"] > 0.0)
                                  and (gbt_row["balanced_accuracy"] > 0.60)),
    }

    summary = {
        "test_dates": [test_dates[0], test_dates[-1], len(test_dates)],
        "n_test_alarm_events": int(len(test_alarm_df)),
        "test_cause_counts": {c: int((test_alarm_df["cause"] == c).sum()) for c in CAUSE_CLASSES},
        "class_order": list(CAUSE_CLASSES),
        "models": details,
        "false_alarm_diagnostic": fa_diag,
        "prereg_verdict_cause": verdict,
    }
    (out_dir / "test_cause_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    log(f"[Step 2 / cause test once] Cause-GBT bal_acc={verdict['balanced_accuracy']:.3f} "
        f"vs dG/dt={details['dG/dt baseline (dg_2m)']['metrics']['balanced_accuracy']:.3f} "
        f"(paired diff={verdict['diff_vs_dgdt_balanced_accuracy']:+.3f}, "
        f"CI={verdict['diff_vs_dgdt_balanced_accuracy_ci']})")
    return {"results": res_df, "predictions": pred_df, "summary": summary}


def _load_frozen_nasim_cfg(real_train_val_dir=REAL_TRAIN_VAL_DIR):
    frz = json.loads((pathlib.Path(real_train_val_dir) / "frozen_val_selections.json").read_text(encoding="utf-8"))
    return {
        "weighting": frz["nasim_selected"]["weighting"],
        "persist": int(frz["nasim_selected"]["persist"]),
        "p_thr": float(frz["selections_overall"]["0.2"][sandia_transfer.NASIM_NAME]["setting"]),
        "model_path": pathlib.Path(real_train_val_dir) / "nasim_gbt_real_sandia.txt",
    }


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Sandia 2020 alarm-time cause classifier (Step 2)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--stage", choices=["cause"], default="cause")
    ap.add_argument("--boot", type=int, default=2000)
    a = ap.parse_args()

    nasim_cfg = _load_frozen_nasim_cfg()
    df = sandia_ingest.read_sandia(a.nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    parts = sandia_transfer.split_chronological_halves(frame["date"].unique())

    val_frame = frame[frame["date"].isin(parts["val"])].reset_index(drop=True)
    val_frame.attrs["site"] = df.attrs["site"]
    val_events = ev[ev["date_local"].isin(parts["val"])].reset_index(drop=True)

    # Step 2a: Train strictly on `val` OOF alarms (test not even sliced yet)
    val_al_df, val_fa_df, val_neut, _ = build_val_oof_alarm_dataset(
        val_frame, val_events, df.attrs["site"], nasim_cfg
    )
    val_counts = {c: int((val_al_df["cause"] == c).sum()) for c in CAUSE_CLASSES}
    print(f"[Step 2 / val] Detected {len(val_al_df)} valid spikes on val OOF "
          f"({val_counts}), {len(val_fa_df)} FAs, {val_neut} neutral")
    val_res = train_cause_on_val(val_al_df, parts["val"], out_dir=a.out)
    print("\n=== VAL OOF CAUSE-GBT VARIANT COMPARISON ===")
    print(pd.DataFrame(val_res["frozen"]["cause_oof_variant_comparison"]).to_string(index=False))
    print("\n=== VAL BASELINE THRESHOLDS ===")
    print("dG/dt (dg_2m):", val_res["frozen"]["dg_dt_baseline"])
    print("Diagnostic g_rise_10m:", val_res["frozen"]["g_rise_10m_diagnostic"])

    # Step 2b: Evaluate frozen Step 2a artifacts ONCE on held-out `test`
    test_frame = frame[frame["date"].isin(parts["test"])].reset_index(drop=True)
    test_frame.attrs["site"] = df.attrs["site"]
    test_events = ev[ev["date_local"].isin(parts["test"])].reset_index(drop=True)
    test_al_df, test_fa_df, test_neut, _, _ = build_test_alarm_dataset(
        test_frame, test_events, df.attrs["site"], nasim_cfg["model_path"], nasim_cfg
    )
    print(f"\n[Step 2 / test once] Detected {len(test_al_df)} valid spikes on test "
          f"(FAs={len(test_fa_df)}, neutral={test_neut})")
    test_res = eval_cause_once_on_test(
        test_al_df, test_fa_df, parts["test"], out_dir=a.out, n_boot=a.boot
    )
    cols = [
        "model", "balanced_accuracy", "balanced_accuracy_lo", "balanced_accuracy_hi",
        "accuracy", "macro_f1", "recall_non_irradiance", "recall_irradiance", "recall_mixed",
        "binary_non_irr_accuracy",
    ]
    print("\n=== HELD-OUT TEST CAUSE CLASSIFICATION RESULTS ===")
    print(test_res["results"][cols].to_string(index=False))
    for mname, info in test_res["summary"]["models"].items():
        print(f"\nConfusion matrix ({mname}) [rows=true, cols=pred; order={CAUSE_CLASSES}]:")
        print(pd.DataFrame(info["metrics"]["confusion_matrix"],
                           index=[f"true_{c}" for c in CAUSE_CLASSES],
                           columns=[f"pred_{c}" for c in CAUSE_CLASSES]))
    print("\n=== CAUSE-GBT TOP FEATURES (BY GAIN) ===")
    print(pd.DataFrame(val_res["frozen"]["cause_feature_importance"]).sort_values("gain", ascending=False).head(10).to_string(index=False))
    print("\n=== PREREGISTERED §9.6 CAUSE VERDICT ===")
    print(json.dumps(test_res["summary"]["prereg_verdict_cause"], indent=2))


if __name__ == "__main__":
    main()
