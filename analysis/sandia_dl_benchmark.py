"""Secondary PC-only deep-learning benchmark on Sandia 2020 (docs/PREREGISTRATION.md §12).

PC ONLY — nothing in this module is exported to C or integrated into ESP32 firmware.

Compares 4 strictly causal, zero-wind PC-only deep-learning models against frozen
`nasim-v1.0` `NASIM-GBT` (50 depth-4 trees) and `CUSUM` on the exact same Sandia 2020
split (`val` Feb 1 - Jul 16, 167 days; `test` Jul 17 - Dec 31, 168 days, 591 spikes):
  1. `MLP (10 NASIM features)`: 10 -> 64 -> 64 -> 32 -> 1
  2. `1D-CNN (10-min raw)`:     3-layer causal Conv1D (5->24->24->24, k=3, dil=1,2,2; RF=11)
  3. `GRU (10-min raw)`:        causal GRU (5->32) + [last, max] -> 32 -> 1
  4. `Dilated 1D-CNN (30-min)`: 3-layer causal Conv1D (5->24->24->24, k=3, dil=1,2,4; L=31)

Every DL model is trained & selected strictly on `val` (5-fold blocked whole-day OOF CV,
inner chronological 20% early-stopping split inside each training fold, `weighting ∈ {none, sqrt}`,
`persist ∈ {1, 2}`, `P_GRID_DENSE`), refit once on all `val` days for the median best epoch,
and evaluated once on `test` with 95% whole-day bootstrap CIs (`n = 2000`, `seed = 0`) and
paired differences vs both `NASIM-GBT` and `CUSUM`.
"""
import itertools
import json
import pathlib
import time

import lightgbm as lgb
import numpy as np
import pandas as pd

from analysis import (
    detection,
    dl_models,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_spikes,
    sandia_transfer,
)
from detect import gbt

DEFAULT_OUT = pathlib.Path("out/dl_benchmark_sandia")
FREEZE_V1_DIR = pathlib.Path("models/nasim_v1.0")
BUDGETS = (0.2, 0.5)
PRIMARY_BUDGET = 0.2
N_OOF_FOLDS = 5
SEED = 0


def _make_model(model_key, seed=SEED):
    if model_key == "MLP (10 NASIM features)":
        return dl_models.MLPNet(in_dim=10, hidden=(64, 64, 32), seed=seed)
    if model_key == "1D-CNN (10-min raw)":
        return dl_models.CausalConv1DNet(
            in_ch=5, channels=(24, 24, 24), kernel_size=3, dilations=(1, 2, 2), head_dim=32, seed=seed
        )
    if model_key == "GRU (10-min raw)":
        return dl_models.CausalGRUNet(in_ch=5, hidden_dim=32, head_dim=32, seed=seed)
    if model_key == "Dilated 1D-CNN (30-min raw)":
        return dl_models.CausalConv1DNet(
            in_ch=5, channels=(24, 24, 24), kernel_size=3, dilations=(1, 2, 4), head_dim=32, seed=seed
        )
    raise ValueError(f"unknown model_key: {model_key!r}")


MODEL_SPECS = (
    ("MLP (10 NASIM features)", "tab10", 10),
    ("1D-CNN (10-min raw)", "seq10", 10),
    ("GRU (10-min raw)", "seq10", 10),
    ("Dilated 1D-CNN (30-min raw)", "seq30", 30),
)


def _oof_dl_probabilities(model_key, val_dates_col, X_val, valid_val, y_val, use_val,
                          weighting="none", n_folds=N_OOF_FOLDS, epochs=25,
                          batch_size=512, lr=2e-3, weight_decay=1e-4, patience=5,
                          seed=SEED, log=print):
    """Strict 5-fold blocked whole-day OOF CV with inner chronological 20% early stopping."""
    days = sorted(np.unique(val_dates_col).tolist())
    k_folds = min(int(n_folds), len(days))
    folds = sandia_real_train.blocked_day_folds(days, n_folds=k_folds)
    p_oof = np.full(len(X_val), np.nan, dtype=np.float64)
    best_epochs = []
    fold_secs = []

    for fi, fold_days in enumerate(folds):
        is_hold = np.isin(val_dates_col, fold_days)
        tr_days = [d for d in days if d not in set(fold_days)]
        n_es = max(1, int(round(0.20 * len(tr_days))))
        es_days = tr_days[-n_es:]
        fit_days = tr_days[:-n_es] if len(tr_days) > n_es else tr_days

        fit_mask = np.isin(val_dates_col, fit_days) & valid_val & use_val
        es_mask = np.isin(val_dates_col, es_days) & valid_val & use_val
        hold_mask = is_hold & valid_val

        mean, std = dl_models.fit_scaler(X_val, fit_mask)
        X_fit = dl_models.apply_scaler(X_val[fit_mask], mean, std)
        X_es = dl_models.apply_scaler(X_val[es_mask], mean, std) if es_mask.any() else None
        y_es = y_val[es_mask] if es_mask.any() else None

        net = _make_model(model_key, seed=seed + fi)
        info = dl_models.train_network(
            net, X_fit, y_val[fit_mask], X_es, y_es,
            weighting=weighting, epochs=epochs, batch_size=batch_size,
            lr=lr, weight_decay=weight_decay, patience=patience, seed=seed + fi,
        )
        best_epochs.append(int(info["best_epoch"]))
        fold_secs.append(float(info["train_seconds"]))

        if hold_mask.any():
            X_h = dl_models.apply_scaler(X_val[hold_mask], mean, std)
            p_oof[hold_mask] = net.predict_proba(X_h)

        log(f"    [{model_key} | w={weighting}] fold {fi + 1}/{k_folds}: "
            f"best_ep={info['best_epoch']}, val_loss={info['best_val_loss']:.4f}, "
            f"t={info['train_seconds']:.1f}s")

    return p_oof, best_epochs, float(sum(fold_secs))


def _select_dl_on_val(model_key, val_frame, val_events, X_val, valid_val, y_val, use_val,
                      X_test, valid_test, n_folds=N_OOF_FOLDS, epochs=25,
                      batch_size=512, lr=2e-3, weight_decay=1e-4, patience=5,
                      seed=SEED, log=print):
    """Select `(weighting, persist, p_thr)` strictly on `val` OOF, refit once on `val`, score `test`."""
    val_dates_col = val_frame["date"].to_numpy()
    val_dates = sorted(val_frame["date"].unique())
    seg_val = val_frame["segment"].to_numpy()
    fast_val_scorer = sandia_learning_curve.FastScorer1Min(val_frame, val_events, val_dates)

    variants = []
    scored_store = {}
    ep_store = {}
    oof_secs = 0.0

    for w_mode in sandia_real_train.GBT_WEIGHTINGS:
        p_oof, best_eps, secs = _oof_dl_probabilities(
            model_key, val_dates_col, X_val, valid_val, y_val, use_val,
            weighting=w_mode, n_folds=n_folds, epochs=epochs,
            batch_size=batch_size, lr=lr, weight_decay=weight_decay, patience=patience,
            seed=seed, log=log,
        )
        oof_secs += secs
        ep_store[w_mode] = best_eps
        for pers in sandia_real_train.GBT_PERSISTS:
            scored = [
                (thr, fast_val_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_oof, thr, seg_val, persist=pers)))
                for thr in sandia_real_train.P_GRID_DENSE
            ]
            scored_store[(w_mode, pers)] = scored
            p02 = sandia_learning_curve._pick_at_budget_with_fallback(scored, budget=0.2)
            p05 = sandia_learning_curve._pick_at_budget_with_fallback(scored, budget=0.5)
            variants.append({
                "weighting": w_mode,
                "persist": int(pers),
                "median_best_epoch": int(round(float(np.median(best_eps)))),
                "val_02_thr": float(p02[0]),
                "val_02_FA_per_day": float(p02[1]["FA_per_day"]),
                "val_02_recall": float(p02[1]["recall"]),
                "val_02_recall_non_irradiance": float(p02[1]["recall_non_irradiance"]),
                "val_02_lead_min": float(p02[1]["lead_median_min"]),
                "val_05_thr": float(p05[0]),
                "val_05_recall": float(p05[1]["recall"]),
                "val_05_recall_non_irradiance": float(p05[1]["recall_non_irradiance"]),
            })

    def _vrank(r):
        fa = r["val_02_FA_per_day"] if np.isfinite(r["val_02_FA_per_day"]) else 1e9
        meets = 1 if fa <= PRIMARY_BUDGET + 1e-12 else 0
        rec = r["val_02_recall"] if np.isfinite(r["val_02_recall"]) else -1.0
        rnon = r["val_02_recall_non_irradiance"] if np.isfinite(r["val_02_recall_non_irradiance"]) else -1.0
        lead = r["val_02_lead_min"] if np.isfinite(r["val_02_lead_min"]) else -1e9
        return (meets, rec if meets else -fa, rnon, lead, -fa)

    best_var = max(variants, key=_vrank)
    chosen_w = best_var["weighting"]
    chosen_p = int(best_var["persist"])
    final_epochs = max(5, int(round(float(np.median(ep_store[chosen_w])))))
    chosen_scored = scored_store[(chosen_w, chosen_p)]
    frozen_thrs = {
        f"{b:g}": sandia_learning_curve._pick_at_budget_with_fallback(chosen_scored, budget=b)
        for b in BUDGETS
    }

    # Final single fit on ALL `val` days using median best epoch (zero test peeking!)
    fit_all_mask = valid_val & use_val
    mean_all, std_all = dl_models.fit_scaler(X_val, fit_all_mask)
    X_fit_all = dl_models.apply_scaler(X_val[fit_all_mask], mean_all, std_all)
    final_net = _make_model(model_key, seed=seed)
    final_info = dl_models.train_network(
        final_net, X_fit_all, y_val[fit_all_mask], None, None,
        weighting=chosen_w, epochs=final_epochs, batch_size=batch_size,
        lr=lr, weight_decay=weight_decay, patience=final_epochs, seed=seed,
    )

    # Single inference pass on `test` + latency measurement
    p_test = np.full(len(X_test), np.nan, dtype=np.float64)
    X_test_sc = dl_models.apply_scaler(X_test[valid_test], mean_all, std_all)
    t0 = time.perf_counter()
    p_test[valid_test] = final_net.predict_proba(X_test_sc)
    infer_secs = time.perf_counter() - t0
    infer_ms_per_1k = 1000.0 * infer_secs / max(len(X_test_sc) / 1000.0, 1e-9)

    log(f"  => [{model_key}] selected w={chosen_w}, persist={chosen_p}, final_ep={final_epochs}, "
        f"p02={frozen_thrs['0.2'][0]:.3g}, params={final_net.n_params():,}, "
        f"final_train={final_info['train_seconds']:.1f}s, infer={infer_ms_per_1k:.2f} ms/1k")

    return {
        "model": model_key,
        "selected": {
            "weighting": chosen_w,
            "persist": chosen_p,
            "final_epochs": final_epochs,
            "oof_best_epochs": ep_store[chosen_w],
            "val_02_thr": float(frozen_thrs["0.2"][0]),
            "val_02_FA_per_day": float(frozen_thrs["0.2"][1]["FA_per_day"]),
            "val_02_recall": float(frozen_thrs["0.2"][1]["recall"]),
            "val_02_recall_non_irradiance": float(frozen_thrs["0.2"][1]["recall_non_irradiance"]),
            "val_05_thr": float(frozen_thrs["0.5"][0]),
            "val_05_FA_per_day": float(frozen_thrs["0.5"][1]["FA_per_day"]),
            "val_05_recall": float(frozen_thrs["0.5"][1]["recall"]),
            "val_05_recall_non_irradiance": float(frozen_thrs["0.5"][1]["recall_non_irradiance"]),
        },
        "oof_variants": variants,
        "complexity": {
            "n_params": final_net.n_params(),
            "weight_bytes_f32": final_net.weight_bytes_f32(),
            "oof_train_seconds": round(oof_secs, 2),
            "final_train_seconds": round(float(final_info["train_seconds"]), 2),
            "infer_ms_per_1k": round(float(infer_ms_per_1k), 3),
        },
        "p_test": p_test,
    }


def _score_and_bootstrap_entry(model_name, eval_mode, budget, setting_str, alarms,
                               test_scorer, n_boot=2000, seed=SEED):
    summ, tbl, m = test_scorer(alarms)
    ci = sandia_transfer.fast_bootstrap(tbl, m, keys=sandia_real_train.BOOT_KEYS, n=n_boot, seed=seed)
    row = {
        "eval_mode": eval_mode,
        "budget_FA_per_day": float(budget),
        "model": model_name,
        "setting": setting_str,
        "test_FA_per_day": float(summ["FA_per_day"]),
        "test_FA_per_day_lo": float(ci["FA_per_day"][0]),
        "test_FA_per_day_hi": float(ci["FA_per_day"][1]),
        "test_FP": int(summ["FP"]),
        "test_recall_non_irradiance": float(summ["recall_non_irradiance"]),
        "test_recall_non_irradiance_lo": float(ci["recall_non_irradiance"][0]),
        "test_recall_non_irradiance_hi": float(ci["recall_non_irradiance"][1]),
        "test_recall_irradiance": float(summ["recall_irradiance"]),
        "test_recall_irradiance_lo": float(ci["recall_irradiance"][0]),
        "test_recall_irradiance_hi": float(ci["recall_irradiance"][1]),
        "test_recall_mixed": float(summ["recall_mixed"]),
        "test_recall_mixed_lo": float(ci["recall_mixed"][0]),
        "test_recall_mixed_hi": float(ci["recall_mixed"][1]),
        "test_recall": float(summ["recall"]),
        "test_recall_lo": float(ci["recall"][0]),
        "test_recall_hi": float(ci["recall"][1]),
        "test_precision": float(summ["precision"]),
        "test_F1": float(summ["F1"]),
        "test_F1_lo": float(ci["F1"][0]),
        "test_F1_hi": float(ci["F1"][1]),
        "test_lead_median_min_non_irradiance": float(summ["lead_median_min_non_irradiance"]),
        "test_lead_median_min": float(summ["lead_median_min"]),
        "test_delay_median_min": float(summ["delay_median_min"]),
    }
    return row, (tbl, m), summ


def _paired_rows_for_group(eval_mode, budget, details_map, summ_map, n_boot=2000, seed=SEED):
    out = []
    for ref_name in ("NASIM-GBT", "CUSUM"):
        if ref_name not in details_map:
            continue
        ref_pair = details_map[ref_name]
        ref_summ = summ_map[ref_name]
        for mname, mpair in details_map.items():
            if mname == ref_name:
                continue
            diff = sandia_transfer.fast_bootstrap_difference(
                mpair, ref_pair, keys=sandia_real_train.PAIR_KEYS, n=n_boot, seed=seed
            )
            prow = {
                "eval_mode": eval_mode,
                "budget_FA_per_day": float(budget),
                "model": mname,
                "reference": ref_name,
            }
            for k in sandia_real_train.PAIR_KEYS:
                prow[f"diff_{k}"] = float(summ_map[mname][k] - ref_summ[k])
                prow[f"diff_{k}_lo"] = float(diff[k][1])
                prow[f"diff_{k}_hi"] = float(diff[k][2])
            out.append(prow)
    return out


def run_dl_benchmark(val_frame, val_events, test_frame, test_events,
                     site=None, freeze_dir=FREEZE_V1_DIR, out_dir=DEFAULT_OUT,
                     model_specs=MODEL_SPECS, epochs=25, batch_size=512,
                     lr=2e-3, weight_decay=1e-4, patience=5, n_folds=N_OOF_FOLDS,
                     n_boot=2000, seed=SEED, log=print):
    """Run the full PC-only Sandia DL benchmark vs frozen NASIM-GBT and CUSUM."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())

    log("[DL benchmark] Building 10 NASIM features and 10-min / 30-min zero-wind causal windows ...")
    X10_val, t_f_val = sandia_transfer.build_features_1min(val_frame, site=site)
    X10_test, t_f_test = sandia_transfer.build_features_1min(test_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    valid10_val = np.isfinite(X10_val).all(axis=1)
    valid10_test = np.isfinite(X10_test).all(axis=1)

    seq10_val, vseq10_val = dl_models.build_causal_windows_1min(val_frame, lookback_min=10, site=site)
    seq10_test, vseq10_test = dl_models.build_causal_windows_1min(test_frame, lookback_min=10, site=site)
    seq30_val, vseq30_val = dl_models.build_causal_windows_1min(val_frame, lookback_min=30, site=site)
    seq30_test, vseq30_test = dl_models.build_causal_windows_1min(test_frame, lookback_min=30, site=site)

    inputs_map = {
        "tab10": (X10_val.astype(np.float32), valid10_val, X10_test.astype(np.float32), valid10_test),
        "seq10": (seq10_val, vseq10_val, seq10_test, vseq10_test),
        "seq30": (seq30_val, vseq30_val, seq30_test, vseq30_test),
    }

    seg_val = val_frame["segment"].to_numpy()
    seg_test = test_frame["segment"].to_numpy()
    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)

    # Load frozen `nasim-v1.0` NASIM-GBT & CUSUM (or train on val_frame if freeze_dir is None for synthetic unit test)
    if freeze_dir is not None and (pathlib.Path(freeze_dir) / "nasim_gbt_real_sandia.txt").exists():
        frz = json.loads((pathlib.Path(freeze_dir) / "frozen_val_selections.json").read_text(encoding="utf-8"))
        nasim_booster = lgb.Booster(model_file=str(pathlib.Path(freeze_dir) / "nasim_gbt_real_sandia.txt"))
        nasim_pers = int(frz["nasim_selected"]["persist"])
        nasim_val_thrs = {
            f"{b:g}": float(frz["selections_overall"][f"{b:g}"][sandia_transfer.NASIM_NAME]["setting"])
            for b in BUDGETS
        }
        cusum_val_cfgs = {
            f"{b:g}": tuple(float(x) for x in frz["selections_overall"][f"{b:g}"][sandia_transfer.CUSUM_NAME]["setting"])
            for b in BUDGETS
        }
    else:
        # Synthetic unit-test fallback: train on `val_frame` directly
        clf_n = sandia_learning_curve._train_gbt_subset(X10_val, y_val, use_val, weighting="none", seed=seed)
        nasim_booster = clf_n.booster_
        nasim_pers = 2
        nasim_val_thrs = {"0.2": 0.80, "0.5": 0.65}
        cusum_val_cfgs = {"0.2": (0.22, 1.5), "0.5": (0.18, 1.4)}

    t0 = time.perf_counter()
    p_nasim_test = sandia_real_train.predict_proba_booster(nasim_booster, X10_test)
    nasim_infer_ms_1k = 1000.0 * (time.perf_counter() - t0) / max(valid10_test.sum() / 1000.0, 1e-9)

    # Train & tune all PC-only DL architectures strictly on `val`
    dl_results = {}
    for mkey, rep_kind, _ in model_specs:
        Xv, vv, Xt, vt = inputs_map[rep_kind]
        log(f"\n[DL benchmark] Running 5-fold blocked OOF CV on val for {mkey} ...")
        dl_results[mkey] = _select_dl_on_val(
            mkey, val_frame, val_events, Xv, vv, y_val, use_val, Xt, vt,
            n_folds=n_folds, epochs=epochs, batch_size=batch_size,
            lr=lr, weight_decay=weight_decay, patience=patience, seed=seed, log=log,
        )

    # Evaluate on `test`: (a) val-calibrated operating points AND (b) exact test-matched FAR curves
    all_rows = []
    paired_rows = []
    curve_rows = []

    # Precompute test sweep curves for NASIM-GBT, CUSUM, and every DL model
    prob_models = {"NASIM-GBT": (p_nasim_test, nasim_pers)}
    for mkey, info in dl_results.items():
        prob_models[mkey] = (info["p_test"], int(info["selected"]["persist"]))

    test_curves_map = {}
    for mname, (p_arr, pers) in prob_models.items():
        scored = [
            (thr, fast_test_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_arr, thr, seg_test, persist=pers)))
            for thr in sandia_real_train.P_GRID_DENSE
        ]
        test_curves_map[mname] = scored
        for thr, s in scored:
            curve_rows.append({
                "model": mname, "setting": f"p>={thr:.3g},persist={pers}",
                "test_FA_per_day": s["FA_per_day"],
                "test_recall_non_irradiance": s["recall_non_irradiance"],
                "test_recall_irradiance": s["recall_irradiance"],
                "test_recall_mixed": s["recall_mixed"],
                "test_recall": s["recall"],
                "test_F1": s["F1"],
            })

    cusum_pairs = list(itertools.product(sandia_real_train.KAPPA_GRID_DENSE, sandia_real_train.H_GRID_DENSE))
    cusum_scored_test = []
    for k, hh in cusum_pairs:
        al = sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, k, hh)
        s = fast_test_scorer(al)
        cusum_scored_test.append(((k, hh), s))
        curve_rows.append({
            "model": "CUSUM", "setting": f"kappa={k:g},h={hh:g}",
            "test_FA_per_day": s["FA_per_day"],
            "test_recall_non_irradiance": s["recall_non_irradiance"],
            "test_recall_irradiance": s["recall_irradiance"],
            "test_recall_mixed": s["recall_mixed"],
            "test_recall": s["recall"],
            "test_F1": s["F1"],
        })

    # Mode 1: Strict val-calibrated operating points at target 0.20 & 0.50 FA/day
    for b in BUDGETS:
        b_key = f"{b:g}"
        det_map, sum_map = {}, {}

        # NASIM-GBT
        al_n = sandia_transfer.alarm_rule_1min(p_nasim_test, nasim_val_thrs[b_key], seg_test, persist=nasim_pers)
        r, dp, sm = _score_and_bootstrap_entry(
            "NASIM-GBT", "val_calibrated", b, f"persist={nasim_pers},p>={nasim_val_thrs[b_key]:.3g}",
            al_n, test_scorer, n_boot=n_boot, seed=seed,
        )
        all_rows.append(r); det_map["NASIM-GBT"] = dp; sum_map["NASIM-GBT"] = sm

        # CUSUM
        ck, ch = cusum_val_cfgs[b_key]
        al_c = sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, ck, ch)
        r, dp, sm = _score_and_bootstrap_entry(
            "CUSUM", "val_calibrated", b, f"kappa={ck:g},h={ch:g}",
            al_c, test_scorer, n_boot=n_boot, seed=seed,
        )
        all_rows.append(r); det_map["CUSUM"] = dp; sum_map["CUSUM"] = sm

        # DL models
        for mkey, info in dl_results.items():
            sel = info["selected"]
            thr = sel["val_02_thr"] if b_key == "0.2" else sel["val_05_thr"]
            pers = int(sel["persist"])
            al_d = sandia_transfer.alarm_rule_1min(info["p_test"], thr, seg_test, persist=pers)
            r, dp, sm = _score_and_bootstrap_entry(
                mkey, "val_calibrated", b,
                f"w={sel['weighting']},persist={pers},ep={sel['final_epochs']},p>={thr:.3g}",
                al_d, test_scorer, n_boot=n_boot, seed=seed,
            )
            all_rows.append(r); det_map[mkey] = dp; sum_map[mkey] = sm

        paired_rows.extend(_paired_rows_for_group("val_calibrated", b, det_map, sum_map, n_boot=n_boot, seed=seed))

    # Mode 2: Exact test-matched <= 0.20 and <= 0.50 FA/day diagnostic (removes threshold drift)
    for b in BUDGETS:
        det_map, sum_map = {}, {}
        for mname, (p_arr, pers) in prob_models.items():
            pick = sandia_learning_curve._pick_at_budget_with_fallback(test_curves_map[mname], budget=b)
            thr = float(pick[0])
            al = sandia_transfer.alarm_rule_1min(p_arr, thr, seg_test, persist=pers)
            r, dp, sm = _score_and_bootstrap_entry(
                mname, "test_matched_oracle_far", b, f"persist={pers},p>={thr:.3g}",
                al, test_scorer, n_boot=n_boot, seed=seed,
            )
            all_rows.append(r); det_map[mname] = dp; sum_map[mname] = sm

        pick_c = sandia_learning_curve._pick_at_budget_with_fallback(cusum_scored_test, budget=b)
        ck, ch = pick_c[0]
        al_c = sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, ck, ch)
        r, dp, sm = _score_and_bootstrap_entry(
            "CUSUM", "test_matched_oracle_far", b, f"kappa={ck:g},h={ch:g}",
            al_c, test_scorer, n_boot=n_boot, seed=seed,
        )
        all_rows.append(r); det_map["CUSUM"] = dp; sum_map["CUSUM"] = sm

        paired_rows.extend(_paired_rows_for_group("test_matched_oracle_far", b, det_map, sum_map, n_boot=n_boot, seed=seed))

    res_df = pd.DataFrame(all_rows)
    paired_df = pd.DataFrame(paired_rows)
    curves_df = pd.DataFrame(curve_rows)
    res_df.to_csv(out_dir / "test_dl_results.csv", index=False)
    paired_df.to_csv(out_dir / "test_dl_paired.csv", index=False)
    curves_df.to_csv(out_dir / "test_dl_curves.csv", index=False)

    complexity = {
        "NASIM-GBT": {
            "n_params": "50 depth-4 trees (678 splits, 728 leaves)",
            "weight_bytes_f32": 38137,  # Xtensa flash .text
            "oof_train_seconds": None,
            "final_train_seconds": None,
            "infer_ms_per_1k": round(float(nasim_infer_ms_1k), 3),
            "esp32_deployable": True,
        },
        "CUSUM": {
            "n_params": 2,
            "weight_bytes_f32": 8,
            "oof_train_seconds": 0.0,
            "final_train_seconds": 0.0,
            "infer_ms_per_1k": 0.1,
            "esp32_deployable": True,
        },
        **{
            mkey: {**info["complexity"], "esp32_deployable": False}
            for mkey, info in dl_results.items()
        },
    }
    summary = {
        "secondary_analysis_note": (
            "PC-only secondary DL benchmark on Sandia 2020 (docs/PREREGISTRATION.md §12). "
            "No DL model goes into ESP32 firmware."
        ),
        "val_dates": [val_dates[0], val_dates[-1], len(val_dates)],
        "test_dates": [test_dates[0], test_dates[-1], len(test_dates)],
        "dl_selected_on_val": {k: v["selected"] for k, v in dl_results.items()},
        "dl_oof_variants": {k: v["oof_variants"] for k, v in dl_results.items()},
        "complexity": complexity,
    }
    (out_dir / "dl_benchmark_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return {"results": res_df, "paired": paired_df, "curves": curves_df, "summary": summary}


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Sandia 2020 PC-only DL benchmark (§12)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--boot", type=int, default=2000)
    a = ap.parse_args()

    df = sandia_ingest.read_sandia(a.nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    parts = sandia_transfer.split_chronological_halves(frame["date"].unique())
    val_frame = frame[frame["date"].isin(parts["val"])].reset_index(drop=True)
    val_frame.attrs["site"] = df.attrs["site"]
    val_events = ev[ev["date_local"].isin(parts["val"])].reset_index(drop=True)
    test_frame = frame[frame["date"].isin(parts["test"])].reset_index(drop=True)
    test_frame.attrs["site"] = df.attrs["site"]
    test_events = ev[ev["date_local"].isin(parts["test"])].reset_index(drop=True)

    res = run_dl_benchmark(
        val_frame, val_events, test_frame, test_events,
        site=df.attrs["site"], out_dir=a.out, epochs=a.epochs, n_boot=a.boot,
    )
    cols = [
        "eval_mode", "budget_FA_per_day", "model", "test_FA_per_day",
        "test_recall_non_irradiance", "test_recall_non_irradiance_lo", "test_recall_non_irradiance_hi",
        "test_recall", "test_recall_irradiance", "test_recall_mixed", "test_F1", "test_lead_median_min",
    ]
    print("\n=== PC-ONLY DL BENCHMARK RESULTS ON SANDIA 2020 TEST ===")
    print(res["results"][cols].to_string(index=False))
    pcols = [
        "eval_mode", "budget_FA_per_day", "model", "reference",
        "diff_recall_non_irradiance", "diff_recall_non_irradiance_lo", "diff_recall_non_irradiance_hi",
        "diff_recall", "diff_recall_lo", "diff_recall_hi", "diff_FA_per_day",
    ]
    print("\n=== PAIRED DIFFERENCES (DL MINUS NASIM-GBT / CUSUM, 95% DAY-BOOTSTRAP CI) ===")
    print(res["paired"][pcols].to_string(index=False))
    print("\n=== MODEL COMPLEXITY & PC RUNTIME ===")
    print(json.dumps(res["summary"]["complexity"], indent=2))


if __name__ == "__main__":
    main()
