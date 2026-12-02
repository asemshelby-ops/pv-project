"""5-seed re-run (seeds 0-4) of the Sandia 2020 PC-only DL benchmark (§12).

Re-runs `1D-CNN (10-min raw)` and `GRU (10-min raw)` with seeds `0, 1, 2, 3, 4`
using the EXACT same data split, zero-wind 10-min causal windows, val-only 5-fold
blocked whole-day OOF CV, FA/day budgets (`0.20`, `0.50`), frozen `nasim-v1.0`
reference, and whole-day paired bootstrap evaluation code (`n = 2000`, `seed = 0`)
as `analysis/sandia_dl_benchmark.py` / `docs/DL_BENCHMARK_SANDIA.md`.

PC ONLY — nothing in this module is exported to C or integrated into firmware.
"""
import concurrent.futures
import itertools
import json
import pathlib
import time
import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd

from analysis import (
    detection,
    dl_models,
    sandia_dl_benchmark,
    sandia_ingest,
    sandia_learning_curve,
    sandia_real_train,
    sandia_spikes,
    sandia_transfer,
)
from detect import gbt

DEFAULT_OUT = pathlib.Path("out/dl_benchmark_sandia_5seed")
FREEZE_V1_DIR = sandia_dl_benchmark.FREEZE_V1_DIR
BUDGETS = sandia_dl_benchmark.BUDGETS
N_OOF_FOLDS = sandia_dl_benchmark.N_OOF_FOLDS
BOOT_SEED = sandia_dl_benchmark.SEED  # 0 (exact match to docs/DL_BENCHMARK_SANDIA.md)
SEEDS = (0, 1, 2, 3, 4)

MULTISEED_MODEL_SPECS = (
    ("1D-CNN (10-min raw)", "seq10", 10),
    ("GRU (10-min raw)", "seq10", 10),
)

_WORKER_DATA = {}


def _init_worker(val_frame, val_events, seq10_val, vseq10_val, y_val, use_val,
                 seq10_test, vseq10_test):
    _WORKER_DATA["val_frame"] = val_frame
    _WORKER_DATA["val_events"] = val_events
    _WORKER_DATA["seq10_val"] = seq10_val
    _WORKER_DATA["vseq10_val"] = vseq10_val
    _WORKER_DATA["y_val"] = y_val
    _WORKER_DATA["use_val"] = use_val
    _WORKER_DATA["seq10_test"] = seq10_test
    _WORKER_DATA["vseq10_test"] = vseq10_test


def _run_slug(mkey):
    return mkey.lower().replace(" ", "_").replace("(", "").replace(")", "").replace("-", "_")


def _run_worker_task(args):
    mkey, seed, n_folds, epochs, batch_size, lr, weight_decay, patience, runs_dir = args
    t0 = time.perf_counter()
    info = sandia_dl_benchmark._select_dl_on_val(
        mkey,
        _WORKER_DATA["val_frame"],
        _WORKER_DATA["val_events"],
        _WORKER_DATA["seq10_val"],
        _WORKER_DATA["vseq10_val"],
        _WORKER_DATA["y_val"],
        _WORKER_DATA["use_val"],
        _WORKER_DATA["seq10_test"],
        _WORKER_DATA["vseq10_test"],
        n_folds=n_folds,
        epochs=epochs,
        batch_size=batch_size,
        lr=lr,
        weight_decay=weight_decay,
        patience=patience,
        seed=seed,
        log=lambda msg: print(f"[seed={seed}] {msg}", flush=True),
    )
    elapsed = time.perf_counter() - t0
    if runs_dir is not None:
        slug = _run_slug(mkey)
        rdir = pathlib.Path(runs_dir)
        rdir.mkdir(parents=True, exist_ok=True)
        np.save(rdir / f"{slug}_seed{seed}_p_test.npy", info["p_test"])
        meta = {k: v for k, v in info.items() if k != "p_test"}
        meta["seed"] = int(seed)
        meta["wall_seconds"] = round(float(elapsed), 2)
        (rdir / f"{slug}_seed{seed}_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return mkey, int(seed), info, float(elapsed)


def multiseed_bootstrap_difference(seed_pairs, ref_pair, keys, n=2000, seed=BOOT_SEED):
    """Paired whole-day bootstrap 95% CIs for the K-seed mean minus reference.

    Uses the exact same day-resampling RNG draws (`np.random.default_rng(seed)`)
    as `sandia_transfer.fast_bootstrap_difference`.
    Returns a dict keyed by metric name with:
      - `day_mean`, `day_lo`, `day_hi`: paired whole-day bootstrap CI for the mean
        across the K fixed seeds minus the reference (reduces identically to
        `fast_bootstrap_difference` when K = 1).
      - `day_seed_mean`, `day_seed_lo`, `day_seed_hi`: two-stage bootstrap CI
        resampling BOTH the test days and the K seeds with replacement, reflecting
        combined test-day + seed-to-seed variance.
    """
    preps = [sandia_transfer._prep_boot(*p) for p in seed_pairs]
    pref = sandia_transfer._prep_boot(*ref_pair)
    n_days = pref["n_days"]
    k = len(preps)

    rng_day = np.random.default_rng(seed)
    per_seed_diffs = {key: np.empty((n, k), dtype=np.float64) for key in keys}
    day_mean_diffs = {key: np.empty(n, dtype=np.float64) for key in keys}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for it in range(n):
            idx = rng_day.integers(0, n_days, n_days)
            sref = sandia_transfer._eval_boot_draw(pref, idx, keys)
            for si, pr in enumerate(preps):
                sd = sandia_transfer._eval_boot_draw(pr, idx, keys)
                for key in keys:
                    per_seed_diffs[key][it, si] = sd[key] - sref[key]
            for key in keys:
                day_mean_diffs[key][it] = float(np.nanmean(per_seed_diffs[key][it]))

    rng_seed = np.random.default_rng(seed + 1000003)
    seed_idx = rng_seed.integers(0, k, size=(n, k))

    out = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for key in keys:
            dv = day_mean_diffs[key]
            sampled = np.take_along_axis(per_seed_diffs[key], seed_idx, axis=1)
            bv = np.nanmean(sampled, axis=1)
            out[key] = {
                "day_mean": float(np.nanmean(dv)),
                "day_lo": float(np.nanpercentile(dv, 2.5)),
                "day_hi": float(np.nanpercentile(dv, 97.5)),
                "day_seed_mean": float(np.nanmean(bv)),
                "day_seed_lo": float(np.nanpercentile(bv, 2.5)),
                "day_seed_hi": float(np.nanpercentile(bv, 97.5)),
            }
    return out


def run_multiseed_benchmark(val_frame, val_events, test_frame, test_events,
                            site=None, freeze_dir=FREEZE_V1_DIR, out_dir=DEFAULT_OUT,
                            model_specs=MULTISEED_MODEL_SPECS, seeds=SEEDS,
                            epochs=25, batch_size=512, lr=2e-3, weight_decay=1e-4,
                            patience=5, n_folds=N_OOF_FOLDS, n_boot=2000,
                            boot_seed=BOOT_SEED, workers=1, resume=False, log=print):
    """Run the 5-seed Sandia 2020 PC-only DL benchmark for GRU and 1D-CNN (10-min raw)."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = out_dir / "runs"
    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())

    log("[5-seed DL] Building 10 NASIM features and 10-min zero-wind causal windows ...")
    X10_val, _ = sandia_transfer.build_features_1min(val_frame, site=site)
    X10_test, t_f_test = sandia_transfer.build_features_1min(test_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    seq10_val, vseq10_val = dl_models.build_causal_windows_1min(val_frame, lookback_min=10, site=site)
    seq10_test, vseq10_test = dl_models.build_causal_windows_1min(test_frame, lookback_min=10, site=site)

    seg_test = test_frame["segment"].to_numpy()
    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)
    fast_test_scorer = sandia_learning_curve.FastScorer1Min(test_frame, test_events, test_dates)

    # Load frozen `nasim-v1.0` NASIM-GBT & CUSUM identically to `sandia_dl_benchmark.run_dl_benchmark`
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
        clf_n = sandia_learning_curve._train_gbt_subset(X10_val, y_val, use_val, weighting="none", seed=boot_seed)
        nasim_booster = clf_n.booster_
        nasim_pers = 2
        nasim_val_thrs = {"0.2": 0.80, "0.5": 0.65}
        cusum_val_cfgs = {"0.2": (0.22, 1.5), "0.5": (0.18, 1.4)}

    p_nasim_test = sandia_real_train.predict_proba_booster(nasim_booster, X10_test)

    # Train & tune every (model, seed) strictly on `val` (optionally reusing completed runs on resume)
    dl_runs = {}
    tasks = []
    for mkey, _, _ in model_specs:
        slug = _run_slug(mkey)
        for s in seeds:
            s_int = int(s)
            meta_p = runs_dir / f"{slug}_seed{s_int}_meta.json"
            npy_p = runs_dir / f"{slug}_seed{s_int}_p_test.npy"
            if resume and meta_p.exists() and npy_p.exists():
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                p_arr = np.load(npy_p)
                if meta.get("model") == mkey and int(meta.get("seed", -1)) == s_int and len(p_arr) == len(test_frame):
                    meta["p_test"] = p_arr
                    dl_runs[(mkey, s_int)] = meta
                    log(f"[5-seed DL] RESUMED cached {mkey} seed={s_int} "
                        f"(w={meta['selected']['weighting']}, persist={meta['selected']['persist']}, "
                        f"ep={meta['selected']['final_epochs']}, val_02_thr={meta['selected']['val_02_thr']:.3g})")
                    continue
            tasks.append((mkey, s_int, n_folds, epochs, batch_size, lr, weight_decay, patience, str(runs_dir)))

    t_all = time.perf_counter()
    if tasks:
        if int(workers) > 1 and len(tasks) > 1:
            log(f"[5-seed DL] Launching {len(tasks)} independent (model, seed) jobs across {workers} workers ...")
            with concurrent.futures.ProcessPoolExecutor(
                max_workers=int(workers),
                initializer=_init_worker,
                initargs=(val_frame, val_events, seq10_val, vseq10_val, y_val, use_val, seq10_test, vseq10_test),
            ) as ex:
                futures = [ex.submit(_run_worker_task, t) for t in tasks]
                for fut in concurrent.futures.as_completed(futures):
                    mkey, s, info, elapsed = fut.result()
                    dl_runs[(mkey, s)] = info
                    log(f"[5-seed DL] DONE {mkey} seed={s} in {elapsed:.1f}s "
                        f"(w={info['selected']['weighting']}, persist={info['selected']['persist']}, "
                        f"ep={info['selected']['final_epochs']}, val_02_thr={info['selected']['val_02_thr']:.3g})")
        else:
            _init_worker(val_frame, val_events, seq10_val, vseq10_val, y_val, use_val, seq10_test, vseq10_test)
            for t in tasks:
                mkey, s, info, elapsed = _run_worker_task(t)
                dl_runs[(mkey, s)] = info
                log(f"[5-seed DL] DONE {mkey} seed={s} in {elapsed:.1f}s")

    log(f"[5-seed DL] All {len(dl_runs)} runs ready ({len(tasks)} trained now in {time.perf_counter() - t_all:.1f}s). Evaluating on test ...")

    # Precompute test sweep curves identically to `sandia_dl_benchmark.py`
    nasim_curve = [
        (thr, fast_test_scorer(sandia_learning_curve.fast_alarm_rule_1min(p_nasim_test, thr, seg_test, persist=nasim_pers)))
        for thr in sandia_real_train.P_GRID_DENSE
    ]
    cusum_pairs = list(itertools.product(sandia_real_train.KAPPA_GRID_DENSE, sandia_real_train.H_GRID_DENSE))
    cusum_curve = [
        ((k, hh), fast_test_scorer(sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, k, hh)))
        for k, hh in cusum_pairs
    ]
    dl_curves = {}
    for mkey, _, _ in model_specs:
        for s in seeds:
            info = dl_runs[(mkey, int(s))]
            pers = int(info["selected"]["persist"])
            dl_curves[(mkey, int(s))] = [
                (thr, fast_test_scorer(sandia_learning_curve.fast_alarm_rule_1min(info["p_test"], thr, seg_test, persist=pers)))
                for thr in sandia_real_train.P_GRID_DENSE
            ]

    per_seed_rows = []
    paired_per_seed_rows = []
    summary_rows = []
    paired_summary_rows = []

    for eval_mode in ("val_calibrated", "test_matched_oracle_far"):
        for b in BUDGETS:
            b_key = f"{b:g}"
            # Reference models (`NASIM-GBT` and `CUSUM`)
            if eval_mode == "val_calibrated":
                al_n = sandia_transfer.alarm_rule_1min(p_nasim_test, nasim_val_thrs[b_key], seg_test, persist=nasim_pers)
                set_n = f"persist={nasim_pers},p>={nasim_val_thrs[b_key]:.3g}"
                ck, ch = cusum_val_cfgs[b_key]
            else:
                pick_n = sandia_learning_curve._pick_at_budget_with_fallback(nasim_curve, budget=b)
                thr_n = float(pick_n[0])
                al_n = sandia_transfer.alarm_rule_1min(p_nasim_test, thr_n, seg_test, persist=nasim_pers)
                set_n = f"persist={nasim_pers},p>={thr_n:.3g}"
                pick_c = sandia_learning_curve._pick_at_budget_with_fallback(cusum_curve, budget=b)
                ck, ch = pick_c[0]

            al_c = sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, ck, ch)
            set_c = f"kappa={ck:g},h={ch:g}"

            r_n, dp_n, sm_n = sandia_dl_benchmark._score_and_bootstrap_entry(
                "NASIM-GBT", eval_mode, b, set_n, al_n, test_scorer, n_boot=n_boot, seed=boot_seed
            )
            r_c, dp_c, sm_c = sandia_dl_benchmark._score_and_bootstrap_entry(
                "CUSUM", eval_mode, b, set_c, al_c, test_scorer, n_boot=n_boot, seed=boot_seed
            )
            per_seed_rows.append({"seed": -1, **r_n})
            per_seed_rows.append({"seed": -1, **r_c})

            ref_details = {"NASIM-GBT": dp_n, "CUSUM": dp_c}
            ref_summs = {"NASIM-GBT": sm_n, "CUSUM": sm_c}

            for mkey, _, _ in model_specs:
                seed_rows_m = []
                seed_pairs_m = []
                seed_summs_m = []
                seed_paired_vs_ref = {"NASIM-GBT": [], "CUSUM": []}

                for s in seeds:
                    s_int = int(s)
                    info = dl_runs[(mkey, s_int)]
                    sel = info["selected"]
                    pers = int(sel["persist"])
                    if eval_mode == "val_calibrated":
                        thr = sel["val_02_thr"] if b_key == "0.2" else sel["val_05_thr"]
                        setting_str = f"w={sel['weighting']},persist={pers},ep={sel['final_epochs']},p>={thr:.3g}"
                    else:
                        pick = sandia_learning_curve._pick_at_budget_with_fallback(dl_curves[(mkey, s_int)], budget=b)
                        thr = float(pick[0])
                        setting_str = f"persist={pers},p>={thr:.3g}"

                    al_d = sandia_transfer.alarm_rule_1min(info["p_test"], thr, seg_test, persist=pers)
                    r_d, dp_d, sm_d = sandia_dl_benchmark._score_and_bootstrap_entry(
                        mkey, eval_mode, b, setting_str, al_d, test_scorer, n_boot=n_boot, seed=boot_seed
                    )
                    row_s = {"seed": s_int, **r_d}
                    per_seed_rows.append(row_s)
                    seed_rows_m.append(row_s)
                    seed_pairs_m.append(dp_d)
                    seed_summs_m.append(sm_d)

                    for ref_name in ("NASIM-GBT", "CUSUM"):
                        diff = sandia_transfer.fast_bootstrap_difference(
                            dp_d, ref_details[ref_name], keys=sandia_real_train.PAIR_KEYS, n=n_boot, seed=boot_seed
                        )
                        prow = {
                            "seed": s_int,
                            "eval_mode": eval_mode,
                            "budget_FA_per_day": float(b),
                            "model": mkey,
                            "reference": ref_name,
                        }
                        for k in sandia_real_train.PAIR_KEYS:
                            prow[f"diff_{k}"] = float(sm_d[k] - ref_summs[ref_name][k])
                            prow[f"diff_{k}_lo"] = float(diff[k][1])
                            prow[f"diff_{k}_hi"] = float(diff[k][2])
                        paired_per_seed_rows.append(prow)
                        seed_paired_vs_ref[ref_name].append(prow)

                # Aggregate across the K seeds
                srow = {
                    "eval_mode": eval_mode,
                    "budget_FA_per_day": float(b),
                    "model": mkey,
                    "n_seeds": len(seeds),
                }
                for col in (
                    "test_FA_per_day",
                    "test_recall_non_irradiance",
                    "test_recall",
                    "test_recall_irradiance",
                    "test_recall_mixed",
                    "test_F1",
                    "test_lead_median_min_non_irradiance",
                    "test_lead_median_min",
                ):
                    vals = np.array([r[col] for r in seed_rows_m], dtype=np.float64)
                    srow[f"{col}_mean"] = float(np.mean(vals))
                    srow[f"{col}_sd"] = float(np.std(vals, ddof=1)) if len(vals) > 1 else 0.0
                    srow[f"{col}_min"] = float(np.min(vals))
                    srow[f"{col}_max"] = float(np.max(vals))
                    srow[f"{col}_median"] = float(np.median(vals))
                summary_rows.append(srow)

                for ref_name in ("NASIM-GBT", "CUSUM"):
                    ms_boot = multiseed_bootstrap_difference(
                        seed_pairs_m, ref_details[ref_name],
                        keys=sandia_real_train.PAIR_KEYS, n=n_boot, seed=boot_seed,
                    )
                    psrow = {
                        "eval_mode": eval_mode,
                        "budget_FA_per_day": float(b),
                        "model": mkey,
                        "reference": ref_name,
                        "n_seeds": len(seeds),
                    }
                    for k in sandia_real_train.PAIR_KEYS:
                        dvals = np.array([pr[f"diff_{k}"] for pr in seed_paired_vs_ref[ref_name]], dtype=np.float64)
                        psrow[f"diff_{k}_mean"] = float(np.mean(dvals))
                        psrow[f"diff_{k}_sd"] = float(np.std(dvals, ddof=1)) if len(dvals) > 1 else 0.0
                        psrow[f"diff_{k}_min"] = float(np.min(dvals))
                        psrow[f"diff_{k}_max"] = float(np.max(dvals))
                        psrow[f"diff_{k}_day_ci_lo"] = ms_boot[k]["day_lo"]
                        psrow[f"diff_{k}_day_ci_hi"] = ms_boot[k]["day_hi"]
                        psrow[f"diff_{k}_day_seed_ci_lo"] = ms_boot[k]["day_seed_lo"]
                        psrow[f"diff_{k}_day_seed_ci_hi"] = ms_boot[k]["day_seed_hi"]
                        psrow[f"diff_{k}_n_seeds_ci_gt0"] = int(
                            sum(pr[f"diff_{k}_lo"] > 0.0 for pr in seed_paired_vs_ref[ref_name])
                        )
                    paired_summary_rows.append(psrow)

    per_seed_df = pd.DataFrame(per_seed_rows)
    paired_per_seed_df = pd.DataFrame(paired_per_seed_rows)
    summary_df = pd.DataFrame(summary_rows)
    paired_summary_df = pd.DataFrame(paired_summary_rows)

    per_seed_df.to_csv(out_dir / "test_dl_5seed_per_seed.csv", index=False)
    paired_per_seed_df.to_csv(out_dir / "test_dl_5seed_paired_per_seed.csv", index=False)
    summary_df.to_csv(out_dir / "test_dl_5seed_summary.csv", index=False)
    paired_summary_df.to_csv(out_dir / "test_dl_5seed_paired_summary.csv", index=False)

    summary_json = {
        "note": "5-seed re-run (seeds 0-4) of 10-min raw GRU and 1D-CNN on Sandia 2020 (§12). PC only.",
        "seeds": [int(s) for s in seeds],
        "boot_n": int(n_boot),
        "boot_seed": int(boot_seed),
        "val_dates": [val_dates[0], val_dates[-1], len(val_dates)],
        "test_dates": [test_dates[0], test_dates[-1], len(test_dates)],
        "selected_by_model_seed": {
            mkey: {str(int(s)): dl_runs[(mkey, int(s))]["selected"] for s in seeds}
            for mkey, _, _ in model_specs
        },
        "complexity_by_model_seed": {
            mkey: {str(int(s)): dl_runs[(mkey, int(s))]["complexity"] for s in seeds}
            for mkey, _, _ in model_specs
        },
        "summary_records": summary_rows,
        "paired_summary_records": paired_summary_rows,
    }
    (out_dir / "dl_5seed_summary.json").write_text(json.dumps(summary_json, indent=2), encoding="utf-8")

    return {
        "per_seed": per_seed_df,
        "paired_per_seed": paired_per_seed_df,
        "summary": summary_df,
        "paired_summary": paired_summary_df,
        "meta": summary_json,
    }


def main():
    import argparse

    ap = argparse.ArgumentParser(description="5-seed Sandia 2020 DL benchmark re-run (GRU & 1D-CNN 10-min raw)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seeds", type=int, nargs="+", default=list(SEEDS))
    ap.add_argument("--resume", action="store_true", help="Reuse completed (model, seed) runs in out/runs/")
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

    res = run_multiseed_benchmark(
        val_frame, val_events, test_frame, test_events,
        site=df.attrs["site"], out_dir=a.out, seeds=tuple(a.seeds),
        epochs=a.epochs, n_boot=a.boot, workers=a.workers, resume=a.resume,
    )

    tm02 = res["summary"][
        (res["summary"]["eval_mode"] == "test_matched_oracle_far")
        & (res["summary"]["budget_FA_per_day"] == 0.2)
    ]
    ptm02 = res["paired_summary"][
        (res["paired_summary"]["eval_mode"] == "test_matched_oracle_far")
        & (res["paired_summary"]["budget_FA_per_day"] == 0.2)
        & (res["paired_summary"]["reference"] == "NASIM-GBT")
    ]
    print("\n=== 5-SEED SUMMARY AT EXACT TEST-MATCHED <= 0.20 FA/DAY ===")
    print(tm02[[
        "model", "n_seeds",
        "test_FA_per_day_mean", "test_FA_per_day_min", "test_FA_per_day_max",
        "test_recall_non_irradiance_mean", "test_recall_non_irradiance_min", "test_recall_non_irradiance_max",
        "test_recall_mean", "test_recall_min", "test_recall_max",
    ]].to_string(index=False))
    print("\n=== 5-SEED PAIRED DIFFERENCE VS NASIM-GBT AT MATCHED <= 0.20 FA/DAY ===")
    print(ptm02[[
        "model",
        "diff_recall_non_irradiance_mean", "diff_recall_non_irradiance_min", "diff_recall_non_irradiance_max",
        "diff_recall_non_irradiance_day_ci_lo", "diff_recall_non_irradiance_day_ci_hi",
        "diff_recall_non_irradiance_day_seed_ci_lo", "diff_recall_non_irradiance_day_seed_ci_hi",
        "diff_recall_non_irradiance_n_seeds_ci_gt0",
    ]].to_string(index=False))


if __name__ == "__main__":
    main()
