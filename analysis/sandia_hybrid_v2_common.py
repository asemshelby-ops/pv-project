"""Shared evaluation, timing, bootstrap, and on-device cost helpers for Hybrid v2
experiments on Sandia PSEL 2020 (docs/PREREGISTRATION.md §13, SECONDARY — test reused).

Strictly reuses existing Sandia ingest, spike labelling, scoring, timing, and bootstrap
code without modifying any frozen v1.0 models or prior analysis outputs.
"""
import json
import math
import pathlib

import lightgbm as lgb
import numpy as np
import pandas as pd

import config
from analysis import (
    detection,
    sandia_dl_benchmark,
    sandia_dl_multiseed,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_spikes,
    sandia_timing,
    sandia_transfer,
)
from detect import gbt

DEFAULT_OUT = pathlib.Path("out/hybrid_v2_sandia")
DOCS_OUT = pathlib.Path("docs/hybrid_v2_sandia")
FREEZE_V1_DIR = pathlib.Path("models/nasim_v1.0")

BUDGET = 0.2
N_OOF_FOLDS = sandia_real_train.N_OOF_FOLDS  # 5
TRAIN_SEED = sandia_real_train.TRAIN_SEED    # 0
BOOT_N = 2000
BOOT_SEED = 0
SEEDS_5 = (0, 1, 2, 3, 4)

# Measured reference footprint of frozen `nasim-v1.0` (`docs/REAL_TRAIN_SANDIA.md` §4.1)
V1_MEASURED_FLASH_BYTES = 38137   # Xtensa `.text` of nasim_model.c.o (678 splits, 728 leaves)
V1_MEASURED_NODES = 678 + 728     # 1406 tree nodes total
ESP32_FREE_FLASH_KIB = 750866 / 1024.0   # 733.3 KiB remaining in firmware/logger app partition
ESP32_FREE_RAM_KIB = 291648 / 1024.0     # 284.8 KiB remaining static SRAM
ESP32_FEASIBLE_MAX_FLASH_KIB = 256.0
ESP32_FEASIBLE_MAX_RAM_KIB = 32.0
ESP32_FEASIBLE_MAX_MS = 50.0


def load_sandia_splits(nc_path=sandia_ingest.DEFAULT_NC_PATH):
    """Load exact §7-§12 Sandia 2020 chronological halves (`val` Feb 1-Jul 16, `test` Jul 17-Dec 31)."""
    df = sandia_ingest.read_sandia(nc_path, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    parts = sandia_transfer.split_chronological_halves(frame["date"].unique())

    val_frame = frame[frame["date"].isin(parts["val"])].reset_index(drop=True)
    val_frame.attrs["site"] = df.attrs["site"]
    val_events = ev[ev["date_local"].isin(parts["val"])].reset_index(drop=True)

    test_frame = frame[frame["date"].isin(parts["test"])].reset_index(drop=True)
    test_frame.attrs["site"] = df.attrs["site"]
    test_events = ev[ev["date_local"].isin(parts["test"])].reset_index(drop=True)

    return val_frame, val_events, test_frame, test_events, df.attrs["site"]


def load_v1_reference(val_frame, val_events, test_frame, test_events, X10_test,
                      site=None, freeze_dir=FREEZE_V1_DIR, budget=BUDGET):
    """Load frozen `NASIM-GBT v1.0` & `CUSUM` reference alarms and score tuples on `test`."""
    test_dates = sorted(test_frame["date"].unique())
    seg_test = test_frame["segment"].to_numpy()
    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)

    if freeze_dir is not None and (pathlib.Path(freeze_dir) / "nasim_gbt_real_sandia.txt").exists():
        frz = json.loads((pathlib.Path(freeze_dir) / "frozen_val_selections.json").read_text(encoding="utf-8"))
        booster = lgb.Booster(model_file=str(pathlib.Path(freeze_dir) / "nasim_gbt_real_sandia.txt"))
        nasim_pers = int(frz["nasim_selected"]["persist"])
        b_key = f"{budget:g}"
        nasim_val_thr = float(frz["selections_overall"][b_key][sandia_transfer.NASIM_NAME]["setting"])
        cusum_cfg = tuple(float(x) for x in frz["selections_overall"][b_key][sandia_transfer.CUSUM_NAME]["setting"])
    else:
        # Synthetic unit-test fallback
        X10_val, _ = sandia_transfer.build_features_1min(val_frame, site=site)
        y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
        clf = train_gbt_subset_with_names(
            X10_val, y_val, use_val, names=sandia_transfer.NAMES, weighting="none", seed=TRAIN_SEED
        )
        booster = clf.booster_
        nasim_pers = 2
        nasim_val_thr = 0.80
        cusum_cfg = (0.22, 1.5)

    p_v1 = sandia_real_train.predict_proba_booster(booster, X10_test)
    al_v1_val = sandia_transfer.alarm_rule_1min(p_v1, nasim_val_thr, seg_test, persist=nasim_pers)
    curve_v1 = [
        (thr, fast_test_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_v1, thr, seg_test, persist=nasim_pers)))
        for thr in sandia_real_train.P_GRID_DENSE
    ]
    pick_v1_tm = sandia_learning_curve._pick_at_budget_with_fallback(curve_v1, budget=budget)
    thr_v1_tm = float(pick_v1_tm[0])
    al_v1_tm = sandia_transfer.alarm_rule_1min(p_v1, thr_v1_tm, seg_test, persist=nasim_pers)

    s_val, tbl_val, m_val = test_scorer(al_v1_val)
    s_tm, tbl_tm, m_tm = test_scorer(al_v1_tm)

    return {
        "booster": booster,
        "persist": nasim_pers,
        "val_thr": nasim_val_thr,
        "test_matched_thr": thr_v1_tm,
        "p_test": p_v1,
        "cusum_val_cfg": cusum_cfg,
        "val_calibrated": {"alarms": al_v1_val, "summary": s_val, "pair": (tbl_val, m_val)},
        "test_matched": {"alarms": al_v1_tm, "summary": s_tm, "pair": (tbl_tm, m_tm)},
    }


def extract_timing_medians(test_frame, test_events, alarms, detector_name):
    """Return alarm-to-peak median & fraction-of-rise-remaining median (all & wind-lull)."""
    ev_df = sandia_timing.extract_spike_timing_table(test_frame, test_events, alarms, detector_name)
    out = {}
    for grp in ("all", "non_irradiance"):
        sub = ev_df if grp == "all" else ev_df[ev_df["cause"] == grp]
        det = sub[sub["detected"]]
        sfx = "" if grp == "all" else "_non_irradiance"
        st_ap = sandia_timing._metric_stats(det["alarm_to_peak_min"].to_numpy())
        st_fr = sandia_timing._metric_stats(det["frac_rise_remaining"].to_numpy())
        st_oa = sandia_timing._metric_stats(det["onset_to_alarm_min"].to_numpy())
        st_c3 = sandia_timing._metric_stats(det["cross3c_to_alarm_min"].to_numpy())
        out[f"alarm_to_peak_med_min{sfx}"] = st_ap["median"]
        out[f"alarm_to_peak_q25_min{sfx}"] = st_ap["q25"]
        out[f"alarm_to_peak_q75_min{sfx}"] = st_ap["q75"]
        out[f"frac_rise_rem_med{sfx}"] = st_fr["median"]
        out[f"frac_rise_rem_q25{sfx}"] = st_fr["q25"]
        out[f"frac_rise_rem_q75{sfx}"] = st_fr["q75"]
        out[f"onset_to_alarm_med_min{sfx}"] = st_oa["median"]
        out[f"cross3c_to_alarm_med_min{sfx}"] = st_c3["median"]
        out[f"pct_post_peak{sfx}"] = (
            float(100.0 * det["post_peak_alarm"].mean()) if len(det) else np.nan
        )
    return out


def evaluate_single_operating_point(model_name, eval_mode, setting_str, alarms,
                                    test_frame, test_events, test_scorer,
                                    ref_pair=None, ref_summ=None,
                                    budget=BUDGET, n_boot=BOOT_N, boot_seed=BOOT_SEED):
    """Score one alarm array with CIs, alarm timing, and paired bootstrap vs NASIM-GBT v1.0."""
    summ, tbl, m = test_scorer(alarms)
    ci = sandia_transfer.fast_bootstrap(tbl, m, keys=sandia_real_train.BOOT_KEYS, n=n_boot, seed=boot_seed)
    timing = extract_timing_medians(test_frame, test_events, alarms, model_name)

    row = {
        "model": model_name,
        "eval_mode": eval_mode,
        "budget_FA_per_day": float(budget),
        "setting": setting_str,
        "test_FA_per_day": float(summ["FA_per_day"]),
        "test_FA_per_day_lo": float(ci["FA_per_day"][0]),
        "test_FA_per_day_hi": float(ci["FA_per_day"][1]),
        "test_FP": int(summ["FP"]),
        "test_recall_non_irradiance": float(summ["recall_non_irradiance"]),
        "test_recall_non_irradiance_lo": float(ci["recall_non_irradiance"][0]),
        "test_recall_non_irradiance_hi": float(ci["recall_non_irradiance"][1]),
        "test_recall_irradiance": float(summ["recall_irradiance"]),
        "test_recall_mixed": float(summ["recall_mixed"]),
        "test_recall": float(summ["recall"]),
        "test_recall_lo": float(ci["recall"][0]),
        "test_recall_hi": float(ci["recall"][1]),
        "test_precision": float(summ["precision"]),
        "test_F1": float(summ["F1"]),
        "test_lead_median_min": float(summ["lead_median_min"]),
        "test_lead_median_min_non_irradiance": float(summ["lead_median_min_non_irradiance"]),
        **timing,
    }

    if ref_pair is not None and ref_summ is not None:
        diff = sandia_transfer.fast_bootstrap_difference(
            (tbl, m), ref_pair,
            keys=("recall_non_irradiance", "recall", "FA_per_day", "F1", "lead_median_min"),
            n=n_boot, seed=boot_seed,
        )
        for k in ("recall_non_irradiance", "recall", "FA_per_day", "F1", "lead_median_min"):
            row[f"diff_vs_v1_{k}"] = float(summ[k] - ref_summ[k])
            row[f"diff_vs_v1_{k}_lo"] = float(diff[k][1])
            row[f"diff_vs_v1_{k}_hi"] = float(diff[k][2])
    else:
        for k in ("recall_non_irradiance", "recall", "FA_per_day", "F1", "lead_median_min"):
            row[f"diff_vs_v1_{k}"] = 0.0
            row[f"diff_vs_v1_{k}_lo"] = 0.0
            row[f"diff_vs_v1_{k}_hi"] = 0.0

    return row, (tbl, m), summ


def evaluate_prob_model_both_modes(model_name, p_test, persist, val_thr, val_setting_str,
                                   test_frame, test_events, test_scorer, fast_test_scorer,
                                   v1_ref, budget=BUDGET, n_boot=BOOT_N, boot_seed=BOOT_SEED):
    """Evaluate a probability-output detector under BOTH `val_calibrated` and `test_matched` <= budget."""
    seg_test = test_frame["segment"].to_numpy()
    al_val = sandia_transfer.alarm_rule_1min(p_test, float(val_thr), seg_test, persist=int(persist))
    r_val, dp_val, sm_val = evaluate_single_operating_point(
        model_name, "val_calibrated", val_setting_str, al_val,
        test_frame, test_events, test_scorer,
        ref_pair=v1_ref["val_calibrated"]["pair"],
        ref_summ=v1_ref["val_calibrated"]["summary"],
        budget=budget, n_boot=n_boot, boot_seed=boot_seed,
    )

    curve = [
        (thr, fast_test_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_test, thr, seg_test, persist=int(persist))))
        for thr in sandia_real_train.P_GRID_DENSE
    ]
    pick_tm = sandia_learning_curve._pick_at_budget_with_fallback(curve, budget=budget)
    thr_tm = float(pick_tm[0])
    al_tm = sandia_transfer.alarm_rule_1min(p_test, thr_tm, seg_test, persist=int(persist))
    r_tm, dp_tm, sm_tm = evaluate_single_operating_point(
        model_name, "test_matched", f"persist={int(persist)},p>={thr_tm:.3g}", al_tm,
        test_frame, test_events, test_scorer,
        ref_pair=v1_ref["test_matched"]["pair"],
        ref_summ=v1_ref["test_matched"]["summary"],
        budget=budget, n_boot=n_boot, boot_seed=boot_seed,
    )
    return {
        "val_calibrated": {"row": r_val, "pair": dp_val, "summary": sm_val, "alarms": al_val},
        "test_matched": {"row": r_tm, "pair": dp_tm, "summary": sm_tm, "alarms": al_tm, "thr": thr_tm},
    }


def aggregate_multiseed_vs_v1(model_name, eval_mode, seed_rows, seed_pairs, seed_summs,
                              ref_pair, ref_summ, budget=BUDGET, n_boot=BOOT_N, boot_seed=BOOT_SEED):
    """Aggregate K seeds with both whole-day 95% CI and two-stage day+seed 95% CI vs v1.0."""
    keys = ("recall_non_irradiance", "recall", "FA_per_day", "F1", "lead_median_min")
    ms_boot = sandia_dl_multiseed.multiseed_bootstrap_difference(
        seed_pairs, ref_pair, keys=keys, n=n_boot, seed=boot_seed,
    )
    out = {
        "model": model_name,
        "eval_mode": eval_mode,
        "budget_FA_per_day": float(budget),
        "n_seeds": len(seed_rows),
    }
    agg_cols = (
        "test_FA_per_day", "test_recall_non_irradiance", "test_recall",
        "test_recall_irradiance", "test_recall_mixed", "test_F1",
        "test_lead_median_min", "test_lead_median_min_non_irradiance",
        "alarm_to_peak_med_min", "alarm_to_peak_med_min_non_irradiance",
        "frac_rise_rem_med", "frac_rise_rem_med_non_irradiance",
        "onset_to_alarm_med_min", "onset_to_alarm_med_min_non_irradiance",
        "pct_post_peak", "pct_post_peak_non_irradiance",
    )
    for col in agg_cols:
        vals = np.array([r[col] for r in seed_rows], dtype=np.float64)
        fin = vals[np.isfinite(vals)]
        if len(fin) == 0:
            out[f"{col}_mean"] = np.nan
            out[f"{col}_sd"] = np.nan
            out[f"{col}_min"] = np.nan
            out[f"{col}_max"] = np.nan
        else:
            out[f"{col}_mean"] = float(np.mean(fin))
            out[f"{col}_sd"] = float(np.std(fin, ddof=1)) if len(fin) > 1 else 0.0
            out[f"{col}_min"] = float(np.min(fin))
            out[f"{col}_max"] = float(np.max(fin))

    for k in keys:
        dvals = np.array([sm[k] - ref_summ[k] for sm in seed_summs], dtype=np.float64)
        out[f"diff_vs_v1_{k}_mean"] = float(np.mean(dvals))
        out[f"diff_vs_v1_{k}_min"] = float(np.min(dvals))
        out[f"diff_vs_v1_{k}_max"] = float(np.max(dvals))
        out[f"diff_vs_v1_{k}_day_lo"] = float(ms_boot[k]["day_lo"])
        out[f"diff_vs_v1_{k}_day_hi"] = float(ms_boot[k]["day_hi"])
        out[f"diff_vs_v1_{k}_day_seed_lo"] = float(ms_boot[k]["day_seed_lo"])
        out[f"diff_vs_v1_{k}_day_seed_hi"] = float(ms_boot[k]["day_seed_hi"])
        out[f"diff_vs_v1_{k}_n_seeds_ci_gt0"] = int(
            sum(r[f"diff_vs_v1_{k}_lo"] > 0.0 for r in seed_rows)
        )
    return out


# --- LightGBM training helpers supporting arbitrary feature subsets -----------------------

def train_gbt_subset_with_names(X, y, use, names, n_estimators=config.GBT_N_ESTIMATORS,
                                weighting="none", seed=TRAIN_SEED):
    """Train ESP32-sized LightGBM on arbitrary feature matrix `X` with exact `names`."""
    ok = use & np.isfinite(X).all(axis=1)
    Xt, yt = X[ok], y[ok]
    n_pos = int(yt.sum())
    if n_pos == 0 or n_pos == len(yt):
        return None
    ratio = (len(yt) - n_pos) / max(n_pos, 1)
    if weighting == "sqrt":
        spw = float(np.sqrt(ratio))
    elif weighting == "none":
        spw = 1.0
    else:
        raise ValueError(f"unsupported weighting: {weighting!r}")

    min_child = config.GBT_MIN_CHILD if n_pos >= config.GBT_MIN_CHILD else max(10, n_pos // 2)
    clf = lgb.LGBMClassifier(
        n_estimators=int(n_estimators),
        max_depth=config.GBT_MAX_DEPTH,
        num_leaves=config.GBT_NUM_LEAVES,
        learning_rate=config.GBT_LEARNING_RATE,
        min_child_samples=int(min_child),
        scale_pos_weight=spw,
        random_state=int(seed),
        deterministic=True,
        force_row_wise=True,
        n_jobs=1,
        verbose=-1,
    )
    clf.fit(Xt, yt, feature_name=list(names))
    return clf


def oof_gbt_probabilities(frame, X, y, use, names, weighting="none",
                          n_folds=N_OOF_FOLDS, seed=TRAIN_SEED,
                          n_estimators=config.GBT_N_ESTIMATORS):
    """Leak-free blocked whole-day OOF probabilities inside `frame` for any feature list."""
    days = sorted(frame["date"].unique())
    k_folds = min(int(n_folds), len(days))
    folds = sandia_real_train.blocked_day_folds(days, n_folds=k_folds)
    p_oof = np.full(len(frame), np.nan, dtype=np.float64)
    ok_all = np.isfinite(X).all(axis=1)
    dates_arr = frame["date"].to_numpy()

    for fold_days in folds:
        is_hold = np.isin(dates_arr, fold_days)
        is_tr = ~is_hold
        clf = train_gbt_subset_with_names(
            X[is_tr], y[is_tr], use[is_tr], names=names,
            n_estimators=n_estimators, weighting=weighting, seed=seed,
        )
        pred_mask = is_hold & ok_all
        if not pred_mask.any():
            continue
        if clf is not None:
            p_oof[pred_mask] = clf.booster_.predict(X[pred_mask])
        else:
            p_oof[pred_mask] = 0.0
    return p_oof, folds


def select_and_fit_gbt_on_val(val_frame, val_events, X_val, y_val, use_val, names,
                              n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, budget=BUDGET):
    """Exact §8.3 val-only 5-fold blocked OOF CV selection + final 50-tree GBT fit."""
    val_dates = sorted(val_frame["date"].unique())
    seg_val = val_frame["segment"].to_numpy()
    fast_val_scorer = sandia_learning_curve.FastScorer1Min(val_frame, val_events, val_dates)

    candidates = []
    variants = []
    for w_mode in sandia_real_train.GBT_WEIGHTINGS:
        p_oof, _ = oof_gbt_probabilities(
            val_frame, X_val, y_val, use_val, names=names,
            weighting=w_mode, n_folds=n_folds, seed=seed,
        )
        for pers in sandia_real_train.GBT_PERSISTS:
            scored = [
                (thr, fast_val_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_oof, thr, seg_val, persist=pers)))
                for thr in sandia_real_train.P_GRID_DENSE
            ]
            thr, summ = sandia_learning_curve._pick_at_budget_with_fallback(scored, budget=budget)
            r_all = float(summ["recall"]) if np.isfinite(summ["recall"]) else -1.0
            r_non = float(summ["recall_non_irradiance"]) if np.isfinite(summ["recall_non_irradiance"]) else -1.0
            lead = float(summ["lead_median_min"]) if np.isfinite(summ["lead_median_min"]) else -1e9
            fa = float(summ["FA_per_day"]) if np.isfinite(summ["FA_per_day"]) else 1e9
            meets = 1 if fa <= budget + 1e-12 else 0
            rank = (meets, r_all if meets else -fa, r_non, lead, -fa)
            candidates.append((rank, w_mode, int(pers), float(thr), summ))
            variants.append({
                "weighting": w_mode,
                "persist": int(pers),
                "val_02_thr": float(thr),
                "val_02_FA_per_day": fa,
                "val_02_recall": r_all,
                "val_02_recall_non_irradiance": r_non,
                "val_02_lead_min": lead,
            })

    _, best_w, best_p, best_thr, best_val_summ = max(candidates, key=lambda item: item[0])
    final_clf = train_gbt_subset_with_names(
        X_val, y_val, use_val, names=names, weighting=best_w, seed=seed,
    )
    booster = final_clf.booster_ if final_clf is not None else None
    feat_imp = []
    if booster is not None:
        gain = booster.feature_importance(importance_type="gain")
        splits = booster.feature_importance(importance_type="split")
        total_gain = float(np.sum(gain)) if len(gain) else 0.0
        for nm, gv, sv in zip(names, gain, splits):
            feat_imp.append({
                "feature": nm,
                "gain": round(float(gv), 2),
                "gain_pct": round(100.0 * float(gv) / total_gain, 2) if total_gain > 0 else 0.0,
                "splits": int(sv),
            })

    return {
        "booster": booster,
        "weighting": best_w,
        "persist": best_p,
        "val_thr": best_thr,
        "val_summary": best_val_summ,
        "variants": variants,
        "feature_importance": feat_imp,
        "setting_str": f"w={best_w},persist={best_p},p>={best_thr:.3g}",
    }


# --- On-device cost estimates (explicitly labelled [ESTIMATE]) ----------------------------

def _count_tree_nodes(tree_node):
    if "split_index" in tree_node:
        s1, l1, d1 = _count_tree_nodes(tree_node["left_child"])
        s2, l2, d2 = _count_tree_nodes(tree_node["right_child"])
        return 1 + s1 + s2, l1 + l2, 1 + max(d1, d2)
    return 0, 1, 0


def estimate_gbt_cost(booster, n_features, has_thermal_model=True, extra_params=0,
                      measured_v1=False, note=""):
    """Estimate ESP32 on-device cost for an `m2cgen`-exported LightGBM ensemble (`[ESTIMATE]`)."""
    dump = booster.dump_model()
    trees = dump["tree_info"]
    n_trees = len(trees)
    total_splits = 0
    total_leaves = 0
    max_depths = []
    for t in trees:
        s, l, d = _count_tree_nodes(t["tree_structure"])
        total_splits += s
        total_leaves += l
        max_depths.append(d)
    total_nodes = total_splits + total_leaves
    n_params = int(total_nodes + extra_params)

    if measured_v1:
        flash_kib = round(V1_MEASURED_FLASH_BYTES / 1024.0, 2)
        flash_tag = "measured Xtensa .text (nasim-v1.0)"
    else:
        est_bytes = V1_MEASURED_FLASH_BYTES * (total_nodes / max(V1_MEASURED_NODES, 1)) + extra_params * 4
        flash_kib = round(est_bytes / 1024.0, 2)
        flash_tag = "[ESTIMATE] scaled from nasim-v1.0 Xtensa .text"

    # Per inference: <= sum(max_depth) float comparisons + n_trees adds + 1 sigmoid + feature ops
    tree_ops = int(sum(max_depths) + n_trees + 1)
    feat_ops = 30 if has_thermal_model else 15
    approx_ops = tree_ops + feat_ops
    est_ram_kib = 0.0  # pure branch-only code in flash, uses existing 10-min ring
    est_ms = round(approx_ops / 50000.0 + 0.02, 3)  # conservative < 0.05 ms on 240 MHz ESP32

    feasible = bool(
        (flash_kib <= ESP32_FEASIBLE_MAX_FLASH_KIB)
        and (est_ram_kib <= ESP32_FEASIBLE_MAX_RAM_KIB)
        and (est_ms <= ESP32_FEASIBLE_MAX_MS)
    )
    return {
        "is_estimate": not measured_v1,
        "label": "[MEASURED / v1.0]" if measured_v1 else "[ESTIMATE]",
        "n_features": int(n_features),
        "n_trees": int(n_trees),
        "n_splits": int(total_splits),
        "n_leaves": int(total_leaves),
        "params": n_params,
        "params_desc": f"{n_params} ({n_trees} trees: {total_splits} splits, {total_leaves} leaves"
                       + (f", +{extra_params} phys" if extra_params else "") + ")",
        "flash_kib": flash_kib,
        "flash_basis": flash_tag,
        "scratch_ram_kib": est_ram_kib,
        "ops_per_inference": approx_ops,
        "ops_desc": f"~{approx_ops} ops ({sum(max_depths)} cmp + {n_trees} add + 1 expf + {feat_ops} feat)",
        "est_esp32_ms": est_ms,
        "esp32_feasible": feasible,
        "note": note,
    }


def estimate_gru_cost(in_ch, hidden_dim=32, head_dim=32, lookback=11,
                      has_thermal_model=False, note=""):
    """Estimate ESP32 on-device cost for a float32 C99 `CausalGRUNet` (`[ESTIMATE]`)."""
    C, H, D, L = int(in_ch), int(hidden_dim), int(head_dim), int(lookback)
    gru_params = 3 * (C * H + H * H + H)
    head_params = (2 * H * D + D) + (D * 1 + 1)
    scaler_params = 2 * C
    n_params = int(gru_params + head_params)
    weight_kib = (n_params + scaler_params) * 4.0 / 1024.0
    code_overhead_kib = 6.0  # hand-written C99 GRU forward loop + math glue
    flash_kib = round(weight_kib + code_overhead_kib, 2)

    # Scratch RAM: input window (L*C) + hidden sequence (L*H) + 3 gate vectors (3*H) + head (2*H + D)
    scratch_floats = L * C + L * H + 5 * H + D
    scratch_ram_kib = round(scratch_floats * 4.0 / 1024.0, 2)

    # Exact MACs + transcendentals per single window inference
    gru_macs = L * 3 * (C * H + H * H)
    head_macs = 2 * H * D + D
    total_macs = int(gru_macs + head_macs)
    transcendentals = int(L * 3 * H + 1)  # 2*H sigmoid + H tanh per step + final sigmoid
    elem_ops = int(L * 7 * H + 2 * H + D)
    approx_flops = int(2 * total_macs + elem_ops + (20 if has_thermal_model else 0))

    # Conservative ESP32-WROVER 240 MHz single-precision FPU timing estimate:
    # ~10 cycles/FLOP incl. loop/memory + ~120 cycles per expf/tanhf -> ~0.04 us/FLOP + 0.5 us/transc.
    est_ms = round((approx_flops * 10.0 + transcendentals * 120.0) / 240000.0, 2)

    feasible = bool(
        (flash_kib <= ESP32_FEASIBLE_MAX_FLASH_KIB)
        and (scratch_ram_kib <= ESP32_FEASIBLE_MAX_RAM_KIB)
        and (est_ms <= ESP32_FEASIBLE_MAX_MS)
    )
    return {
        "is_estimate": True,
        "label": "[ESTIMATE]",
        "in_ch": C,
        "hidden_dim": H,
        "head_dim": D,
        "lookback": L,
        "params": n_params,
        "params_desc": f"{n_params:,} weights (+{scaler_params} scaler f32)",
        "flash_kib": flash_kib,
        "flash_basis": f"[ESTIMATE] {weight_kib:.1f} KiB f32 weights + ~{code_overhead_kib:.0f} KiB C99 loop",
        "scratch_ram_kib": scratch_ram_kib,
        "macs_per_inference": total_macs,
        "transcendentals_per_inference": transcendentals,
        "ops_per_inference": approx_flops,
        "ops_desc": f"~{approx_flops / 1000.0:.1f}k FLOPs ({total_macs / 1000.0:.1f}k MACs + {transcendentals} expf/tanhf)",
        "est_esp32_ms": est_ms,
        "esp32_feasible": feasible,
        "note": note or "Requires new C99 float32 GRU runtime + PC-vs-C parity check (no m2cgen).",
    }


def estimate_stacking_cost(gru_cost, gbt_cost, note=""):
    """Estimate combined ESP32 on-device cost for Stacking (GRU + meta-GBT) (`[ESTIMATE]`)."""
    n_params = int(gru_cost["params"] + gbt_cost["params"])
    flash_kib = round(float(gru_cost["flash_kib"] + gbt_cost["flash_kib"]), 2)
    scratch_ram_kib = round(float(gru_cost["scratch_ram_kib"] + gbt_cost["scratch_ram_kib"]), 2)
    approx_ops = int(gru_cost["ops_per_inference"] + gbt_cost["ops_per_inference"])
    est_ms = round(float(gru_cost["est_esp32_ms"] + gbt_cost["est_esp32_ms"]), 2)
    feasible = bool(
        (flash_kib <= ESP32_FEASIBLE_MAX_FLASH_KIB)
        and (scratch_ram_kib <= ESP32_FEASIBLE_MAX_RAM_KIB)
        and (est_ms <= ESP32_FEASIBLE_MAX_MS)
    )
    return {
        "is_estimate": True,
        "label": "[ESTIMATE]",
        "params": n_params,
        "params_desc": f"{n_params:,} ({gru_cost['params']:,} GRU + {gbt_cost['params']:,} meta-GBT)",
        "flash_kib": flash_kib,
        "flash_basis": f"[ESTIMATE] {gru_cost['flash_kib']:.1f} KiB GRU + {gbt_cost['flash_kib']:.1f} KiB meta-GBT",
        "scratch_ram_kib": scratch_ram_kib,
        "ops_per_inference": approx_ops,
        "ops_desc": f"~{approx_ops / 1000.0:.1f}k FLOPs ({gru_cost['macs_per_inference'] / 1000.0:.1f}k MACs + "
                    f"{gru_cost['transcendentals_per_inference']} expf/tanhf + {gbt_cost['ops_per_inference']} GBT ops)",
        "est_esp32_ms": est_ms,
        "esp32_feasible": feasible,
        "note": note or "Requires BOTH C99 float32 GRU runtime and 50-tree m2cgen GBT in firmware.",
    }
