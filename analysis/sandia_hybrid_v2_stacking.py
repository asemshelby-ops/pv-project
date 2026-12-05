"""Experiment D (docs/PREREGISTRATION.md §13.2): Stacking (10 NASIM features + OOF GRU score -> GBT).

SECONDARY ANALYSIS (Sandia test split reused). PC-only research; nothing exported to firmware.

For each of 5 independent seeds (`0, 1, 2, 3, 4`) of the base 10-min raw 5-channel `GRU`:
  1. Generate strictly out-of-fold 5-fold blocked whole-day probabilities `p_oof_gru` on `val`
     (`Feb 1 - Jul 16`, 167 days) and final `val`-trained probabilities `p_test_gru` on `test`
     (`Jul 17 - Dec 31`, 168 days), verifying bit-exact parity of `p_test_gru` with the
     5-seed raw GRU in `docs/DL_BENCHMARK_SANDIA.md`.
  2. Append `gru_score` as the 11th feature to the 10 `NASIM-GBT` features (`X11`).
  3. Train and calibrate a 50-tree ESP32-sized meta-`GBT` (`max_depth=4`, `num_leaves=15`,
     `min_child_samples=50`) via 5-fold blocked whole-day OOF CV on `val`, refit once on
     all `val` days, and evaluate once on `test` (both `val`-calibrated and `test`-matched
     `<= 0.20 FA/day`) with two-stage day+seed 95% CIs vs `NASIM-GBT v1.0` and vs raw GRU.
  4. Also run the exact same stacking pipeline in the `N = 14` day cold-start setting
     (prefix 5 seeds + 5 random subsets `100..104`) to test Decision Rule Criterion 2 (§13.4).
"""
import concurrent.futures
import json
import os
import pathlib
import time

import numpy as np
import pandas as pd

from analysis import (
    detection,
    dl_models,
    sandia_dl_multiseed,
    sandia_hybrid_v2_common as hv2,
    sandia_hybrid_v2_gru as exp_c,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_transfer,
)
from detect import gbt

DEFAULT_OUT = hv2.DEFAULT_OUT / "exp_d_stacking"
DOCS_SUMMARY = hv2.DOCS_OUT / "exp_d_stacking_summary.json"
EXP_C_RUNS_DIR = exp_c.DEFAULT_OUT / "runs"
RAW_5SEED_CACHE = sandia_dl_multiseed.DEFAULT_OUT / "runs"

NAMES_11 = list(sandia_transfer.NAMES) + ["gru_score"]
MODEL_STACK = "D: Stacking (NASIM + OOF GRU -> GBT)"


_SWDATA = {}


def _init_stack_worker(val_frame, val_events, y_val, use_val, seq5_val, v5_val, seq5_test, v5_test):
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    _SWDATA["val_frame"] = val_frame
    _SWDATA["val_events"] = val_events
    _SWDATA["y_val"] = y_val
    _SWDATA["use_val"] = use_val
    _SWDATA["seq5_val"] = seq5_val
    _SWDATA["v5_val"] = v5_val
    _SWDATA["seq5_test"] = seq5_test
    _SWDATA["v5_test"] = v5_test


def _run_raw_gru_task(task):
    tag, sub_days, seed, n_folds, epochs, batch_size, lr, weight_decay, patience, runs_dir = task
    t0 = time.perf_counter()
    vf = _SWDATA["val_frame"]
    ve = _SWDATA["val_events"]
    yv = _SWDATA["y_val"]
    uv = _SWDATA["use_val"]
    Xv_all = _SWDATA["seq5_val"]
    vv_all = _SWDATA["v5_val"]
    Xt = _SWDATA["seq5_test"]
    vt = _SWDATA["v5_test"]

    if sub_days is not None:
        mask = np.isin(vf["date"].to_numpy(), sub_days)
        sub_vf = vf.loc[mask].reset_index(drop=True)
        sub_ve = ve[ve["date_local"].isin(sub_days)].reset_index(drop=True)
        Xv, vv, y_sub, u_sub = Xv_all[mask], vv_all[mask], yv[mask], uv[mask]
    else:
        sub_vf, sub_ve, Xv, vv, y_sub, u_sub = vf, ve, Xv_all, vv_all, yv, uv

    qlog = (lambda *_: None) if sub_days is not None else (lambda msg: print(f"[{tag}] {msg}", flush=True))
    info = exp_c.select_gru_on_val(
        5, sub_vf, sub_ve, Xv, vv, y_sub, u_sub, Xt, vt,
        n_folds=n_folds, epochs=epochs, batch_size=batch_size,
        lr=lr, weight_decay=weight_decay, patience=patience, seed=seed,
        budget=hv2.BUDGET, log=qlog,
    )
    elapsed = time.perf_counter() - t0
    if runs_dir is not None:
        rdir = pathlib.Path(runs_dir)
        rdir.mkdir(parents=True, exist_ok=True)
        np.save(rdir / f"{tag}_p_oof.npy", info["p_oof"])
        np.save(rdir / f"{tag}_p_test.npy", info["p_test"])
        meta = {k: v for k, v in info.items() if k not in ("p_oof", "p_test")}
        meta["tag"] = tag
        meta["wall_seconds"] = round(float(elapsed), 2)
        (rdir / f"{tag}_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return tag, info, float(elapsed)


def _find_cached_gru(tag, expected_val_len, expected_test_len, search_dirs):
    for sdir in search_dirs:
        if sdir is None:
            continue
        rdir = pathlib.Path(sdir)
        mp = rdir / f"{tag}_meta.json"
        op = rdir / f"{tag}_p_oof.npy"
        tp = rdir / f"{tag}_p_test.npy"
        if mp.exists() and op.exists() and tp.exists():
            po = np.load(op)
            pt = np.load(tp)
            if len(po) == expected_val_len and len(pt) == expected_test_len:
                meta = json.loads(mp.read_text(encoding="utf-8"))
                meta["p_oof"] = po
                meta["p_test"] = pt
                return meta
    return None


def run_stacking_experiment(val_frame, val_events, test_frame, test_events,
                            site=None, freeze_dir=hv2.FREEZE_V1_DIR,
                            out_dir=DEFAULT_OUT, docs_summary=DOCS_SUMMARY,
                            exp_c_runs_dir=EXP_C_RUNS_DIR,
                            raw_5seed_cache=RAW_5SEED_CACHE,
                            seeds=hv2.SEEDS_5, run_n14=True,
                            small_seeds=sandia_learning_curve.COLD_SEEDS,
                            epochs=25, batch_size=512, lr=2e-3, weight_decay=1e-4,
                            patience=5, n_folds=hv2.N_OOF_FOLDS, n_boot=hv2.BOOT_N,
                            boot_seed=hv2.BOOT_SEED, workers=5, resume=True, log=print):
    """Run Experiment D: 5-seed OOF GRU + 10 NASIM features -> 50-tree GBT (+ N = 14 check)."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = out_dir / "gru_oof_runs"

    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())
    dates_val_arr = val_frame["date"].to_numpy()
    seg_test = test_frame["segment"].to_numpy()

    log(f"[Exp D] Computing 10 NASIM features + 5-ch causal windows on val ({len(val_dates)}d) & test ({len(test_dates)}d) ...")
    X10_val, _ = sandia_transfer.build_features_1min(val_frame, site=site)
    X10_test, _ = sandia_transfer.build_features_1min(test_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))

    seq5_val, v5_val = dl_models.build_causal_windows_1min(val_frame, lookback_min=10, site=site)
    seq5_test, v5_test = dl_models.build_causal_windows_1min(test_frame, lookback_min=10, site=site)

    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)
    v1_ref = hv2.load_v1_reference(
        val_frame, val_events, test_frame, test_events, X10_test,
        site=site, freeze_dir=freeze_dir, budget=hv2.BUDGET,
    )

    search_dirs = [runs_dir, exp_c_runs_dir] if resume else []
    gru_map = {}
    tasks = []

    # 1. Full val raw 5-ch GRU OOF + test scores for 5 seeds
    for s in seeds:
        s_int = int(s)
        tag = f"raw5_full_seed{s_int}"
        cached = _find_cached_gru(tag, len(val_frame), len(test_frame), search_dirs)
        if cached is not None:
            gru_map[tag] = cached
        else:
            tasks.append((tag, None, s_int, n_folds, epochs, batch_size, lr, weight_decay, patience, str(runs_dir)))

    # 2. Small-data N = 14 raw 5-ch GRU OOF + test scores (reuse Exp C cache when available!)
    n14_specs = []
    if run_n14 and len(val_dates) > 14:
        n14_subs = [
            sub for sub in sandia_learning_curve.sample_day_subsets(val_dates, sizes=(14,), seeds=small_seeds)
            if sub[2] == 14
        ]
        for regime, rep, n_days, sub_days in n14_subs:
            seed_list = list(seeds) if regime == "prefix" else [0]
            sub_len = int(np.isin(dates_val_arr, sub_days).sum())
            for s in seed_list:
                s_int = int(s)
                tag = f"raw5_n14_{regime}_rep{rep}_seed{s_int}"
                n14_specs.append((tag, regime, rep, n_days, sub_days, s_int))
                cached = _find_cached_gru(tag, sub_len, len(test_frame), search_dirs)
                if cached is not None:
                    gru_map[tag] = cached
                else:
                    tasks.append((tag, sub_days, s_int, n_folds, epochs, batch_size, lr, weight_decay, patience, str(runs_dir)))

    if tasks:
        log(f"[Exp D] Generating {len(tasks)} base raw-GRU OOF+test runs ({len(gru_map)} cached) with workers={workers} ...")
        t0 = time.perf_counter()
        if int(workers) > 1 and len(tasks) > 1:
            with concurrent.futures.ProcessPoolExecutor(
                max_workers=int(workers),
                initializer=_init_stack_worker,
                initargs=(val_frame, val_events, y_val, use_val, seq5_val, v5_val, seq5_test, v5_test),
            ) as ex:
                futs = [ex.submit(_run_raw_gru_task, t) for t in tasks]
                for done_i, fut in enumerate(concurrent.futures.as_completed(futs), 1):
                    tag, info, elapsed = fut.result()
                    gru_map[tag] = info
                    log(f"  [Exp D] ({done_i}/{len(tasks)}) DONE base GRU {tag} in {elapsed:.1f}s")
        else:
            _init_stack_worker(val_frame, val_events, y_val, use_val, seq5_val, v5_val, seq5_test, v5_test)
            for done_i, t in enumerate(tasks, 1):
                tag, info, elapsed = _run_raw_gru_task(t)
                gru_map[tag] = info
                log(f"  [Exp D] ({done_i}/{len(tasks)}) DONE base GRU {tag} in {elapsed:.1f}s")
        log(f"[Exp D] Base GRU generation finished in {time.perf_counter() - t0:.1f}s.")

    # Verify parity against dl_benchmark_sandia_5seed if cache exists
    parity_checks = {}
    for s in seeds:
        s_int = int(s)
        g_info = gru_map[f"raw5_full_seed{s_int}"]
        if raw_5seed_cache is not None:
            ref_npy = pathlib.Path(raw_5seed_cache) / f"gru_10_min_raw_seed{s_int}_p_test.npy"
            if ref_npy.exists():
                p_ref = np.load(ref_npy)
                if len(p_ref) == len(g_info["p_test"]):
                    ok = np.isfinite(p_ref) & np.isfinite(g_info["p_test"])
                    parity_checks[str(s_int)] = float(np.max(np.abs(g_info["p_test"][ok] - p_ref[ok])))

    # --- Train & evaluate 5-seed Stacking meta-GBT on full `val` -> `test` ---
    per_seed_rows = []
    meta_seed_info = {}
    eval_stack = {"val_calibrated": [], "test_matched": []}
    eval_raw = {"val_calibrated": [], "test_matched": []}
    cost_gru5 = hv2.estimate_gru_cost(in_ch=5, hidden_dim=32, head_dim=32, lookback=11)
    gbt_costs = []

    for s in seeds:
        s_int = int(s)
        g_info = gru_map[f"raw5_full_seed{s_int}"]
        p_oof_g = g_info["p_oof"]
        p_test_g = g_info["p_test"]

        X11_val = np.column_stack([X10_val, p_oof_g])
        X11_test = np.column_stack([X10_test, p_test_g])

        log(f"[Exp D] Training meta-GBT for GRU seed={s_int} (11 features, 5-fold blocked OOF CV) ...")
        mfit = hv2.select_and_fit_gbt_on_val(
            val_frame, val_events, X11_val, y_val, use_val, names=NAMES_11,
            n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
        )
        p_stack_test = sandia_real_train.predict_proba_booster(mfit["booster"], X11_test)
        gbt_cost_s = hv2.estimate_gbt_cost(mfit["booster"], n_features=11, has_thermal_model=True)
        stack_cost_s = hv2.estimate_stacking_cost(cost_gru5, gbt_cost_s)
        gbt_costs.append(gbt_cost_s)

        ev_st = hv2.evaluate_prob_model_both_modes(
            MODEL_STACK, p_stack_test, mfit["persist"], mfit["val_thr"], mfit["setting_str"],
            test_frame, test_events, test_scorer, fast_test_scorer, v1_ref,
            budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
        )
        # Also evaluate the paired base raw GRU for seed s for direct Stack minus Raw GRU comparison
        gsel = g_info["selected"]
        ev_rg = hv2.evaluate_prob_model_both_modes(
            exp_c.MODEL_RAW_GRU, p_test_g, int(gsel["persist"]), float(gsel["val_02_thr"]),
            f"w={gsel['weighting']},persist={gsel['persist']},p>={gsel['val_02_thr']:.3g}",
            test_frame, test_events, test_scorer, fast_test_scorer, v1_ref,
            budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
        )

        for mode in ("val_calibrated", "test_matched"):
            row = {"seed": s_int, **ev_st[mode]["row"]}
            row["params"] = stack_cost_s["params"]
            row["flash_kib_est"] = stack_cost_s["flash_kib"]
            row["ops_per_inf_est"] = stack_cost_s["ops_per_inference"]
            row["esp32_feasible_est"] = stack_cost_s["esp32_feasible"]
            per_seed_rows.append(row)
            eval_stack[mode].append((row, ev_st[mode]["pair"], ev_st[mode]["summary"]))
            eval_raw[mode].append((ev_rg[mode]["row"], ev_rg[mode]["pair"], ev_rg[mode]["summary"]))

        gru_imp = next((x for x in mfit["feature_importance"] if x["feature"] == "gru_score"), None)
        meta_seed_info[str(s_int)] = {
            "gru_selected": g_info["selected"],
            "meta_gbt_selected": {
                "weighting": mfit["weighting"],
                "persist": mfit["persist"],
                "val_thr": mfit["val_thr"],
                "val_FA_per_day": float(mfit["val_summary"]["FA_per_day"]),
                "val_recall": float(mfit["val_summary"]["recall"]),
                "val_recall_non_irradiance": float(mfit["val_summary"]["recall_non_irradiance"]),
            },
            "gru_score_gain_pct": gru_imp["gain_pct"] if gru_imp else np.nan,
            "feature_importance": mfit["feature_importance"],
            "cost_estimate": stack_cost_s,
        }

    # Aggregate across 5 seeds vs NASIM-GBT v1.0 + direct paired comparison Stack minus Raw GRU
    agg_rows = []
    stack_vs_raw = {}
    rep_stack_cost = hv2.estimate_stacking_cost(cost_gru5, gbt_costs[0])
    for mode in ("val_calibrated", "test_matched"):
        s_rows = [x[0] for x in eval_stack[mode]]
        s_pairs = [x[1] for x in eval_stack[mode]]
        s_summs = [x[2] for x in eval_stack[mode]]
        agg = hv2.aggregate_multiseed_vs_v1(
            MODEL_STACK, mode, s_rows, s_pairs, s_summs,
            v1_ref[mode]["pair"], v1_ref[mode]["summary"],
            budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
        )
        agg["params"] = rep_stack_cost["params"]
        agg["flash_kib_est"] = rep_stack_cost["flash_kib"]
        agg["ops_per_inf_est"] = rep_stack_cost["ops_per_inference"]
        agg["esp32_feasible_est"] = rep_stack_cost["esp32_feasible"]
        agg_rows.append(agg)

        # Direct paired comparison: Stacking minus Raw GRU (5-ch)
        pairs_st = s_pairs
        pairs_rg = [x[1] for x in eval_raw[mode]]
        summs_rg = [x[2] for x in eval_raw[mode]]
        preps_st = [sandia_transfer._prep_boot(*p) for p in pairs_st]
        preps_rg = [sandia_transfer._prep_boot(*p) for p in pairs_rg]
        n_days = preps_st[0]["n_days"]
        k_s = len(preps_st)
        keys = ("recall_non_irradiance", "recall", "FA_per_day")
        rng_d = np.random.default_rng(boot_seed)
        mat = {k: np.empty((n_boot, k_s), dtype=np.float64) for k in keys}
        for bi in range(n_boot):
            idx = rng_d.integers(0, n_days, n_days)
            for si in range(k_s):
                sst = sandia_transfer._eval_boot_draw(preps_st[si], idx, keys)
                srg = sandia_transfer._eval_boot_draw(preps_rg[si], idx, keys)
                for k in keys:
                    mat[k][bi, si] = sst[k] - srg[k]
        rng_s = np.random.default_rng(boot_seed + 1000003)
        s_idx = rng_s.integers(0, k_s, size=(n_boot, k_s))
        m_cmp = {}
        for k in keys:
            pt = float(np.mean([s_summs[i][k] - summs_rg[i][k] for i in range(k_s)]))
            day_d = np.nanmean(mat[k], axis=1)
            ds_d = np.nanmean(np.take_along_axis(mat[k], s_idx, axis=1), axis=1)
            m_cmp[k] = {
                "diff_mean": pt,
                "day_lo": float(np.nanpercentile(day_d, 2.5)),
                "day_hi": float(np.nanpercentile(day_d, 97.5)),
                "day_seed_lo": float(np.nanpercentile(ds_d, 2.5)),
                "day_seed_hi": float(np.nanpercentile(ds_d, 97.5)),
            }
        stack_vs_raw[mode] = m_cmp

    # --- N = 14 small-data stacking check ---
    n14_rows = []
    for tag, regime, rep, n_days, sub_days, s_int in n14_specs:
        sub_mask = np.isin(dates_val_arr, sub_days)
        sub_frame = val_frame.loc[sub_mask].reset_index(drop=True)
        sub_ev = val_events[val_events["date_local"].isin(sub_days)].reset_index(drop=True)
        g_info = gru_map[tag]

        X11_sub = np.column_stack([X10_val[sub_mask], g_info["p_oof"]])
        X11_test = np.column_stack([X10_test, g_info["p_test"]])

        mfit = hv2.select_and_fit_gbt_on_val(
            sub_frame, sub_ev, X11_sub, y_val[sub_mask], use_val[sub_mask],
            names=NAMES_11, n_folds=n_folds, seed=hv2.TRAIN_SEED, budget=hv2.BUDGET,
        )
        p_t = (
            sandia_real_train.predict_proba_booster(mfit["booster"], X11_test)
            if mfit["booster"] is not None else np.zeros(len(X11_test))
        )
        al_t = sandia_learning_curve.fast_alarm_rule_1min(p_t, mfit["val_thr"], seg_test, persist=mfit["persist"])
        sm_t = fast_test_scorer(al_t)
        ora_rec, ora_wl, ora_fa = sandia_learning_curve._oracle_test_at_budget(
            p_t, seg_test, fast_test_scorer, mfit["persist"], budget=hv2.BUDGET,
        )
        n14_rows.append({
            "model": MODEL_STACK,
            "n_days": int(n_days),
            "regime": regime,
            "rep": int(rep),
            "seed": int(s_int),
            "setting": mfit["setting_str"],
            "test_FA_per_day": float(sm_t["FA_per_day"]),
            "test_recall_non_irradiance": float(sm_t["recall_non_irradiance"]),
            "test_recall": float(sm_t["recall"]),
            "test_oracle_02_recall_non_irradiance": float(ora_wl),
            "test_oracle_02_recall": float(ora_rec),
            "test_oracle_02_FA_per_day": float(ora_fa),
        })

    per_seed_df = pd.DataFrame(per_seed_rows)
    agg_df = pd.DataFrame(agg_rows)
    n14_df = pd.DataFrame(n14_rows)

    n14_summary = {}
    if len(n14_df):
        pref = n14_df[n14_df["regime"] == "prefix"]
        rand = n14_df[n14_df["regime"] == "random"]
        n14_summary = {
            "n_prefix_seeds": int(len(pref)),
            "n_random_subsets": int(len(rand)),
            "prefix_mean_valcal_FA": float(pref["test_FA_per_day"].mean()),
            "prefix_mean_valcal_WL": float(pref["test_recall_non_irradiance"].mean()),
            "prefix_min_valcal_WL": float(pref["test_recall_non_irradiance"].min()),
            "prefix_max_valcal_WL": float(pref["test_recall_non_irradiance"].max()),
            "prefix_mean_valcal_all": float(pref["test_recall"].mean()),
            "prefix_mean_matched_WL": float(pref["test_oracle_02_recall_non_irradiance"].mean()),
            "prefix_mean_matched_all": float(pref["test_oracle_02_recall"].mean()),
            "rand_med_valcal_FA": float(rand["test_FA_per_day"].median()) if len(rand) else np.nan,
            "rand_med_valcal_WL": float(rand["test_recall_non_irradiance"].median()) if len(rand) else np.nan,
            "rand_min_valcal_WL": float(rand["test_recall_non_irradiance"].min()) if len(rand) else np.nan,
            "rand_max_valcal_WL": float(rand["test_recall_non_irradiance"].max()) if len(rand) else np.nan,
            "rand_med_valcal_all": float(rand["test_recall"].median()) if len(rand) else np.nan,
            "rand_med_matched_WL": float(rand["test_oracle_02_recall_non_irradiance"].median()) if len(rand) else np.nan,
            "rand_med_matched_all": float(rand["test_oracle_02_recall"].median()) if len(rand) else np.nan,
        }

    per_seed_df.to_csv(out_dir / "exp_d_stacking_per_seed.csv", index=False)
    agg_df.to_csv(out_dir / "exp_d_stacking_summary.csv", index=False)
    if len(n14_df):
        n14_df.to_csv(out_dir / "exp_d_stacking_n14.csv", index=False)

    payload = {
        "experiment": "D — Stacking: 10 NASIM features + OOF GRU score -> 50-tree GBT (5 seeds, SECONDARY, Sandia 2020)",
        "prereg_section": "§13.2 Experiment D",
        "seeds": [int(s) for s in seeds],
        "raw_gru_p_test_parity_max_diff": parity_checks,
        "full_val_summary": agg_rows,
        "full_val_per_seed": per_seed_rows,
        "stack_minus_raw5_paired": stack_vs_raw,
        "per_seed_meta": meta_seed_info,
        "n14_summary": n14_summary,
        "cost_estimate": rep_stack_cost,
    }
    (out_dir / "exp_d_stacking_summary.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if docs_summary is not None:
        docs_summary = pathlib.Path(docs_summary)
        docs_summary.parent.mkdir(parents=True, exist_ok=True)
        docs_summary.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return {
        "per_seed": per_seed_df,
        "summary_df": agg_df,
        "n14": n14_df,
        "summary": payload,
    }


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Experiment D: Stacking NASIM + OOF GRU -> GBT (§13.2)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--boot", type=int, default=hv2.BOOT_N)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--seeds", type=int, nargs="+", default=list(hv2.SEEDS_5))
    ap.add_argument("--no-resume", action="store_true")
    a = ap.parse_args()

    val_frame, val_events, test_frame, test_events, site = hv2.load_sandia_splits(a.nc)
    res = run_stacking_experiment(
        val_frame, val_events, test_frame, test_events,
        site=site, out_dir=a.out, seeds=tuple(a.seeds),
        epochs=a.epochs, n_boot=a.boot, workers=a.workers,
        resume=not a.no_resume,
    )
    cols = [
        "eval_mode", "model", "test_FA_per_day_mean",
        "test_recall_non_irradiance_mean", "diff_vs_v1_recall_non_irradiance_mean",
        "diff_vs_v1_recall_non_irradiance_day_seed_lo", "diff_vs_v1_recall_non_irradiance_day_seed_hi",
        "test_recall_mean", "alarm_to_peak_med_min_mean", "frac_rise_rem_med_mean",
        "alarm_to_peak_med_min_non_irradiance_mean", "frac_rise_rem_med_non_irradiance_mean",
    ]
    print("\n=== EXPERIMENT D: 5-SEED STACKING (NASIM + OOF GRU -> GBT) VS NASIM-GBT v1.0 ===")
    print(res["summary_df"][cols].to_string(index=False))
    print("\n=== EXPERIMENT D: DIRECT PAIRED DIFFERENCE (STACKING MINUS RAW 5-CH GRU) ===")
    print(json.dumps(res["summary"]["stack_minus_raw5_paired"], indent=2))
    print("\n=== EXPERIMENT D: N = 14 DAY COLD-START STACKING SUMMARY ===")
    print(json.dumps(res["summary"]["n14_summary"], indent=2))


if __name__ == "__main__":
    main()
