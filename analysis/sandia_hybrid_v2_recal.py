"""Experiment B (docs/PREREGISTRATION.md §13.2): Locally re-calibrated physics for NASIM-GBT.

SECONDARY ANALYSIS (Sandia test split reused).
Fits Faiman `u0`, `u1` and lumped heat capacity `C` (`heat_capacity_j_per_k` at
`area_m2 = config.AREA_M2 = 0.648 m2`) strictly on the `N` local calibration days ONLY
using `twin/fit.py:thermal_from_days(..., max_days=None)`, recomputes causal 1-min
`cusum_d` and `cusum_S` with zero real-time wind at inference, and retrains 50-tree
`NASIM-GBT` on those exact same `N` days (`N ∈ {7, 14, 30}` chronological prefix +
5 random subsets `COLD_SEEDS = 100..104`, plus full `val` `N = 167`).

Compares directly against the existing cold-start `NASIM-GBT` (frozen Makkah physics) and
`CUSUM` learning-curve protocol (`analysis/sandia_learning_curve.py`).
"""
import itertools
import json
import math
import pathlib

import numpy as np
import pandas as pd

import config
from analysis import (
    detection,
    sandia_hybrid_v2_common as hv2,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_transfer,
)
from data.schema import BACK_SENSORS
from detect import gbt
from sim import thermal
from twin import fit as twin_fit
from twin import params as twin_params

DEFAULT_OUT = hv2.DEFAULT_OUT / "exp_b_recal"
DOCS_SUMMARY = hv2.DOCS_OUT / "exp_b_recal_summary.json"
RECAL_SIZES = (7, 14, 30)  # plus full val (167)


def fit_local_thermal_params(sub_frame, use_wind_in_fit=True):
    """Fit `(u0, u1, C)` strictly on `sub_frame` reusing `twin/fit.py:thermal_from_days`.

    Always starts from bare placeholder parameters (never reads any local measured overlay)
    with `dt_s = 60.0` matching Sandia 1-minute resolution and `max_days = None` so all `N`
    days in `sub_frame` are used.
    """
    p_base = twin_params.load(measured=None, pump_curve=None).replace(dt_s=sandia_ingest.DT_S)
    fit_df = sub_frame if use_wind_in_fit else sub_frame.assign(wind=np.nan)
    if "t_utc" not in fit_df.columns:
        fit_df = fit_df.assign(t_utc=pd.to_datetime(fit_df["t_local"]))
    values, diag = twin_fit.thermal_from_days(fit_df, p=p_base, max_days=None)

    c_fit = float(values["heat_capacity_j_per_k"])
    u0_fit = float(values["u0"])
    u1_fit = float(values.get("u1", p_base.u1))

    # Calibration-only mean daylight wind (G >= MIN_G_THERMAL); inference remains zero-wind
    if use_wind_in_fit and "wind" in sub_frame.columns:
        g_arr = sub_frame["irradiance"].to_numpy(dtype=np.float64)
        w_arr = sub_frame["wind"].to_numpy(dtype=np.float64)
        ok = (g_arr >= twin_fit.MIN_G_THERMAL) & np.isfinite(w_arr)
        v_cal = float(np.mean(w_arr[ok])) if ok.any() else float(config.CUSUM_WIND_CONST)
    else:
        v_cal = float(config.CUSUM_WIND_CONST)

    tau_at_vcal_min = float(
        thermal.time_constant(v_cal, c=c_fit, area=config.AREA_M2, u0=u0_fit, u1=u1_fit) / 60.0
    )
    tau_at_1p5_min = float(
        thermal.time_constant(config.CUSUM_WIND_CONST, c=c_fit, area=config.AREA_M2, u0=u0_fit, u1=u1_fit) / 60.0
    )
    return {
        "c": c_fit,
        "u0": u0_fit,
        "u1": u1_fit,
        "v_cal": v_cal,
        "u_eff_at_vcal": float(u0_fit + u1_fit * v_cal),
        "u_eff_at_1p5": float(u0_fit + u1_fit * config.CUSUM_WIND_CONST),
        "tau_min_at_vcal": tau_at_vcal_min,
        "tau_min_at_1p5": tau_at_1p5_min,
        "wind_used_in_fit": bool(diag["wind_measured"]),
        "fit_rows": int(diag["rows"]),
        "fit_days": int(diag["days"]),
        "fit_rmse_c": float(diag["rmse_c"]),
        "fit_rmse_placeholder_c": float(diag["rmse_placeholder_c"]),
    }


def recompute_thermal_residual_1min(frame, c, u0, u1, v_const=config.CUSUM_WIND_CONST,
                                    cusum_s_scale=sandia_transfer.CUSUM_S_SCALE_1M):
    """Strictly causal zero-wind `(cusum_d, cusum_S)` recomputation with custom `(c, u0, u1, v_const)`.

    Bit-identical to columns 8 and 9 of `sandia_transfer.build_features_1min` (resetting cleanly
    at every segment boundary, NaN during the 10-min warm-up of each segment). Never reads wind.
    """
    seg = frame["segment"].to_numpy()
    t_raw = frame[BACK_SENSORS].mean(axis=1).to_numpy(dtype=np.float64)
    ta = frame["T_ambient"].to_numpy(dtype=np.float64)
    g = frame["irradiance"].to_numpy(dtype=np.float64)

    a_res = 1.0 - math.exp(-sandia_transfer.DT_S / (config.CUSUM_RES_TAU_MIN * 60.0))
    k_cusum = config.HYBRID_CUSUM_K
    v_c = float(v_const)
    n = len(frame)

    d_all = np.full(n, np.nan, dtype=np.float64)
    d_feat = np.full(n, np.nan, dtype=np.float64)
    s_feat = np.full(n, np.nan, dtype=np.float64)

    n_in_seg = 0
    model_t = None
    prev_g = 0.0
    prev_ta = 0.0
    r_base = 0.0
    S = 0.0
    d_val = 0.0

    for i in range(n):
        if i == 0 or seg[i] != seg[i - 1]:
            n_in_seg = 0
            model_t = None
            r_base = 0.0
            S = 0.0
            d_val = 0.0

        tf = t_raw[i]
        n_in_seg += 1

        if model_t is None:
            model_t = tf
            prev_g = g[i]
            prev_ta = ta[i]
            d_val = 0.0
        else:
            model_t = thermal.step(
                model_t, prev_g, prev_ta, v_c,
                dt=sandia_transfer.DT_S, c=c, u0=u0, u1=u1,
            )
            prev_g = g[i]
            prev_ta = ta[i]
            r = tf - model_t
            d_val = r - r_base
            r_base += a_res * (r - r_base)
            S = max(0.0, S + cusum_s_scale * (d_val - k_cusum))

        d_all[i] = d_val
        if n_in_seg > sandia_transfer.N10_1M:
            d_feat[i] = d_val
            s_feat[i] = S

    return d_feat, s_feat, d_all


def replace_residual_columns(X10_base, d_feat, s_feat):
    """Return a copy of `X10_base` with `cusum_d` (col 8) and `cusum_S` (col 9) replaced."""
    X = X10_base.copy()
    idx_d = sandia_transfer.NAMES.index("cusum_d")
    idx_s = sandia_transfer.NAMES.index("cusum_S")
    X[:, idx_d] = d_feat
    X[:, idx_s] = s_feat
    return X


def run_recal_experiment(val_frame, val_events, test_frame, test_events,
                         site=None, freeze_dir=hv2.FREEZE_V1_DIR,
                         sizes=RECAL_SIZES, seeds=sandia_learning_curve.COLD_SEEDS,
                         out_dir=DEFAULT_OUT, docs_summary=DOCS_SUMMARY,
                         n_folds=hv2.N_OOF_FOLDS, n_boot=hv2.BOOT_N,
                         boot_seed=hv2.BOOT_SEED, log=print):
    """Run Experiment B across `N ∈ {7, 14, 30}` (prefix + 5 random) and full `val` (`N = 167`)."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())
    dates_val_arr = val_frame["date"].to_numpy()
    seg_val = val_frame["segment"].to_numpy()
    seg_test = test_frame["segment"].to_numpy()

    log(f"[Exp B] Computing base 10 features on val ({len(val_dates)}d) & test ({len(test_dates)}d) ...")
    X10_val_frozen, t_f_val = sandia_transfer.build_features_1min(val_frame, site=site)
    X10_test_frozen, t_f_test = sandia_transfer.build_features_1min(test_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))

    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)
    v1_ref = hv2.load_v1_reference(
        val_frame, val_events, test_frame, test_events, X10_test_frozen,
        site=site, freeze_dir=freeze_dir, budget=hv2.BUDGET,
    )

    # Precompute CUSUM subset index identically to sandia_learning_curve.py
    cusum_pairs = list(itertools.product(sandia_real_train.KAPPA_GRID_DENSE, sandia_real_train.H_GRID_DENSE))
    cusum_val_idx = sandia_learning_curve.PrecomputedCusumIndex(
        val_frame, val_events, t_f_val, seg_val, cusum_pairs
    )
    cusum_test_scores = {
        (k, hh): fast_test_scorer(sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, k, hh))
        for k, hh in cusum_pairs
    }
    pick_ora_c = sandia_real_train._pick_max_recall(list(cusum_test_scores.items()), hv2.BUDGET, target_cause=None)
    cusum_oracle = (
        (float(pick_ora_c[1]["recall"]),
         float(pick_ora_c[1]["recall_non_irradiance"]),
         float(pick_ora_c[1]["FA_per_day"]))
        if pick_ora_c is not None else (np.nan, np.nan, np.nan)
    )

    subsets = sandia_learning_curve.sample_day_subsets(val_dates, sizes=sizes, seeds=seeds)
    log(f"[Exp B] Evaluating {len(subsets)} subsets (sizes={sizes} + full val {len(val_dates)}d) ...")

    lc_rows = []
    fit_param_rows = []
    full_val_rows = []
    full_val_meta = {}

    variants = (
        ("B: Recal physics (u0,u1,C; v_cal)", True, "v_cal"),
        ("B-fixed-v: Recal physics (u0,u1,C; v=1.5)", True, "fixed_1p5"),
        ("B-nowind-fit: 2-param recal (u0,C; v=1.5)", False, "fixed_1p5"),
    )

    for si, (regime, rep, n_days, sub_days) in enumerate(subsets, 1):
        sub_mask = np.isin(dates_val_arr, sub_days)
        sub_frame = val_frame.loc[sub_mask].reset_index(drop=True)
        sub_ev = val_events[val_events["date_local"].isin(sub_days)].reset_index(drop=True)
        sub_spikes = int(((sub_ev["class"] == "spike") & sub_ev["valid"]).sum())
        sub_scorer = sandia_learning_curve.FastScorer1Min(sub_frame, sub_ev, sub_days)

        # Reference 1: CUSUM on exact same subset
        c_scored = cusum_val_idx.score_subset(sub_days)
        (bk, bh), c_val = sandia_learning_curve._pick_at_budget_with_fallback(c_scored, budget=hv2.BUDGET)
        c_test = cusum_test_scores[(bk, bh)]
        lc_rows.append(sandia_learning_curve._eval_record(
            "cold_start_recal", regime, rep, n_days, "CUSUM", sub_days, sub_spikes,
            f"kappa={bk:g},h={bh:g}", c_val, c_test, *cusum_oracle,
        ))

        # Reference 2: Cold-start NASIM-GBT with FROZEN Makkah physics on exact same subset
        n_set, n_val, n_test, n_ora = sandia_learning_curve._tune_cold_nasim_on_subset(
            sub_frame, X10_val_frozen[sub_mask], y_val[sub_mask], use_val[sub_mask], sub_scorer,
            X10_test_frozen, seg_test, fast_test_scorer,
            n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
        )
        lc_rows.append(sandia_learning_curve._eval_record(
            "cold_start_recal", regime, rep, n_days, "NASIM-GBT (frozen Makkah)", sub_days, sub_spikes,
            n_set, n_val, n_test, *n_ora,
        ))

        # Fit local thermal parameters once with wind (for primary & fixed-v) and once without wind
        fit_w = fit_local_thermal_params(sub_frame, use_wind_in_fit=True)
        fit_nw = fit_local_thermal_params(sub_frame, use_wind_in_fit=False)
        fit_param_rows.append({
            "regime": regime, "rep": int(rep), "n_days": int(n_days),
            "date_start": sub_days[0], "date_end": sub_days[-1],
            "fit_mode": "3param_with_wind", **fit_w,
        })
        fit_param_rows.append({
            "regime": regime, "rep": int(rep), "n_days": int(n_days),
            "date_start": sub_days[0], "date_end": sub_days[-1],
            "fit_mode": "2param_nowind", **fit_nw,
        })

        for v_label, use_w, v_mode in variants:
            fp = fit_w if use_w else fit_nw
            v_inf = fp["v_cal"] if v_mode == "v_cal" else config.CUSUM_WIND_CONST

            d_sub, s_sub, _ = recompute_thermal_residual_1min(
                sub_frame, c=fp["c"], u0=fp["u0"], u1=fp["u1"], v_const=v_inf
            )
            d_tst, s_tst, _ = recompute_thermal_residual_1min(
                test_frame, c=fp["c"], u0=fp["u0"], u1=fp["u1"], v_const=v_inf
            )
            X_sub_recal = replace_residual_columns(X10_val_frozen[sub_mask], d_sub, s_sub)
            X_tst_recal = replace_residual_columns(X10_test_frozen, d_tst, s_tst)

            r_set, r_val, r_test, r_ora = sandia_learning_curve._tune_cold_nasim_on_subset(
                sub_frame, X_sub_recal, y_val[sub_mask], use_val[sub_mask], sub_scorer,
                X_tst_recal, seg_test, fast_test_scorer,
                n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
            )
            lc_rows.append(sandia_learning_curve._eval_record(
                "cold_start_recal", regime, rep, n_days, v_label, sub_days, sub_spikes,
                r_set, r_val, r_test, *r_ora,
            ))

            # Full-val (N = len(val_dates)): also compute full timing, paired 95% CIs vs v1.0 & ESP32 cost
            if n_days == len(val_dates) and regime == "prefix":
                full_fit = hv2.select_and_fit_gbt_on_val(
                    sub_frame, sub_ev, X_sub_recal, y_val[sub_mask], use_val[sub_mask],
                    names=sandia_transfer.NAMES, n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
                )
                p_tst = sandia_real_train.predict_proba_booster(full_fit["booster"], X_tst_recal)
                ev_both = hv2.evaluate_prob_model_both_modes(
                    v_label, p_tst, full_fit["persist"], full_fit["val_thr"], full_fit["setting_str"],
                    test_frame, test_events, test_scorer, fast_test_scorer, v1_ref,
                    budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
                )
                extra_p = 4 if v_mode == "v_cal" else 3
                cost = hv2.estimate_gbt_cost(
                    full_fit["booster"], n_features=10, has_thermal_model=True,
                    extra_params=extra_p,
                    note="Thermal fit (u0,u1,C) runs offline on PC; ESP32 uses 3-4 updated constants.",
                )
                for mode in ("val_calibrated", "test_matched"):
                    row = ev_both[mode]["row"]
                    row["params"] = cost["params"]
                    row["flash_kib_est"] = cost["flash_kib"]
                    row["ops_per_inf_est"] = cost["ops_per_inference"]
                    row["esp32_feasible_est"] = cost["esp32_feasible"]
                    full_val_rows.append(row)
                full_val_meta[v_label] = {
                    "thermal_fit": fp,
                    "v_const_inference": float(v_inf),
                    "selected": {
                        "weighting": full_fit["weighting"],
                        "persist": full_fit["persist"],
                        "val_thr": full_fit["val_thr"],
                    },
                    "feature_importance": full_fit["feature_importance"],
                    "cost_estimate": cost,
                }

        if si % 5 == 0 or si == len(subsets):
            log(f"  [Exp B] subset {si}/{len(subsets)} done (last: {regime} N={n_days}, "
                f"u0={fit_w['u0']:.1f}, u1={fit_w['u1']:.2f}, C={fit_w['c']:.0f}, "
                f"v_cal={fit_w['v_cal']:.2f} m/s, RMSE {fit_w['fit_rmse_placeholder_c']:.2f}->{fit_w['fit_rmse_c']:.2f} C)")

    lc_df = pd.DataFrame(lc_rows)
    fit_df = pd.DataFrame(fit_param_rows)
    full_df = pd.DataFrame(full_val_rows)

    # Summarize learning curve identically to sandia_learning_curve.py
    sum_rows = []
    for (det, n_days), g in lc_df.groupby(["detector", "n_days"], sort=True):
        pref = g[g["regime"] == "prefix"]
        rand = g[g["regime"] == "random"]
        rec = {"detector": det, "n_days": int(n_days), "n_random": int(len(rand))}
        for col in ("test_recall_non_irradiance", "test_recall", "test_FA_per_day",
                    "test_oracle_02_recall_non_irradiance", "test_oracle_02_recall"):
            rec[f"prefix_{col}"] = float(pref[col].iloc[0]) if len(pref) else np.nan
            if len(rand):
                rec[f"rand_med_{col}"] = float(rand[col].median())
                rec[f"rand_min_{col}"] = float(rand[col].min())
                rec[f"rand_max_{col}"] = float(rand[col].max())
            else:
                for stat in ("med", "min", "max"):
                    rec[f"rand_{stat}_{col}"] = rec[f"prefix_{col}"]
        sum_rows.append(rec)
    sum_df = pd.DataFrame(sum_rows)

    lc_df.to_csv(out_dir / "exp_b_learning_curve_runs.csv", index=False)
    sum_df.to_csv(out_dir / "exp_b_learning_curve_summary.csv", index=False)
    fit_df.to_csv(out_dir / "exp_b_thermal_fits.csv", index=False)
    full_df.to_csv(out_dir / "exp_b_full_val_results.csv", index=False)

    payload = {
        "experiment": "B — Locally re-calibrated physics (u0, u1, C) for NASIM-GBT (SECONDARY, Sandia 2020)",
        "prereg_section": "§13.2 Experiment B",
        "full_val_results": full_val_rows,
        "full_val_models": full_val_meta,
        "learning_curve_summary": sum_rows,
        "prefix_thermal_fits": fit_df[
            (fit_df["regime"] == "prefix") & (fit_df["fit_mode"] == "3param_with_wind")
        ].to_dict(orient="records"),
    }
    (out_dir / "exp_b_recal_summary.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if docs_summary is not None:
        docs_summary = pathlib.Path(docs_summary)
        docs_summary.parent.mkdir(parents=True, exist_ok=True)
        docs_summary.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return {"runs": lc_df, "summary_df": sum_df, "fits": fit_df, "full_val": full_df, "summary": payload}


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Experiment B: Locally re-calibrated physics (§13.2)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--boot", type=int, default=hv2.BOOT_N)
    a = ap.parse_args()

    val_frame, val_events, test_frame, test_events, site = hv2.load_sandia_splits(a.nc)
    res = run_recal_experiment(
        val_frame, val_events, test_frame, test_events,
        site=site, out_dir=a.out, n_boot=a.boot,
    )
    print("\n=== EXPERIMENT B: THERMAL FITS ON CHRONOLOGICAL PREFIXES (3-PARAM WITH WIND) ===")
    fpref = res["fits"][(res["fits"]["regime"] == "prefix") & (res["fits"]["fit_mode"] == "3param_with_wind")]
    print(fpref[[
        "n_days", "u0", "u1", "c", "v_cal", "tau_min_at_vcal", "fit_rmse_placeholder_c", "fit_rmse_c"
    ]].to_string(index=False))

    print("\n=== EXPERIMENT B: LEARNING-CURVE COMPARISON (N = 7, 14, 30, 167) ===")
    scols = [
        "n_days", "detector",
        "prefix_test_recall_non_irradiance", "rand_med_test_recall_non_irradiance",
        "prefix_test_FA_per_day", "rand_med_test_FA_per_day",
        "prefix_test_oracle_02_recall_non_irradiance", "rand_med_test_oracle_02_recall_non_irradiance",
    ]
    print(res["summary_df"][scols].sort_values(["n_days", "detector"]).to_string(index=False))

    print("\n=== EXPERIMENT B: FULL-VAL (N = 167) RESULTS VS NASIM-GBT v1.0 ===")
    fcols = [
        "eval_mode", "model", "test_FA_per_day",
        "test_recall_non_irradiance", "diff_vs_v1_recall_non_irradiance",
        "diff_vs_v1_recall_non_irradiance_lo", "diff_vs_v1_recall_non_irradiance_hi",
        "test_recall", "alarm_to_peak_med_min", "frac_rise_rem_med",
    ]
    print(res["full_val"][fcols].to_string(index=False))


if __name__ == "__main__":
    main()
