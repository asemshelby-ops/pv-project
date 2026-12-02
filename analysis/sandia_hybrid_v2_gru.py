"""Experiment C (docs/PREREGISTRATION.md §13.2): Physics-informed GRU (6-ch) on Sandia 2020.

SECONDARY ANALYSIS (Sandia test split reused). PC-only research; nothing exported to firmware.

Extends the existing 10-min raw `CausalGRUNet` (`5` zero-wind causal channels, `L = 11`:
`dT_win, T_excess, dT_1m, G_poa, cos_zenith`) with a 6th strictly causal zero-wind channel:
  * `cusum_d(t-10..t)`: per-minute thermal-model residual from the online first-order
    Faiman thermal model (`sim/thermal.py`, frozen Makkah parameters, identical to
    `sandia_transfer.py:build_features_1min`, `0.0` at segment step 0).

Runs:
  1. Full `val` (`167` days) -> `test` (`168` days) across 5 independent seeds (`0, 1, 2, 3, 4`)
     with whole-day AND two-stage day+seed paired 95% bootstrap CIs (`n = 2000`, `seed = 0`)
     vs frozen `NASIM-GBT v1.0` AND vs the 5-seed raw 5-ch `GRU` baseline.
  2. Small-data cold-start setting (`N = 14` and `N = 30` days, exact subsets from
     `analysis/sandia_learning_curve.py`: chronological prefix across 5 seeds `0-4` +
     5 random whole-day subsets `COLD_SEEDS = 100..104` at `seed = 0`) for BOTH
     Physics-informed GRU (6-ch) and baseline Raw GRU (5-ch), saving `p_oof`/`p_test`
     for downstream Experiment D (`N = 14` stacking check).
"""
import concurrent.futures
import json
import os
import pathlib
import time

import numpy as np
import pandas as pd

import config
from analysis import (
    detection,
    dl_models,
    sandia_dl_benchmark,
    sandia_dl_multiseed,
    sandia_hybrid_v2_common as hv2,
    sandia_hybrid_v2_recal as exp_b,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_transfer,
)
from detect import gbt

DEFAULT_OUT = hv2.DEFAULT_OUT / "exp_c_gru"
DOCS_SUMMARY = hv2.DOCS_OUT / "exp_c_gru_summary.json"
RAW_5SEED_CACHE = sandia_dl_multiseed.DEFAULT_OUT / "runs"
SMALL_N_SIZES = (14, 30)

PHYSICS_CHANNEL_NAMES = dl_models.RAW_CHANNEL_NAMES + ("cusum_d",)
MODEL_PHYS_GRU = "C: Physics-informed GRU (6-ch)"
MODEL_RAW_GRU = "GRU (10-min raw, 5-ch ref)"


def build_causal_windows_physics_1min(frame, lookback_min=10, site=None,
                                      c=config.HEAT_CAPACITY_J_K,
                                      u0=config.FAIMAN_U0,
                                      u1=config.FAIMAN_U1,
                                      v_const=config.CUSUM_WIND_CONST):
    """Build strictly causal, zero-wind 6-channel 1-min windows `(N, L, 6)`.

    Channels 0..4 are bit-identical to `dl_models.build_causal_windows_1min`.
    Channel 5 is `cusum_d(tau)` per minute from the online first-order Faiman thermal
    model (`0.0` at segment step 0, resetting cleanly at every `segment` boundary).
    Wind is never read.
    """
    win5, valid5 = dl_models.build_causal_windows_1min(frame, lookback_min=lookback_min, site=site)
    n = len(frame)
    L = int(lookback_min) + 1
    win6 = np.full((n, L, len(PHYSICS_CHANNEL_NAMES)), np.nan, dtype=np.float32)
    valid6 = np.zeros(n, dtype=bool)
    if n == 0:
        return win6, valid6

    _, _, d_all = exp_b.recompute_thermal_residual_1min(
        frame, c=c, u0=u0, u1=u1, v_const=v_const
    )
    seg = frame["segment"].to_numpy()
    splits = np.flatnonzero(seg[1:] != seg[:-1]) + 1
    starts = np.concatenate(([0], splits))
    ends = np.concatenate((splits, [n]))

    win6[:, :, :5] = win5
    for s, e in zip(starts, ends):
        m = e - s
        if m < L:
            continue
        sw_d = np.lib.stride_tricks.sliding_window_view(d_all[s:e], window_shape=L)
        dst_s = s + L - 1
        win6[dst_s:e, :, 5] = sw_d.astype(np.float32)

    valid6 = valid5 & np.isfinite(win6[:, :, 5]).all(axis=1)
    return win6, valid6


def _oof_gru_probabilities(in_ch, val_dates_col, X_val, valid_val, y_val, use_val,
                           weighting="none", n_folds=hv2.N_OOF_FOLDS, epochs=25,
                           batch_size=512, lr=2e-3, weight_decay=1e-4, patience=5,
                           seed=0, log=print):
    """Strict 5-fold blocked whole-day OOF CV matching `sandia_dl_benchmark._oof_dl_probabilities`."""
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

        # Small-N guard: if trailing inner early-stop slice has 0 positives, pick an inner
        # contiguous slice inside `tr_days` that contains >= 1 positive (never alters full val).
        if es_mask.any() and int(y_val[es_mask].sum()) == 0 and len(tr_days) > n_es:
            for start_i in range(len(tr_days) - n_es - 1, -1, -1):
                cand_es = tr_days[start_i:start_i + n_es]
                cand_mask = np.isin(val_dates_col, cand_es) & valid_val & use_val
                if cand_mask.any() and int(y_val[cand_mask].sum()) > 0:
                    es_days = cand_es
                    es_set = set(es_days)
                    fit_days = [d for d in tr_days if d not in es_set]
                    fit_mask = np.isin(val_dates_col, fit_days) & valid_val & use_val
                    es_mask = cand_mask
                    break

        mean, std = dl_models.fit_scaler(X_val, fit_mask)
        X_fit = dl_models.apply_scaler(X_val[fit_mask], mean, std)
        X_es = dl_models.apply_scaler(X_val[es_mask], mean, std) if es_mask.any() else None
        y_es = y_val[es_mask] if es_mask.any() else None

        net = dl_models.CausalGRUNet(in_ch=in_ch, hidden_dim=32, head_dim=32, seed=seed + fi)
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

        log(f"    [GRU in_ch={in_ch} | w={weighting} | seed={seed}] fold {fi + 1}/{k_folds}: "
            f"best_ep={info['best_epoch']}, val_loss={info['best_val_loss']:.4f}, t={info['train_seconds']:.1f}s")

    return p_oof, best_epochs, float(sum(fold_secs))


def select_gru_on_val(in_ch, val_frame, val_events, X_val, valid_val, y_val, use_val,
                      X_test, valid_test, n_folds=hv2.N_OOF_FOLDS, epochs=25,
                      batch_size=512, lr=2e-3, weight_decay=1e-4, patience=5,
                      seed=0, budget=hv2.BUDGET, log=print):
    """Select `(weighting, persist, p_thr)` strictly on `val` OOF, refit once, return `p_oof` & `p_test`."""
    val_dates_col = val_frame["date"].to_numpy()
    val_dates = sorted(val_frame["date"].unique())
    seg_val = val_frame["segment"].to_numpy()
    fast_val_scorer = sandia_learning_curve.FastScorer1Min(val_frame, val_events, val_dates)

    variants = []
    scored_store = {}
    ep_store = {}
    oof_store = {}
    oof_secs = 0.0

    for w_mode in sandia_real_train.GBT_WEIGHTINGS:
        p_oof, best_eps, secs = _oof_gru_probabilities(
            in_ch, val_dates_col, X_val, valid_val, y_val, use_val,
            weighting=w_mode, n_folds=n_folds, epochs=epochs,
            batch_size=batch_size, lr=lr, weight_decay=weight_decay, patience=patience,
            seed=seed, log=log,
        )
        oof_secs += secs
        ep_store[w_mode] = best_eps
        oof_store[w_mode] = p_oof
        for pers in sandia_real_train.GBT_PERSISTS:
            scored = [
                (thr, fast_val_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_oof, thr, seg_val, persist=pers)))
                for thr in sandia_real_train.P_GRID_DENSE
            ]
            scored_store[(w_mode, pers)] = scored
            p02 = sandia_learning_curve._pick_at_budget_with_fallback(scored, budget=budget)
            variants.append({
                "weighting": w_mode,
                "persist": int(pers),
                "median_best_epoch": int(round(float(np.median(best_eps)))),
                "val_02_thr": float(p02[0]),
                "val_02_FA_per_day": float(p02[1]["FA_per_day"]),
                "val_02_recall": float(p02[1]["recall"]),
                "val_02_recall_non_irradiance": float(p02[1]["recall_non_irradiance"]),
                "val_02_lead_min": float(p02[1]["lead_median_min"]),
            })

    def _vrank(r):
        fa = r["val_02_FA_per_day"] if np.isfinite(r["val_02_FA_per_day"]) else 1e9
        meets = 1 if fa <= budget + 1e-12 else 0
        rec = r["val_02_recall"] if np.isfinite(r["val_02_recall"]) else -1.0
        rnon = r["val_02_recall_non_irradiance"] if np.isfinite(r["val_02_recall_non_irradiance"]) else -1.0
        lead = r["val_02_lead_min"] if np.isfinite(r["val_02_lead_min"]) else -1e9
        return (meets, rec if meets else -fa, rnon, lead, -fa)

    best_var = max(variants, key=_vrank)
    chosen_w = best_var["weighting"]
    chosen_p = int(best_var["persist"])
    final_epochs = max(5, int(round(float(np.median(ep_store[chosen_w])))))
    p02_thr, p02_val_summ = sandia_learning_curve._pick_at_budget_with_fallback(
        scored_store[(chosen_w, chosen_p)], budget=budget
    )

    fit_all_mask = valid_val & use_val
    mean_all, std_all = dl_models.fit_scaler(X_val, fit_all_mask)
    X_fit_all = dl_models.apply_scaler(X_val[fit_all_mask], mean_all, std_all)
    final_net = dl_models.CausalGRUNet(in_ch=in_ch, hidden_dim=32, head_dim=32, seed=seed)
    final_info = dl_models.train_network(
        final_net, X_fit_all, y_val[fit_all_mask], None, None,
        weighting=chosen_w, epochs=final_epochs, batch_size=batch_size,
        lr=lr, weight_decay=weight_decay, patience=final_epochs, seed=seed,
    )

    p_test = np.full(len(X_test), np.nan, dtype=np.float64)
    X_test_sc = dl_models.apply_scaler(X_test[valid_test], mean_all, std_all)
    t0 = time.perf_counter()
    p_test[valid_test] = final_net.predict_proba(X_test_sc)
    infer_secs = time.perf_counter() - t0
    infer_ms_per_1k = 1000.0 * infer_secs / max(len(X_test_sc) / 1000.0, 1e-9)

    return {
        "in_ch": int(in_ch),
        "seed": int(seed),
        "selected": {
            "weighting": chosen_w,
            "persist": chosen_p,
            "final_epochs": final_epochs,
            "oof_best_epochs": ep_store[chosen_w],
            "val_02_thr": float(p02_thr),
            "val_02_FA_per_day": float(p02_val_summ["FA_per_day"]),
            "val_02_recall": float(p02_val_summ["recall"]),
            "val_02_recall_non_irradiance": float(p02_val_summ["recall_non_irradiance"]),
        },
        "oof_variants": variants,
        "complexity": {
            "n_params": final_net.n_params(),
            "weight_bytes_f32": final_net.weight_bytes_f32(),
            "oof_train_seconds": round(oof_secs, 2),
            "final_train_seconds": round(float(final_info["train_seconds"]), 2),
            "infer_ms_per_1k": round(float(infer_ms_per_1k), 3),
        },
        "p_oof": oof_store[chosen_w],
        "p_test": p_test,
    }


# --- Multiprocessing worker state ---------------------------------------------------------

_WDATA = {}


def _init_worker(val_frame, val_events, y_val, use_val,
                 seq5_val, v5_val, seq5_test, v5_test,
                 seq6_val, v6_val, seq6_test, v6_test):
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    _WDATA["val_frame"] = val_frame
    _WDATA["val_events"] = val_events
    _WDATA["y_val"] = y_val
    _WDATA["use_val"] = use_val
    _WDATA["seq5_val"] = seq5_val
    _WDATA["v5_val"] = v5_val
    _WDATA["seq5_test"] = seq5_test
    _WDATA["v5_test"] = v5_test
    _WDATA["seq6_val"] = seq6_val
    _WDATA["v6_val"] = v6_val
    _WDATA["seq6_test"] = seq6_test
    _WDATA["v6_test"] = v6_test


def _run_gru_task(task):
    """Run one (tag, in_ch, sub_days_or_None, seed, ...) GRU training job."""
    (tag, in_ch, sub_days, seed, n_folds, epochs, batch_size, lr, weight_decay, patience, runs_dir) = task
    t0 = time.perf_counter()
    vf = _WDATA["val_frame"]
    ve = _WDATA["val_events"]
    yv = _WDATA["y_val"]
    uv = _WDATA["use_val"]
    Xv_all = _WDATA["seq6_val"] if in_ch == 6 else _WDATA["seq5_val"]
    vv_all = _WDATA["v6_val"] if in_ch == 6 else _WDATA["v5_val"]
    Xt = _WDATA["seq6_test"] if in_ch == 6 else _WDATA["seq5_test"]
    vt = _WDATA["v6_test"] if in_ch == 6 else _WDATA["v5_test"]

    if sub_days is not None:
        mask = np.isin(vf["date"].to_numpy(), sub_days)
        sub_vf = vf.loc[mask].reset_index(drop=True)
        sub_ve = ve[ve["date_local"].isin(sub_days)].reset_index(drop=True)
        Xv, vv, y_sub, u_sub = Xv_all[mask], vv_all[mask], yv[mask], uv[mask]
    else:
        sub_vf, sub_ve, Xv, vv, y_sub, u_sub = vf, ve, Xv_all, vv_all, yv, uv

    quiet_log = (lambda *_: None) if sub_days is not None else (lambda msg: print(f"[{tag}] {msg}", flush=True))
    info = select_gru_on_val(
        in_ch, sub_vf, sub_ve, Xv, vv, y_sub, u_sub, Xt, vt,
        n_folds=n_folds, epochs=epochs, batch_size=batch_size,
        lr=lr, weight_decay=weight_decay, patience=patience, seed=seed,
        budget=hv2.BUDGET, log=quiet_log,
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


def _load_cached_task(runs_dir, tag, expected_test_len):
    rdir = pathlib.Path(runs_dir)
    mp = rdir / f"{tag}_meta.json"
    tp = rdir / f"{tag}_p_test.npy"
    op = rdir / f"{tag}_p_oof.npy"
    if mp.exists() and tp.exists() and op.exists():
        meta = json.loads(mp.read_text(encoding="utf-8"))
        pt = np.load(tp)
        po = np.load(op)
        if len(pt) == expected_test_len:
            meta["p_test"] = pt
            meta["p_oof"] = po
            return meta
    return None


def _load_cached_raw_5seed(seed, expected_test_len, cache_dir=RAW_5SEED_CACHE):
    """Reuse completed 5-seed raw GRU `p_test` + metadata from `out/dl_benchmark_sandia_5seed/runs/`."""
    cdir = pathlib.Path(cache_dir)
    mp = cdir / f"gru_10_min_raw_seed{int(seed)}_meta.json"
    tp = cdir / f"gru_10_min_raw_seed{int(seed)}_p_test.npy"
    if mp.exists() and tp.exists():
        meta = json.loads(mp.read_text(encoding="utf-8"))
        pt = np.load(tp)
        if len(pt) == expected_test_len:
            meta["p_test"] = pt
            return meta
    return None


def run_gru_experiment(val_frame, val_events, test_frame, test_events,
                       site=None, freeze_dir=hv2.FREEZE_V1_DIR,
                       out_dir=DEFAULT_OUT, docs_summary=DOCS_SUMMARY,
                       seeds=hv2.SEEDS_5, small_sizes=SMALL_N_SIZES,
                       small_seeds=sandia_learning_curve.COLD_SEEDS,
                       epochs=25, batch_size=512, lr=2e-3, weight_decay=1e-4,
                       patience=5, n_folds=hv2.N_OOF_FOLDS, n_boot=hv2.BOOT_N,
                       boot_seed=hv2.BOOT_SEED, workers=5, resume=True,
                       raw_5seed_cache=RAW_5SEED_CACHE, log=print):
    """Run Experiment C: 6-ch Physics-informed GRU (5 seeds full val + N=14, 30 small-data)."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = out_dir / "runs"

    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())
    seg_test = test_frame["segment"].to_numpy()

    log(f"[Exp C] Building 10 NASIM features + 5-ch & 6-ch causal windows on val ({len(val_dates)}d) & test ({len(test_dates)}d) ...")
    X10_test, _ = sandia_transfer.build_features_1min(test_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))

    seq5_val, v5_val = dl_models.build_causal_windows_1min(val_frame, lookback_min=10, site=site)
    seq5_test, v5_test = dl_models.build_causal_windows_1min(test_frame, lookback_min=10, site=site)
    seq6_val, v6_val = build_causal_windows_physics_1min(val_frame, lookback_min=10, site=site)
    seq6_test, v6_test = build_causal_windows_physics_1min(test_frame, lookback_min=10, site=site)

    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)
    v1_ref = hv2.load_v1_reference(
        val_frame, val_events, test_frame, test_events, X10_test,
        site=site, freeze_dir=freeze_dir, budget=hv2.BUDGET,
    )

    # Assemble all jobs: full val (5 seeds phys-GRU + raw-GRU if not cached) + small-N (14, 30)
    results_map = {}
    tasks = []

    def _enqueue(tag, in_ch, sub_days, s_int):
        if resume:
            cached = _load_cached_task(runs_dir, tag, len(test_frame))
            if cached is not None:
                results_map[tag] = cached
                return
        tasks.append((tag, in_ch, sub_days, s_int, n_folds, epochs, batch_size, lr, weight_decay, patience, str(runs_dir)))

    # 1. Full val: 5 seeds for 6-ch Physics-informed GRU
    for s in seeds:
        _enqueue(f"phys6_full_seed{int(s)}", 6, None, int(s))

    # 2. Full val reference: 5 seeds for 5-ch Raw GRU (reuse existing 5-seed cache if available)
    raw_full_runs = {}
    for s in seeds:
        s_int = int(s)
        c_raw = _load_cached_raw_5seed(s_int, len(test_frame), cache_dir=raw_5seed_cache) if raw_5seed_cache else None
        if c_raw is not None:
            raw_full_runs[s_int] = c_raw
        else:
            _enqueue(f"raw5_full_seed{s_int}", 5, None, s_int)

    # 3. Small-data N = 14, 30: prefix (5 seeds 0..4) + 5 random subsets (seed 0), BOTH 6-ch and 5-ch
    small_specs = []
    if small_sizes:
        all_sub = sandia_learning_curve.sample_day_subsets(val_dates, sizes=small_sizes, seeds=small_seeds)
        for regime, rep, n_days, sub_days in all_sub:
            if n_days not in small_sizes:
                continue
            seed_list = list(seeds) if regime == "prefix" else [0]
            for s in seed_list:
                s_int = int(s)
                for in_ch, pfx in ((6, "phys6"), (5, "raw5")):
                    tag = f"{pfx}_n{n_days}_{regime}_rep{rep}_seed{s_int}"
                    small_specs.append((tag, in_ch, regime, rep, n_days, sub_days, s_int))
                    _enqueue(tag, in_ch, sub_days, s_int)

    t_all = time.perf_counter()
    if tasks:
        log(f"[Exp C] Running {len(tasks)} GRU jobs ({len(results_map)} cached) with workers={workers} ...")
        if int(workers) > 1 and len(tasks) > 1:
            with concurrent.futures.ProcessPoolExecutor(
                max_workers=int(workers),
                initializer=_init_worker,
                initargs=(val_frame, val_events, y_val, use_val,
                          seq5_val, v5_val, seq5_test, v5_test,
                          seq6_val, v6_val, seq6_test, v6_test),
            ) as ex:
                futs = [ex.submit(_run_gru_task, t) for t in tasks]
                done_cnt = 0
                for fut in concurrent.futures.as_completed(futs):
                    tag, info, elapsed = fut.result()
                    results_map[tag] = info
                    done_cnt += 1
                    log(f"  [Exp C] ({done_cnt}/{len(tasks)}) DONE {tag} in {elapsed:.1f}s "
                        f"(w={info['selected']['weighting']}, p={info['selected']['persist']}, "
                        f"ep={info['selected']['final_epochs']}, thr={info['selected']['val_02_thr']:.3g})")
        else:
            _init_worker(val_frame, val_events, y_val, use_val,
                         seq5_val, v5_val, seq5_test, v5_test,
                         seq6_val, v6_val, seq6_test, v6_test)
            for idx_t, t in enumerate(tasks, 1):
                tag, info, elapsed = _run_gru_task(t)
                results_map[tag] = info
                log(f"  [Exp C] ({idx_t}/{len(tasks)}) DONE {tag} in {elapsed:.1f}s")

    for s in seeds:
        s_int = int(s)
        if s_int not in raw_full_runs:
            raw_full_runs[s_int] = results_map[f"raw5_full_seed{s_int}"]

    log(f"[Exp C] Training phase complete in {time.perf_counter() - t_all:.1f}s. Evaluating on test ...")

    # --- Evaluate full-val 5-seed models vs NASIM-GBT v1.0 (and 6-ch vs 5-ch) ---
    per_seed_rows = []
    agg_rows = []
    cost_phys6 = hv2.estimate_gru_cost(
        in_ch=6, hidden_dim=32, head_dim=32, lookback=11, has_thermal_model=True,
        note="6-ch GRU (5 raw + cusum_d); requires C99 float32 GRU runtime + existing Faiman thermal step.",
    )
    cost_raw5 = hv2.estimate_gru_cost(
        in_ch=5, hidden_dim=32, head_dim=32, lookback=11, has_thermal_model=False,
        note="5-ch raw GRU baseline; requires C99 float32 GRU runtime.",
    )

    model_runs = [
        (MODEL_PHYS_GRU, {int(s): results_map[f"phys6_full_seed{int(s)}"] for s in seeds}, cost_phys6),
        (MODEL_RAW_GRU, raw_full_runs, cost_raw5),
    ]
    eval_store = {}
    for mlabel, s_dict, cost in model_runs:
        eval_store[mlabel] = {"val_calibrated": [], "test_matched": []}
        for s in seeds:
            s_int = int(s)
            info = s_dict[s_int]
            sel = info["selected"]
            pers = int(sel["persist"])
            thr = float(sel["val_02_thr"])
            set_str = f"w={sel['weighting']},persist={pers},ep={sel['final_epochs']},p>={thr:.3g}"
            ev = hv2.evaluate_prob_model_both_modes(
                mlabel, info["p_test"], pers, thr, set_str,
                test_frame, test_events, test_scorer, fast_test_scorer, v1_ref,
                budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
            )
            for mode in ("val_calibrated", "test_matched"):
                row = {"seed": s_int, **ev[mode]["row"]}
                row["params"] = cost["params"]
                row["flash_kib_est"] = cost["flash_kib"]
                row["ops_per_inf_est"] = cost["ops_per_inference"]
                row["esp32_feasible_est"] = cost["esp32_feasible"]
                per_seed_rows.append(row)
                eval_store[mlabel][mode].append((row, ev[mode]["pair"], ev[mode]["summary"]))

        for mode in ("val_calibrated", "test_matched"):
            s_rows = [x[0] for x in eval_store[mlabel][mode]]
            s_pairs = [x[1] for x in eval_store[mlabel][mode]]
            s_summs = [x[2] for x in eval_store[mlabel][mode]]
            agg = hv2.aggregate_multiseed_vs_v1(
                mlabel, mode, s_rows, s_pairs, s_summs,
                v1_ref[mode]["pair"], v1_ref[mode]["summary"],
                budget=hv2.BUDGET, n_boot=n_boot, boot_seed=boot_seed,
            )
            agg["params"] = cost["params"]
            agg["flash_kib_est"] = cost["flash_kib"]
            agg["ops_per_inf_est"] = cost["ops_per_inference"]
            agg["esp32_feasible_est"] = cost["esp32_feasible"]
            agg_rows.append(agg)

    # Direct paired comparison: Physics-informed GRU (6-ch) minus Raw GRU (5-ch) on matched seeds
    phys_vs_raw = {}
    for mode in ("val_calibrated", "test_matched"):
        pairs_6 = [x[1] for x in eval_store[MODEL_PHYS_GRU][mode]]
        pairs_5 = [x[1] for x in eval_store[MODEL_RAW_GRU][mode]]
        summs_6 = [x[2] for x in eval_store[MODEL_PHYS_GRU][mode]]
        summs_5 = [x[2] for x in eval_store[MODEL_RAW_GRU][mode]]
        # Paired day-level bootstrap on seed-by-seed differences averaged over the K seeds
        preps6 = [sandia_transfer._prep_boot(*p) for p in pairs_6]
        preps5 = [sandia_transfer._prep_boot(*p) for p in pairs_5]
        n_days = preps6[0]["n_days"]
        k_s = len(preps6)
        keys = ("recall_non_irradiance", "recall", "FA_per_day")
        rng_d = np.random.default_rng(boot_seed)
        mat = {k: np.empty((n_boot, k_s), dtype=np.float64) for k in keys}
        for bi in range(n_boot):
            idx = rng_d.integers(0, n_days, n_days)
            for si in range(k_s):
                s6 = sandia_transfer._eval_boot_draw(preps6[si], idx, keys)
                s5 = sandia_transfer._eval_boot_draw(preps5[si], idx, keys)
                for k in keys:
                    mat[k][bi, si] = s6[k] - s5[k]
        rng_s = np.random.default_rng(boot_seed + 1000003)
        s_idx = rng_s.integers(0, k_s, size=(n_boot, k_s))
        mode_res = {}
        for k in keys:
            mean_pt = float(np.mean([summs_6[i][k] - summs_5[i][k] for i in range(k_s)]))
            day_d = np.nanmean(mat[k], axis=1)
            ds_d = np.nanmean(np.take_along_axis(mat[k], s_idx, axis=1), axis=1)
            mode_res[k] = {
                "diff_mean": mean_pt,
                "day_lo": float(np.nanpercentile(day_d, 2.5)),
                "day_hi": float(np.nanpercentile(day_d, 97.5)),
                "day_seed_lo": float(np.nanpercentile(ds_d, 2.5)),
                "day_seed_hi": float(np.nanpercentile(ds_d, 97.5)),
            }
        phys_vs_raw[mode] = mode_res

    # --- Evaluate small-data N = 14, 30 runs ---
    small_rows = []
    for tag, in_ch, regime, rep, n_days, sub_days, s_int in small_specs:
        info = results_map[tag]
        sel = info["selected"]
        pers = int(sel["persist"])
        thr = float(sel["val_02_thr"])
        al_val = sandia_learning_curve.fast_alarm_rule_1min(info["p_test"], thr, seg_test, persist=pers)
        sm_val = fast_test_scorer(al_val)
        ora_rec, ora_wl, ora_fa = sandia_learning_curve._oracle_test_at_budget(
            info["p_test"], seg_test, fast_test_scorer, pers, budget=hv2.BUDGET,
        )
        small_rows.append({
            "model": MODEL_PHYS_GRU if in_ch == 6 else MODEL_RAW_GRU,
            "in_ch": int(in_ch),
            "n_days": int(n_days),
            "regime": regime,
            "rep": int(rep),
            "seed": int(s_int),
            "date_start": sub_days[0],
            "date_end": sub_days[-1],
            "setting": f"w={sel['weighting']},p={pers},ep={sel['final_epochs']},thr={thr:.3g}",
            "train_FA_per_day": float(sel["val_02_FA_per_day"]),
            "train_recall_non_irradiance": float(sel["val_02_recall_non_irradiance"]),
            "test_FA_per_day": float(sm_val["FA_per_day"]),
            "test_recall_non_irradiance": float(sm_val["recall_non_irradiance"]),
            "test_recall": float(sm_val["recall"]),
            "test_F1": float(sm_val["F1"]),
            "test_oracle_02_recall_non_irradiance": float(ora_wl),
            "test_oracle_02_recall": float(ora_rec),
            "test_oracle_02_FA_per_day": float(ora_fa),
        })

    per_seed_df = pd.DataFrame(per_seed_rows)
    agg_df = pd.DataFrame(agg_rows)
    small_df = pd.DataFrame(small_rows)

    small_summary_rows = []
    if len(small_df):
        for (mname, n_days), g in small_df.groupby(["model", "n_days"], sort=True):
            pref = g[g["regime"] == "prefix"]
            rand = g[g["regime"] == "random"]
            rec = {
                "model": mname,
                "n_days": int(n_days),
                "n_prefix_seeds": int(len(pref)),
                "n_random_subsets": int(len(rand)),
            }
            for col in ("test_FA_per_day", "test_recall_non_irradiance", "test_recall",
                        "test_oracle_02_recall_non_irradiance", "test_oracle_02_recall"):
                rec[f"prefix_mean_{col}"] = float(pref[col].mean()) if len(pref) else np.nan
                rec[f"prefix_min_{col}"] = float(pref[col].min()) if len(pref) else np.nan
                rec[f"prefix_max_{col}"] = float(pref[col].max()) if len(pref) else np.nan
                rec[f"rand_med_{col}"] = float(rand[col].median()) if len(rand) else np.nan
                rec[f"rand_min_{col}"] = float(rand[col].min()) if len(rand) else np.nan
                rec[f"rand_max_{col}"] = float(rand[col].max()) if len(rand) else np.nan
            small_summary_rows.append(rec)
    small_sum_df = pd.DataFrame(small_summary_rows)

    per_seed_df.to_csv(out_dir / "exp_c_gru_per_seed.csv", index=False)
    agg_df.to_csv(out_dir / "exp_c_gru_summary.csv", index=False)
    if len(small_df):
        small_df.to_csv(out_dir / "exp_c_gru_small_n_runs.csv", index=False)
        small_sum_df.to_csv(out_dir / "exp_c_gru_small_n_summary.csv", index=False)

    payload = {
        "experiment": "C — Physics-informed GRU (6-ch: 5 raw + cusum_d, 5 seeds + N=14, 30) (SECONDARY, Sandia 2020)",
        "prereg_section": "§13.2 Experiment C",
        "seeds": [int(s) for s in seeds],
        "full_val_summary": agg_rows,
        "full_val_per_seed": per_seed_rows,
        "phys6_minus_raw5_paired": phys_vs_raw,
        "small_n_summary": small_summary_rows,
        "cost_estimates": {
            MODEL_PHYS_GRU: cost_phys6,
            MODEL_RAW_GRU: cost_raw5,
        },
    }
    (out_dir / "exp_c_gru_summary.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if docs_summary is not None:
        docs_summary = pathlib.Path(docs_summary)
        docs_summary.parent.mkdir(parents=True, exist_ok=True)
        docs_summary.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return {
        "per_seed": per_seed_df,
        "summary_df": agg_df,
        "small_runs": small_df,
        "small_summary": small_sum_df,
        "summary": payload,
    }


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Experiment C: Physics-informed GRU (§13.2)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--boot", type=int, default=hv2.BOOT_N)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--seeds", type=int, nargs="+", default=list(hv2.SEEDS_5))
    ap.add_argument("--no-resume", action="store_true")
    a = ap.parse_args()

    val_frame, val_events, test_frame, test_events, site = hv2.load_sandia_splits(a.nc)
    res = run_gru_experiment(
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
    print("\n=== EXPERIMENT C: 5-SEED PHYSICS-INFORMED GRU VS RAW GRU & NASIM-GBT v1.0 ===")
    print(res["summary_df"][cols].to_string(index=False))
    print("\n=== EXPERIMENT C: DIRECT PAIRED DIFFERENCE (PHYSICS 6-CH MINUS RAW 5-CH GRU) ===")
    print(json.dumps(res["summary"]["phys6_minus_raw5_paired"], indent=2))
    print("\n=== EXPERIMENT C: SMALL-DATA N = 14 AND N = 30 SUMMARY ===")
    print(res["small_summary"].to_string(index=False))


if __name__ == "__main__":
    main()
