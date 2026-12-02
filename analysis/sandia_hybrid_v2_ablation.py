"""Experiment A (docs/PREREGISTRATION.md §13.2): Physics ablation of NASIM-GBT on Sandia 2020.

SECONDARY ANALYSIS (Sandia test split reused). Exact §8 `sandia_real_train` 50-tree ESP32
recipe (5-fold blocked whole-day OOF CV on `val` Feb 1 - Jul 16, single test eval on
Jul 17 - Dec 31):
  * (A1) Full 10 features (reproduces frozen NASIM-GBT v1.0)
  * (A2) Without `cusum_d` and `cusum_S` (8 features; drops online thermal-model residual)
  * (A3) Without `cusum_d`, `cusum_S`, and `excess_per_g` (7 features; drops Faiman 1/U proxy too)

Also evaluates A1, A2, A3 on the exact `N = 14` day cold-start subsets from
`analysis/sandia_learning_curve.py` (1 chronological prefix + 5 random subsets `100..104`)
to check Decision Rule Criterion 2 (§13.4).
"""
import json
import pathlib

import numpy as np
import pandas as pd

from analysis import (
    detection,
    sandia_hybrid_v2_common as hv2,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_transfer,
)
from detect import gbt

DEFAULT_OUT = hv2.DEFAULT_OUT / "exp_a_ablation"
DOCS_SUMMARY = hv2.DOCS_OUT / "exp_a_ablation_summary.json"

ALL_10 = list(sandia_transfer.NAMES)
ABLATION_SPECS = (
    ("A1: Full 10 features (v1.0)", ALL_10, True),
    ("A2: No cusum_d/S (8 feat.)", [f for f in ALL_10 if f not in ("cusum_d", "cusum_S")], False),
    (
        "A3: No physics (7 feat.)",
        [f for f in ALL_10 if f not in ("cusum_d", "cusum_S", "excess_per_g")],
        False,
    ),
)


def _col_indices(feat_names):
    return [ALL_10.index(f) for f in feat_names]


def run_ablation_experiment(val_frame, val_events, test_frame, test_events,
                            site=None, freeze_dir=hv2.FREEZE_V1_DIR,
                            out_dir=DEFAULT_OUT, docs_summary=DOCS_SUMMARY,
                            n_folds=hv2.N_OOF_FOLDS, n_boot=hv2.BOOT_N,
                            boot_seed=hv2.BOOT_SEED, run_n14=True, log=print):
    """Run Experiment A (A1, A2, A3) on full `val` -> `test` plus `N = 14` cold-start check."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())

    log(f"[Exp A] Computing 10 1-min features on val ({len(val_dates)}d) and test ({len(test_dates)}d) ...")
    X10_val, _ = sandia_transfer.build_features_1min(val_frame, site=site)
    X10_test, _ = sandia_transfer.build_features_1min(test_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))

    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)
    v1_ref = hv2.load_v1_reference(
        val_frame, val_events, test_frame, test_events, X10_test,
        site=site, freeze_dir=freeze_dir, budget=hv2.BUDGET,
    )

    rows = []
    model_meta = {}
    v1_repro_max_dp = None

    for label, feat_names, has_thermal in ABLATION_SPECS:
        idx = _col_indices(feat_names)
        Xv = X10_val[:, idx]
        Xt = X10_test[:, idx]

        log(f"[Exp A] Training & selecting {label} ({len(feat_names)} features) via {n_folds}-fold OOF CV ...")
        fit = hv2.select_and_fit_gbt_on_val(
            val_frame, val_events, Xv, y_val, use_val, names=feat_names,
            n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
        )
        p_test = sandia_real_train.predict_proba_booster(fit["booster"], Xt)
        if label.startswith("A1:"):
            ok = np.isfinite(p_test) & np.isfinite(v1_ref["p_test"])
            v1_repro_max_dp = float(np.max(np.abs(p_test[ok] - v1_ref["p_test"][ok]))) if ok.any() else np.nan
            log(f"  [sanity] A1 vs frozen nasim-v1.0 max |dp| = {v1_repro_max_dp:.3e}")

        ev_both = hv2.evaluate_prob_model_both_modes(
            label, p_test, fit["persist"], fit["val_thr"], fit["setting_str"],
            test_frame, test_events, test_scorer, fast_test_scorer, v1_ref,
            budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
        )
        cost = hv2.estimate_gbt_cost(
            fit["booster"], n_features=len(feat_names),
            has_thermal_model=has_thermal,
            measured_v1=label.startswith("A1:") and (freeze_dir is not None),
        )

        for mode in ("val_calibrated", "test_matched"):
            r = ev_both[mode]["row"]
            r["n_features"] = len(feat_names)
            r["params"] = cost["params"]
            r["flash_kib_est"] = cost["flash_kib"]
            r["ops_per_inf_est"] = cost["ops_per_inference"]
            r["esp32_feasible_est"] = cost["esp32_feasible"]
            rows.append(r)

        model_meta[label] = {
            "features": feat_names,
            "selected": {
                "weighting": fit["weighting"],
                "persist": fit["persist"],
                "val_thr": fit["val_thr"],
                "val_FA_per_day": float(fit["val_summary"]["FA_per_day"]),
                "val_recall": float(fit["val_summary"]["recall"]),
                "val_recall_non_irradiance": float(fit["val_summary"]["recall_non_irradiance"]),
            },
            "oof_variants": fit["variants"],
            "feature_importance": fit["feature_importance"],
            "cost_estimate": cost,
        }

        r_v = ev_both["val_calibrated"]["row"]
        r_t = ev_both["test_matched"]["row"]
        log(f"  => {label}: val-cal WL={r_v['test_recall_non_irradiance']*100:.1f}% "
            f"(FA={r_v['test_FA_per_day']:.3f}, dWL={r_v['diff_vs_v1_recall_non_irradiance']*100:+.1f} pp "
            f"[{r_v['diff_vs_v1_recall_non_irradiance_lo']*100:+.1f}, {r_v['diff_vs_v1_recall_non_irradiance_hi']*100:+.1f}]); "
            f"test-matched WL={r_t['test_recall_non_irradiance']*100:.1f}% "
            f"(FA={r_t['test_FA_per_day']:.3f}, dWL={r_t['diff_vs_v1_recall_non_irradiance']*100:+.1f} pp "
            f"[{r_t['diff_vs_v1_recall_non_irradiance_lo']*100:+.1f}, {r_t['diff_vs_v1_recall_non_irradiance_hi']*100:+.1f}])")

    # Optional N = 14 day cold-start check (exact same subsets as sandia_learning_curve.py)
    n14_rows = []
    if run_n14 and len(val_dates) > 14:
        log("[Exp A] Running N = 14 day cold-start check (1 prefix + 5 random subsets) ...")
        n14_subsets = [
            s for s in sandia_learning_curve.sample_day_subsets(
                val_dates, sizes=(14,), seeds=sandia_learning_curve.COLD_SEEDS
            )
            if s[2] == 14
        ]
        dates_val_arr = val_frame["date"].to_numpy()
        seg_test = test_frame["segment"].to_numpy()

        for regime, rep, n_days, sub_days in n14_subsets:
            sub_mask = np.isin(dates_val_arr, sub_days)
            sub_frame = val_frame.loc[sub_mask].reset_index(drop=True)
            sub_ev = val_events[val_events["date_local"].isin(sub_days)].reset_index(drop=True)

            for label, feat_names, _ in ABLATION_SPECS:
                idx = _col_indices(feat_names)
                fit = hv2.select_and_fit_gbt_on_val(
                    sub_frame, sub_ev, X10_val[sub_mask][:, idx], y_val[sub_mask], use_val[sub_mask],
                    names=feat_names, n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
                )
                p_t = (
                    sandia_real_train.predict_proba_booster(fit["booster"], X10_test[:, idx])
                    if fit["booster"] is not None else np.zeros(len(X10_test))
                )
                al_t = sandia_learning_curve.fast_alarm_rule_1min(p_t, fit["val_thr"], seg_test, persist=fit["persist"])
                sm_t = fast_test_scorer(al_t)
                ora_rec, ora_wl, ora_fa = sandia_learning_curve._oracle_test_at_budget(
                    p_t, seg_test, fast_test_scorer, fit["persist"], budget=hv2.BUDGET,
                )
                n14_rows.append({
                    "model": label,
                    "regime": regime,
                    "rep": int(rep),
                    "n_days": int(n_days),
                    "setting": fit["setting_str"],
                    "test_FA_per_day": float(sm_t["FA_per_day"]),
                    "test_recall_non_irradiance": float(sm_t["recall_non_irradiance"]),
                    "test_recall": float(sm_t["recall"]),
                    "test_oracle_02_recall_non_irradiance": float(ora_wl),
                    "test_oracle_02_recall": float(ora_rec),
                    "test_oracle_02_FA_per_day": float(ora_fa),
                })

    res_df = pd.DataFrame(rows)
    n14_df = pd.DataFrame(n14_rows)
    res_df.to_csv(out_dir / "exp_a_ablation_results.csv", index=False)
    if len(n14_df):
        n14_df.to_csv(out_dir / "exp_a_ablation_n14.csv", index=False)

    n14_summary = {}
    if len(n14_df):
        for label, g in n14_df.groupby("model", sort=False):
            pref = g[g["regime"] == "prefix"].iloc[0]
            rand = g[g["regime"] == "random"]
            n14_summary[label] = {
                "prefix_valcal_FA": float(pref["test_FA_per_day"]),
                "prefix_valcal_WL": float(pref["test_recall_non_irradiance"]),
                "prefix_valcal_all": float(pref["test_recall"]),
                "prefix_matched_WL": float(pref["test_oracle_02_recall_non_irradiance"]),
                "prefix_matched_all": float(pref["test_oracle_02_recall"]),
                "rand_med_valcal_FA": float(rand["test_FA_per_day"].median()),
                "rand_med_valcal_WL": float(rand["test_recall_non_irradiance"].median()),
                "rand_min_valcal_WL": float(rand["test_recall_non_irradiance"].min()),
                "rand_max_valcal_WL": float(rand["test_recall_non_irradiance"].max()),
                "rand_med_valcal_all": float(rand["test_recall"].median()),
                "rand_med_matched_WL": float(rand["test_oracle_02_recall_non_irradiance"].median()),
                "rand_med_matched_all": float(rand["test_oracle_02_recall"].median()),
            }

    payload = {
        "experiment": "A — Physics ablation of NASIM-GBT (SECONDARY, Sandia 2020 test reused)",
        "prereg_section": "§13.2 Experiment A",
        "v1_reproduction_max_abs_dp": v1_repro_max_dp,
        "results": rows,
        "models": model_meta,
        "n14_summary": n14_summary,
    }
    (out_dir / "exp_a_ablation_summary.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if docs_summary is not None:
        docs_summary = pathlib.Path(docs_summary)
        docs_summary.parent.mkdir(parents=True, exist_ok=True)
        docs_summary.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return {"results": res_df, "n14": n14_df, "summary": payload}


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Experiment A: Physics ablation of NASIM-GBT (§13.2)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--boot", type=int, default=hv2.BOOT_N)
    a = ap.parse_args()

    val_frame, val_events, test_frame, test_events, site = hv2.load_sandia_splits(a.nc)
    res = run_ablation_experiment(
        val_frame, val_events, test_frame, test_events,
        site=site, out_dir=a.out, n_boot=a.boot,
    )
    cols = [
        "eval_mode", "model", "test_FA_per_day",
        "test_recall_non_irradiance", "diff_vs_v1_recall_non_irradiance",
        "diff_vs_v1_recall_non_irradiance_lo", "diff_vs_v1_recall_non_irradiance_hi",
        "test_recall", "alarm_to_peak_med_min", "frac_rise_rem_med",
        "alarm_to_peak_med_min_non_irradiance", "frac_rise_rem_med_non_irradiance",
        "params", "flash_kib_est", "ops_per_inf_est", "esp32_feasible_est",
    ]
    print("\n=== EXPERIMENT A: PHYSICS ABLATION OF NASIM-GBT (SANDIA 2020 TEST, SECONDARY) ===")
    print(res["results"][cols].to_string(index=False))
    print("\n=== EXPERIMENT A: N = 14 DAY COLD-START SUMMARY ===")
    print(json.dumps(res["summary"]["n14_summary"], indent=2))


if __name__ == "__main__":
    main()
