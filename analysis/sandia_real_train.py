"""Real-data training & equal-budget tuning on Sandia PSEL 2020 (docs/PREREGISTRATION.md §8).

Strict two-stage separation enforces zero test peeking:
  * Stage 1 (`--stage train`, Step 2): reads ONLY the `val` split (`2020-02-01` to
    `2020-07-16`, 167 days, 1,114 valid spikes). Runs 5-fold blocked whole-day OOF CV
    inside `val` for NASIM-GBT (same 10 1-min features, exact ESP32 size limits:
    50 trees, max_depth 4, <= 15 leaves), selects one `(weighting, persist)` variant,
    refits the final 50-tree LightGBM on all `val` days, freezes OOF probability
    thresholds, and tunes CUSUM (460 settings), Threshold (71), Short-window slope (93),
    and dG/dt (24) on the exact same 167 `val` days. Never accesses `test`.
  * Stage 2 (`--stage eval`, Step 3): loads the frozen Step 2 artifacts and evaluates
    every detector ONCE on the untouched `test` split (`2020-07-17` to `2020-12-31`,
    168 days, 591 spikes) with 95% day-bootstrap CIs and paired `NASIM minus CUSUM`
    differences, reporting `non_irradiance` (wind-lull) recall first.
"""
import itertools
import json
import pathlib

import lightgbm as lgb
import numpy as np
import pandas as pd

import config
from analysis import detection, metrics, sandia_ingest, sandia_spikes, sandia_transfer
from detect import gbt

DEFAULT_OUT = pathlib.Path("out/real_train_sandia")
BUDGETS = sandia_transfer.BUDGETS  # (0.05, 0.1, 0.2, 0.5, 1.0)
PRIMARY_BUDGET = config.PREREG_BUDGET_FA_PER_DAY  # 0.2
CAUSE_ORDER = ("non_irradiance", "irradiance", "mixed")  # non-irradiance FIRST (§8.4)

# Dense, equal tuning grids frozen in docs/PREREGISTRATION.md §8.3
THR_GRID_DENSE = [round(x, 2) for x in np.arange(1.00, 4.501, 0.05)]              # 71
KAPPA_GRID_DENSE = [
    0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18, 0.20,
    0.22, 0.25, 0.28, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60,
]                                                                                  # 20
H_GRID_DENSE = [
    0.20, 0.30, 0.40, 0.50, 0.60, 0.75, 0.90, 1.00, 1.10, 1.25, 1.40, 1.50,
    1.60, 1.75, 1.90, 2.00, 2.20, 2.40, 2.50, 2.75, 3.00, 3.25, 3.50,
]                                                                                  # 23 -> 460
SLOPE_GRID_DENSE = [round(x, 3) for x in np.arange(0.20, 2.501, 0.025)]           # 93
DG_DT_GRID_DENSE = [float(x) for x in range(25, 601, 25)]                         # 24
P_GRID_DENSE = ([round(x, 2) for x in np.arange(0.01, 0.991, 0.01)]
                + [0.992, 0.994, 0.995, 0.996, 0.997, 0.998, 0.999])              # 106

GBT_WEIGHTINGS = ("sqrt", "none")
GBT_PERSISTS = (1, 2)
N_OOF_FOLDS = 5
TRAIN_SEED = 0


def train_gbt_esp32(X, y, use, seed=TRAIN_SEED, weighting="sqrt", names=None):
    """Train LightGBM strictly within the ESP32 budget (50 trees, max_depth 4, <= 15 leaves)."""
    ok = use & np.isfinite(X).all(axis=1)
    Xt, yt = X[ok], y[ok]
    n_pos = int(yt.sum())
    ratio = (len(yt) - n_pos) / max(n_pos, 1)
    if weighting == "sqrt":
        spw = float(np.sqrt(ratio))
    elif weighting == "none":
        spw = 1.0
    elif weighting == "full":
        spw = float(ratio)
    else:
        raise ValueError(f"unsupported weighting: {weighting!r}")

    model = lgb.LGBMClassifier(
        n_estimators=config.GBT_N_ESTIMATORS,
        max_depth=config.GBT_MAX_DEPTH,
        num_leaves=config.GBT_NUM_LEAVES,
        learning_rate=config.GBT_LEARNING_RATE,
        min_child_samples=config.GBT_MIN_CHILD,
        scale_pos_weight=spw,
        random_state=seed,
        deterministic=True,
        force_row_wise=True,
        n_jobs=1,
        verbose=-1,
    )
    model.fit(Xt, yt, feature_name=list(names or sandia_transfer.NAMES))
    return model


def blocked_day_folds(dates, n_folds=N_OOF_FOLDS):
    """Split sorted unique local dates into `n_folds` contiguous whole-day blocks."""
    days = sorted(dates)
    return [list(arr) for arr in np.array_split(days, n_folds)]


def oof_probabilities(val_frame, val_events, X_val, weighting="sqrt",
                      n_folds=N_OOF_FOLDS, seed=TRAIN_SEED):
    """Leak-free out-of-fold probabilities on `val_frame` using contiguous whole-day folds."""
    y_all, use_all = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    folds = blocked_day_folds(val_frame["date"].unique(), n_folds=n_folds)
    p_oof = np.full(len(val_frame), np.nan, dtype=np.float64)
    ok_all = np.isfinite(X_val).all(axis=1)

    for fold_days in folds:
        is_hold = val_frame["date"].isin(fold_days).to_numpy()
        is_tr = ~is_hold
        clf = train_gbt_esp32(X_val[is_tr], y_all[is_tr], use_all[is_tr],
                              seed=seed, weighting=weighting)
        pred_mask = is_hold & ok_all
        if pred_mask.any():
            p_oof[pred_mask] = clf.booster_.predict(X_val[pred_mask])
    return p_oof, folds


def _pick_max_recall(scored_val, budget, target_cause=None):
    """Select setting on `val` maximizing recall subject to `val FA_per_day <= budget`.

    Tie-breaking (§8.4):
      * primary target recall (`recall` when target_cause is None, else `recall_{cause}`),
      * secondary `recall_non_irradiance` (when target_cause is None),
      * longest median lead time (overall or cause-specific),
      * fewest false alarms per day.
    """
    rec_k = "recall" if target_cause is None else f"recall_{target_cause}"
    lead_k = "lead_median_min" if target_cause is None else f"lead_median_min_{target_cause}"
    best = None
    for setting, summary in scored_val:
        if summary["FA_per_day"] > budget + 1e-12 or not np.isfinite(summary[rec_k]):
            continue
        rec_non = summary["recall_non_irradiance"] if np.isfinite(summary["recall_non_irradiance"]) else -1.0
        lead_v = summary[lead_k] if np.isfinite(summary[lead_k]) else -1e9
        key = (
            float(summary[rec_k]),
            float(rec_non) if target_cause is None else float(summary["recall"]),
            float(lead_v),
            -float(summary["FA_per_day"]),
        )
        if best is None or key > best[0]:
            best = (key, (setting, summary))
    return None if best is None else best[1]


def _pick_best_f1(scored_val):
    best = None
    for setting, summary in scored_val:
        key = (float(summary["F1"]), -float(summary["FA_per_day"]))
        if best is None or key > best[0]:
            best = (key, (setting, summary))
    return None if best is None else best[1]


def _serialize_setting(setting):
    if isinstance(setting, tuple):
        return [float(x) for x in setting]
    return float(setting)


def _deserialize_setting(val):
    if isinstance(val, list):
        return tuple(float(x) for x in val)
    return float(val)


def train_and_tune_on_val(val_frame, val_events, site=None, out_dir=DEFAULT_OUT,
                          n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, log=print):
    """Step 2 ONLY: train NASIM-GBT and tune all detectors strictly on `val_frame`/`val_events`.

    `test` data is NEVER passed to this function. Saves frozen model and tuned settings
    under `<out_dir>/val_artifacts/`.
    """
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    val_dates = sorted(val_frame["date"].unique())
    art_dir = pathlib.Path(out_dir) / "val_artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)

    log(f"[Step 2 / val-only] Computing 1-min features on {len(val_dates)} val days "
        f"({val_dates[0]} .. {val_dates[-1]}) ...")
    X_val, t_f = sandia_transfer.build_features_1min(val_frame, site=site)
    rise_10m = X_val[:, sandia_transfer.NAMES.index("rise_10m")]
    g_arr = val_frame["irradiance"].to_numpy(dtype=float)
    seg = val_frame["segment"].to_numpy()
    val_scorer = sandia_transfer.Scorer1Min(val_frame, val_events, val_dates)

    # 1. Leak-free 5-fold OOF CV inside `val` across the 4 bounded ESP32 NASIM-GBT variants
    gbt_variant_scores = {}
    gbt_variant_summary = []
    folds_used = None
    for w_mode in GBT_WEIGHTINGS:
        log(f"[Step 2 / val-only] Running {n_folds}-fold blocked OOF CV for NASIM-GBT (weighting={w_mode}) ...")
        p_oof, folds_used = oof_probabilities(val_frame, val_events, X_val,
                                              weighting=w_mode, n_folds=n_folds, seed=seed)
        for pers in GBT_PERSISTS:
            key = (w_mode, pers)
            scored = [
                (thr, val_scorer(sandia_transfer.alarm_rule_1min(p_oof, thr, seg, persist=pers))[0])
                for thr in P_GRID_DENSE
            ]
            gbt_variant_scores[key] = scored
            p02 = _pick_max_recall(scored, PRIMARY_BUDGET, target_cause=None)
            p05 = _pick_max_recall(scored, 0.5, target_cause=None)
            gbt_variant_summary.append({
                "weighting": w_mode,
                "persist": pers,
                "val_oof_02_setting": p02[0] if p02 else None,
                "val_oof_02_FA_per_day": p02[1]["FA_per_day"] if p02 else np.nan,
                "val_oof_02_recall": p02[1]["recall"] if p02 else np.nan,
                "val_oof_02_recall_non_irradiance": p02[1]["recall_non_irradiance"] if p02 else np.nan,
                "val_oof_02_recall_irradiance": p02[1]["recall_irradiance"] if p02 else np.nan,
                "val_oof_02_lead_min": p02[1]["lead_median_min"] if p02 else np.nan,
                "val_oof_05_recall": p05[1]["recall"] if p05 else np.nan,
                "val_oof_05_recall_non_irradiance": p05[1]["recall_non_irradiance"] if p05 else np.nan,
            })

    # Choose single winning (weighting, persist) by §8.3 rule: highest val OOF overall recall at 0.2 FA/day,
    # ties -> highest non_irradiance recall at 0.2, then longest lead, then fewest FA/day.
    def _variant_rank(row):
        r_all = row["val_oof_02_recall"] if np.isfinite(row["val_oof_02_recall"]) else -1.0
        r_non = row["val_oof_02_recall_non_irradiance"] if np.isfinite(row["val_oof_02_recall_non_irradiance"]) else -1.0
        lead = row["val_oof_02_lead_min"] if np.isfinite(row["val_oof_02_lead_min"]) else -1e9
        fa = row["val_oof_02_FA_per_day"] if np.isfinite(row["val_oof_02_FA_per_day"]) else 1e9
        return (r_all, r_non, lead, -fa)

    best_var = max(gbt_variant_summary, key=_variant_rank)
    chosen_weighting = best_var["weighting"]
    chosen_persist = int(best_var["persist"])
    log(f"[Step 2 / val-only] Selected NASIM-GBT config on val OOF: "
        f"weighting={chosen_weighting}, persist={chosen_persist} "
        f"(val OOF @0.2 FA/d: rec={best_var['val_oof_02_recall']:.3f}, "
        f"non_irr={best_var['val_oof_02_recall_non_irradiance']:.3f})")

    # Fit single final 50-tree ESP32 model on ALL 167 val days (zero test data!)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    final_model = train_gbt_esp32(X_val, y_val, use_val, seed=seed, weighting=chosen_weighting)
    model_path = art_dir / "nasim_gbt_real_sandia.txt"
    final_model.booster_.save_model(str(model_path))

    # Feature importance (gain & split count) of the val-trained model
    gain = final_model.booster_.feature_importance(importance_type="gain")
    splits = final_model.booster_.feature_importance(importance_type="split")
    feat_imp = [
        {"feature": name, "gain": round(float(gv), 2), "splits": int(sv)}
        for name, gv, sv in zip(sandia_transfer.NAMES, gain, splits)
    ]

    # 2. Equal dense tuning sweeps for all baselines on the EXACT SAME 167 val days
    log(f"[Step 2 / val-only] Sweeping Threshold ({len(THR_GRID_DENSE)}), "
        f"CUSUM ({len(KAPPA_GRID_DENSE) * len(H_GRID_DENSE)}), "
        f"Short-window slope ({len(SLOPE_GRID_DENSE)}), dG/dt ({len(DG_DT_GRID_DENSE)}) on val ...")
    scored_val = {
        sandia_transfer.THR_TUNED: [
            (x, val_scorer(sandia_transfer.alarm_rule_1min(rise_10m, x, seg))[0])
            for x in THR_GRID_DENSE
        ],
        sandia_transfer.CUSUM_NAME: [
            ((k, hh), val_scorer(sandia_transfer.cusum_inc_alarms_1min(t_f, seg, k, hh))[0])
            for k, hh in itertools.product(KAPPA_GRID_DENSE, H_GRID_DENSE)
        ],
        sandia_transfer.SLOPE_NAME: [
            (x, val_scorer(sandia_transfer.short_slope_alarms_1min(t_f, seg, x))[0])
            for x in SLOPE_GRID_DENSE
        ],
        sandia_transfer.DG_DT_NAME: [
            (x, val_scorer(sandia_transfer.dg_dt_alarms_1min(g_arr, seg, x))[0])
            for x in DG_DT_GRID_DENSE
        ],
        sandia_transfer.NASIM_NAME: gbt_variant_scores[(chosen_weighting, chosen_persist)],
    }

    # Freeze operating points for every budget (overall, non_irradiance-targeted, irradiance-targeted, best-F1)
    frozen = {
        "val_dates": [val_dates[0], val_dates[-1], len(val_dates)],
        "n_val_valid_spikes": int(((val_events["class"] == "spike") & val_events["valid"]).sum()),
        "n_val_by_cause": {
            c: int(((val_events["class"] == "spike") & val_events["valid"]
                    & (val_events["cause"] == c)).sum())
            for c in CAUSE_ORDER
        },
        "oof_folds": [[f[0], f[-1], len(f)] for f in folds_used],
        "nasim_selected": {"weighting": chosen_weighting, "persist": chosen_persist},
        "nasim_oof_variant_comparison": gbt_variant_summary,
        "nasim_feature_importance": feat_imp,
        "tuning_grid_sizes": {
            sandia_transfer.THR_TUNED: len(THR_GRID_DENSE),
            sandia_transfer.CUSUM_NAME: len(KAPPA_GRID_DENSE) * len(H_GRID_DENSE),
            sandia_transfer.SLOPE_NAME: len(SLOPE_GRID_DENSE),
            sandia_transfer.DG_DT_NAME: len(DG_DT_GRID_DENSE),
            sandia_transfer.NASIM_NAME: len(GBT_WEIGHTINGS) * len(GBT_PERSISTS) * len(P_GRID_DENSE),
        },
        "selections_overall": {},
        "selections_non_irradiance": {},
        "selections_irradiance": {},
        "selections_best_f1": {},
    }

    for b in BUDGETS:
        b_key = f"{b:g}"
        frozen["selections_overall"][b_key] = {}
        frozen["selections_non_irradiance"][b_key] = {}
        frozen["selections_irradiance"][b_key] = {}
        for det in sandia_transfer.SWEPT_DETECTORS:
            for tgt, store in (
                (None, frozen["selections_overall"][b_key]),
                ("non_irradiance", frozen["selections_non_irradiance"][b_key]),
                ("irradiance", frozen["selections_irradiance"][b_key]),
            ):
                pick = _pick_max_recall(scored_val[det], b, target_cause=tgt)
                if pick is None:
                    store[det] = None
                else:
                    s_val, summ = pick
                    store[det] = {
                        "setting": _serialize_setting(s_val),
                        "val_FA_per_day": float(summ["FA_per_day"]),
                        "val_recall": float(summ["recall"]),
                        "val_recall_non_irradiance": float(summ["recall_non_irradiance"]),
                        "val_recall_irradiance": float(summ["recall_irradiance"]),
                        "val_recall_mixed": float(summ["recall_mixed"]),
                        "val_F1": float(summ["F1"]),
                        "val_lead_median_min": float(summ["lead_median_min"]),
                    }

    for det in sandia_transfer.SWEPT_DETECTORS:
        pick = _pick_best_f1(scored_val[det])
        s_val, summ = pick
        frozen["selections_best_f1"][det] = {
            "setting": _serialize_setting(s_val),
            "val_FA_per_day": float(summ["FA_per_day"]),
            "val_recall": float(summ["recall"]),
            "val_recall_non_irradiance": float(summ["recall_non_irradiance"]),
            "val_recall_irradiance": float(summ["recall_irradiance"]),
            "val_F1": float(summ["F1"]),
            "val_lead_median_min": float(summ["lead_median_min"]),
        }

    # Save val-only curves table
    keep = ["FA_per_day", "recall", "recall_non_irradiance", "recall_irradiance", "recall_mixed",
            "precision", "F1", "lead_median_min", "lead_median_min_non_irradiance",
            "lead_median_min_irradiance", "delay_median_min"]
    val_curves = pd.DataFrame([
        {"detector": det, "setting": str(s), **{f"val_{k}": summ[k] for k in keep}}
        for det in sandia_transfer.SWEPT_DETECTORS
        for s, summ in scored_val[det]
    ])
    val_curves.to_csv(art_dir / "val_curves.csv", index=False)
    (art_dir / "frozen_val_selections.json").write_text(
        json.dumps(frozen, indent=2), encoding="utf-8"
    )
    return {"model": final_model, "model_path": model_path, "frozen": frozen,
            "val_curves": val_curves}


# --- Step 3: One-shot evaluation on held-out test split (Jul 17 - Dec 31) -----------------

BOOT_KEYS = (
    "recall_non_irradiance", "recall_irradiance", "recall_mixed", "recall",
    "FA_per_day", "F1", "precision",
    "lead_median_min_non_irradiance", "lead_median_min_irradiance",
    "lead_median_min", "delay_median_min",
)
PAIR_KEYS = (
    "recall_non_irradiance", "recall_irradiance", "recall_mixed", "recall",
    "FA_per_day", "F1",
    "lead_median_min_non_irradiance", "lead_median_min_irradiance",
    "lead_median_min", "delay_median_min",
)


def predict_proba_booster(booster, X):
    """Score probabilities from a LightGBM Booster, returning NaN for non-finite rows."""
    X = np.asarray(X, dtype=np.float64)
    p = np.full(X.shape[0], np.nan, dtype=np.float64)
    ok = np.isfinite(X).all(axis=1)
    if ok.any():
        p[ok] = booster.predict(X[ok])
    return p


def _alarms_for_setting(det, setting, rise_10m, t_f, g_arr, seg, p_nasim, persist):
    if det == sandia_transfer.THR_TUNED:
        return sandia_transfer.alarm_rule_1min(rise_10m, float(setting), seg)
    if det == sandia_transfer.CUSUM_NAME:
        return sandia_transfer.cusum_inc_alarms_1min(t_f, seg, float(setting[0]), float(setting[1]))
    if det == sandia_transfer.SLOPE_NAME:
        return sandia_transfer.short_slope_alarms_1min(t_f, seg, float(setting))
    if det == sandia_transfer.DG_DT_NAME:
        return sandia_transfer.dg_dt_alarms_1min(g_arr, seg, float(setting))
    if det == sandia_transfer.NASIM_NAME:
        return sandia_transfer.alarm_rule_1min(p_nasim, float(setting), seg, persist=persist)
    raise ValueError(f"unknown detector: {det!r}")


def _eval_selection_table(sel_dict, selector_name, test_scorer,
                          rise_10m, t_f, g_arr, seg, p_nasim, persist,
                          n_boot=2000, seed=0):
    """Score one frozen val-selection dict once on `test`, returning rows & paired diffs vs CUSUM."""
    rows, paired_rows = [], []
    for b in BUDGETS:
        b_key = f"{b:g}"
        entries = sel_dict[b_key]
        details = {}
        summaries = {}
        for det in sandia_transfer.SWEPT_DETECTORS:
            info = entries.get(det)
            if info is None:
                rows.append({
                    "selector": selector_name, "budget_FA_per_day": b,
                    "detector": det, "setting": None,
                })
                continue
            setting = _deserialize_setting(info["setting"])
            al = _alarms_for_setting(det, setting, rise_10m, t_f, g_arr, seg, p_nasim, persist)
            summ, tbl, m = test_scorer(al)
            ci = sandia_transfer.fast_bootstrap(tbl, m, keys=BOOT_KEYS, n=n_boot, seed=seed)
            details[det] = (tbl, m)
            summaries[det] = summ
            rows.append({
                "selector": selector_name,
                "budget_FA_per_day": b,
                "detector": det,
                "setting": str(setting),
                "val_FA_per_day": info["val_FA_per_day"],
                "val_recall_non_irradiance": info["val_recall_non_irradiance"],
                "val_recall_irradiance": info["val_recall_irradiance"],
                "val_recall": info["val_recall"],
                "test_FA_per_day": summ["FA_per_day"],
                "test_FA_per_day_lo": ci["FA_per_day"][0],
                "test_FA_per_day_hi": ci["FA_per_day"][1],
                "test_FP": summ["FP"],
                "test_recall_non_irradiance": summ["recall_non_irradiance"],
                "test_recall_non_irradiance_lo": ci["recall_non_irradiance"][0],
                "test_recall_non_irradiance_hi": ci["recall_non_irradiance"][1],
                "test_recall_irradiance": summ["recall_irradiance"],
                "test_recall_irradiance_lo": ci["recall_irradiance"][0],
                "test_recall_irradiance_hi": ci["recall_irradiance"][1],
                "test_recall_mixed": summ["recall_mixed"],
                "test_recall_mixed_lo": ci["recall_mixed"][0],
                "test_recall_mixed_hi": ci["recall_mixed"][1],
                "test_recall": summ["recall"],
                "test_recall_lo": ci["recall"][0],
                "test_recall_hi": ci["recall"][1],
                "test_precision": summ["precision"],
                "test_precision_lo": ci["precision"][0],
                "test_precision_hi": ci["precision"][1],
                "test_F1": summ["F1"],
                "test_F1_lo": ci["F1"][0],
                "test_F1_hi": ci["F1"][1],
                "test_lead_median_min_non_irradiance": summ["lead_median_min_non_irradiance"],
                "test_lead_median_min_non_irradiance_lo": ci["lead_median_min_non_irradiance"][0],
                "test_lead_median_min_non_irradiance_hi": ci["lead_median_min_non_irradiance"][1],
                "test_lead_median_min_irradiance": summ["lead_median_min_irradiance"],
                "test_lead_median_min_irradiance_lo": ci["lead_median_min_irradiance"][0],
                "test_lead_median_min_irradiance_hi": ci["lead_median_min_irradiance"][1],
                "test_lead_median_min": summ["lead_median_min"],
                "test_lead_median_min_lo": ci["lead_median_min"][0],
                "test_lead_median_min_hi": ci["lead_median_min"][1],
                "test_delay_median_min": summ["delay_median_min"],
                "test_delay_median_min_lo": ci["delay_median_min"][0],
                "test_delay_median_min_hi": ci["delay_median_min"][1],
                "test_spikes": summ["spikes"],
                "test_n_non_irradiance": summ["n_non_irradiance"],
                "test_n_irradiance": summ["n_irradiance"],
                "test_n_mixed": summ["n_mixed"],
            })

        if sandia_transfer.CUSUM_NAME in details:
            ref_pair = details[sandia_transfer.CUSUM_NAME]
            ref_summ = summaries[sandia_transfer.CUSUM_NAME]
            for det in sandia_transfer.SWEPT_DETECTORS:
                if det == sandia_transfer.CUSUM_NAME or det not in details:
                    continue
                diff = sandia_transfer.fast_bootstrap_difference(
                    details[det], ref_pair, keys=PAIR_KEYS, n=n_boot, seed=seed,
                )
                prow = {
                    "selector": selector_name,
                    "budget_FA_per_day": b,
                    "detector": det,
                    "reference": sandia_transfer.CUSUM_NAME,
                }
                for k in PAIR_KEYS:
                    prow[f"diff_{k}"] = float(summaries[det][k] - ref_summ[k])
                    prow[f"boot_mean_{k}"] = diff[k][0]
                    prow[f"diff_{k}_lo"] = diff[k][1]
                    prow[f"diff_{k}_hi"] = diff[k][2]
                paired_rows.append(prow)
    return pd.DataFrame(rows), pd.DataFrame(paired_rows)


def _prereg_verdict(paired_df, budget):
    """Evaluate docs/PREREGISTRATION.md §8.5 pass/fail criteria for NASIM-GBT minus CUSUM."""
    sub = paired_df[
        (paired_df["selector"] == "overall")
        & (np.isclose(paired_df["budget_FA_per_day"], budget))
        & (paired_df["detector"] == sandia_transfer.NASIM_NAME)
    ]
    if sub.empty:
        return {"budget_FA_per_day": budget, "available": False}
    r = sub.iloc[0]
    fa_not_inflated = bool(r["diff_FA_per_day_lo"] <= 0.0)
    beats_non_irr = bool((r["diff_recall_non_irradiance_lo"] > 0.0) and fa_not_inflated)
    beats_all = bool((r["diff_recall_lo"] > 0.0) and fa_not_inflated)
    return {
        "budget_FA_per_day": float(budget),
        "available": True,
        "diff_recall_non_irradiance": float(r["diff_recall_non_irradiance"]),
        "diff_recall_non_irradiance_ci": [float(r["diff_recall_non_irradiance_lo"]),
                                          float(r["diff_recall_non_irradiance_hi"])],
        "diff_recall_irradiance": float(r["diff_recall_irradiance"]),
        "diff_recall_irradiance_ci": [float(r["diff_recall_irradiance_lo"]),
                                      float(r["diff_recall_irradiance_hi"])],
        "diff_recall_all": float(r["diff_recall"]),
        "diff_recall_all_ci": [float(r["diff_recall_lo"]), float(r["diff_recall_hi"])],
        "diff_FA_per_day": float(r["diff_FA_per_day"]),
        "diff_FA_per_day_ci": [float(r["diff_FA_per_day_lo"]), float(r["diff_FA_per_day_hi"])],
        "diff_F1": float(r["diff_F1"]),
        "diff_F1_ci": [float(r["diff_F1_lo"]), float(r["diff_F1_hi"])],
        "diff_lead_median_min": float(r["diff_lead_median_min"]),
        "diff_lead_median_min_ci": [float(r["diff_lead_median_min_lo"]),
                                    float(r["diff_lead_median_min_hi"])],
        "fa_not_strictly_inflated": fa_not_inflated,
        "beats_cusum_non_irradiance": beats_non_irr,
        "beats_cusum_all": beats_all,
    }


def evaluate_once_on_test(test_frame, test_events, val_artifacts_dir=None, site=None,
                          out_dir=DEFAULT_OUT, n_boot=2000, seed=0,
                          include_zero_shot=True, log=print):
    """Step 3 ONLY: evaluate frozen Step 2 model & tuned operating points ONCE on `test`.

    Reads `nasim_gbt_real_sandia.txt` and `frozen_val_selections.json` without modifying
    anything in `val_artifacts_dir`. Writes test results under `out_dir`.
    """
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    art_dir = pathlib.Path(val_artifacts_dir) if val_artifacts_dir else (out_dir / "val_artifacts")
    model_path = art_dir / "nasim_gbt_real_sandia.txt"
    frozen_path = art_dir / "frozen_val_selections.json"
    if not model_path.exists() or not frozen_path.exists():
        raise FileNotFoundError(f"Missing frozen Step 2 artifacts in {art_dir}")

    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    persist = int(frozen["nasim_selected"]["persist"])
    booster = lgb.Booster(model_file=str(model_path))

    site = site or test_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    test_dates = sorted(test_frame["date"].unique())
    log(f"[Step 3 / test once] Computing 1-min features on {len(test_dates)} held-out test days "
        f"({test_dates[0]} .. {test_dates[-1]}) ...")
    X_test, t_f = sandia_transfer.build_features_1min(test_frame, site=site)
    rise_10m = X_test[:, sandia_transfer.NAMES.index("rise_10m")]
    g_arr = test_frame["irradiance"].to_numpy(dtype=float)
    seg = test_frame["segment"].to_numpy()
    p_nasim = predict_proba_booster(booster, X_test)
    test_scorer = sandia_transfer.Scorer1Min(test_frame, test_events, test_dates)

    log("[Step 3 / test once] Scoring frozen val-selected operating points + day-bootstrap CIs ...")
    overall_df, pair_overall = _eval_selection_table(
        frozen["selections_overall"], "overall", test_scorer,
        rise_10m, t_f, g_arr, seg, p_nasim, persist, n_boot=n_boot, seed=seed,
    )
    non_irr_df, pair_non_irr = _eval_selection_table(
        frozen["selections_non_irradiance"], "non_irradiance", test_scorer,
        rise_10m, t_f, g_arr, seg, p_nasim, persist, n_boot=n_boot, seed=seed,
    )
    irr_df, pair_irr = _eval_selection_table(
        frozen["selections_irradiance"], "irradiance", test_scorer,
        rise_10m, t_f, g_arr, seg, p_nasim, persist, n_boot=n_boot, seed=seed,
    )

    # Best-F1 operating points + fixed 3.0 C threshold reference
    bf1_rows, bf1_details, bf1_summs = [], {}, {}
    al_fix = sandia_transfer.alarm_rule_1min(rise_10m, config.SPIKE_THETA_C, seg)
    s_fix, tbl_fix, m_fix = test_scorer(al_fix)
    ci_fix = sandia_transfer.fast_bootstrap(tbl_fix, m_fix, keys=BOOT_KEYS, n=n_boot, seed=seed)
    bf1_details[sandia_transfer.THR_FIXED] = (tbl_fix, m_fix)
    bf1_summs[sandia_transfer.THR_FIXED] = s_fix
    bf1_rows.append({
        "detector": sandia_transfer.THR_FIXED, "setting": "3.0",
        "val_F1": np.nan, "val_FA_per_day": np.nan,
        **{f"test_{k}": s_fix[k] for k in BOOT_KEYS},
        **{f"test_{k}_lo": ci_fix[k][0] for k in BOOT_KEYS},
        **{f"test_{k}_hi": ci_fix[k][1] for k in BOOT_KEYS},
        "test_FP": s_fix["FP"],
    })
    for det in sandia_transfer.SWEPT_DETECTORS:
        info = frozen["selections_best_f1"][det]
        setting = _deserialize_setting(info["setting"])
        al = _alarms_for_setting(det, setting, rise_10m, t_f, g_arr, seg, p_nasim, persist)
        summ, tbl, m = test_scorer(al)
        ci = sandia_transfer.fast_bootstrap(tbl, m, keys=BOOT_KEYS, n=n_boot, seed=seed)
        bf1_details[det] = (tbl, m)
        bf1_summs[det] = summ
        bf1_rows.append({
            "detector": det, "setting": str(setting),
            "val_F1": info["val_F1"], "val_FA_per_day": info["val_FA_per_day"],
            **{f"test_{k}": summ[k] for k in BOOT_KEYS},
            **{f"test_{k}_lo": ci[k][0] for k in BOOT_KEYS},
            **{f"test_{k}_hi": ci[k][1] for k in BOOT_KEYS},
            "test_FP": summ["FP"],
        })
    best_f1_df = pd.DataFrame(bf1_rows)

    pair_bf1_rows = []
    ref_pair = bf1_details[sandia_transfer.CUSUM_NAME]
    ref_summ = bf1_summs[sandia_transfer.CUSUM_NAME]
    for det in [sandia_transfer.THR_FIXED] + [d for d in sandia_transfer.SWEPT_DETECTORS
                                              if d != sandia_transfer.CUSUM_NAME]:
        diff = sandia_transfer.fast_bootstrap_difference(
            bf1_details[det], ref_pair, keys=PAIR_KEYS, n=n_boot, seed=seed,
        )
        prow = {
            "selector": "best_f1", "budget_FA_per_day": np.nan,
            "detector": det, "reference": sandia_transfer.CUSUM_NAME,
        }
        for k in PAIR_KEYS:
            prow[f"diff_{k}"] = float(bf1_summs[det][k] - ref_summ[k])
            prow[f"boot_mean_{k}"] = diff[k][0]
            prow[f"diff_{k}_lo"] = diff[k][1]
            prow[f"diff_{k}_hi"] = diff[k][2]
        pair_bf1_rows.append(prow)
    paired_df = pd.concat([pair_overall, pair_non_irr, pair_irr, pd.DataFrame(pair_bf1_rows)],
                          ignore_index=True)

    # Diagnostic Pareto curves on test (strictly for plotting & FA-drift diagnosis, NOT selection)
    log("[Step 3 / test once] Computing diagnostic test-split Pareto curves across dense grids ...")
    curve_grids = {
        sandia_transfer.THR_TUNED: [
            (x, sandia_transfer.alarm_rule_1min(rise_10m, x, seg)) for x in THR_GRID_DENSE
        ],
        sandia_transfer.CUSUM_NAME: [
            ((k, hh), sandia_transfer.cusum_inc_alarms_1min(t_f, seg, k, hh))
            for k, hh in itertools.product(KAPPA_GRID_DENSE, H_GRID_DENSE)
        ],
        sandia_transfer.SLOPE_NAME: [
            (x, sandia_transfer.short_slope_alarms_1min(t_f, seg, x)) for x in SLOPE_GRID_DENSE
        ],
        sandia_transfer.DG_DT_NAME: [
            (x, sandia_transfer.dg_dt_alarms_1min(g_arr, seg, x)) for x in DG_DT_GRID_DENSE
        ],
        sandia_transfer.NASIM_NAME: [
            (x, sandia_transfer.alarm_rule_1min(p_nasim, x, seg, persist=persist))
            for x in P_GRID_DENSE
        ],
    }
    if include_zero_shot and sandia_transfer.FROZEN_MODEL_C.exists():
        p_zs = sandia_transfer.FrozenCModel().predict_proba(X_test)
        curve_grids["NASIM-GBT (zero-shot synthetic)"] = [
            (x, sandia_transfer.alarm_rule_1min(p_zs, x, seg, persist=1))
            for x in sandia_transfer.P_GRID_EXT
        ]

    keep_c = [
        "FA_per_day", "recall_non_irradiance", "recall_irradiance", "recall_mixed", "recall",
        "precision", "F1", "FP", "lead_median_min_non_irradiance",
        "lead_median_min_irradiance", "lead_median_min", "delay_median_min",
    ]
    curve_rows = []
    for det, cands in curve_grids.items():
        for s_val, al in cands:
            summ = test_scorer(al)[0]
            curve_rows.append({"detector": det, "setting": str(s_val),
                               **{f"test_{k}": summ[k] for k in keep_c}})
    test_curves_df = pd.DataFrame(curve_rows)

    # Diagnostic check: max achievable recall at exact test FA_per_day <= budget (NOT for selection)
    diag_exact_far = {}
    for b in (0.1, 0.2, 0.5):
        diag_exact_far[f"{b:g}"] = {}
        for det in curve_grids:
            sub = test_curves_df[(test_curves_df["detector"] == det)
                                 & (test_curves_df["test_FA_per_day"] <= b + 1e-12)]
            if sub.empty:
                diag_exact_far[f"{b:g}"][det] = None
            else:
                best_all = sub.sort_values(
                    ["test_recall", "test_recall_non_irradiance", "test_lead_median_min", "test_FA_per_day"],
                    ascending=[False, False, False, True],
                ).iloc[0]
                best_non = sub.sort_values(
                    ["test_recall_non_irradiance", "test_recall", "test_lead_median_min", "test_FA_per_day"],
                    ascending=[False, False, False, True],
                ).iloc[0]
                diag_exact_far[f"{b:g}"][det] = {
                    "max_all_setting": str(best_all["setting"]),
                    "max_all_FA": float(best_all["test_FA_per_day"]),
                    "max_all_recall": float(best_all["test_recall"]),
                    "max_all_recall_non_irradiance": float(best_all["test_recall_non_irradiance"]),
                    "max_all_recall_irradiance": float(best_all["test_recall_irradiance"]),
                    "max_all_lead_min": float(best_all["test_lead_median_min"]),
                    "max_non_irr_setting": str(best_non["setting"]),
                    "max_non_irr_FA": float(best_non["test_FA_per_day"]),
                    "max_non_irr_recall_non_irradiance": float(best_non["test_recall_non_irradiance"]),
                    "max_non_irr_recall": float(best_non["test_recall"]),
                }

    # Save all Step 3 CSVs and summary JSON
    overall_df.to_csv(out_dir / "test_matched_overall.csv", index=False)
    non_irr_df.to_csv(out_dir / "test_matched_non_irradiance.csv", index=False)
    irr_df.to_csv(out_dir / "test_matched_irradiance.csv", index=False)
    best_f1_df.to_csv(out_dir / "test_best_f1.csv", index=False)
    paired_df.to_csv(out_dir / "test_paired_vs_cusum.csv", index=False)
    test_curves_df.to_csv(out_dir / "test_curves.csv", index=False)

    summary = {
        "test_dates": [test_dates[0], test_dates[-1], len(test_dates)],
        "n_test_valid_spikes": int(((test_events["class"] == "spike") & test_events["valid"]).sum()),
        "n_test_by_cause": {
            c: int(((test_events["class"] == "spike") & test_events["valid"]
                    & (test_events["cause"] == c)).sum())
            for c in CAUSE_ORDER
        },
        "nasim_selected": frozen["nasim_selected"],
        "n_boot": int(n_boot),
        "seed": int(seed),
        "prereg_verdict_0_2": _prereg_verdict(paired_df, 0.2),
        "prereg_verdict_0_5": _prereg_verdict(paired_df, 0.5),
        "diagnostic_exact_test_far_envelope": diag_exact_far,
    }
    (out_dir / "test_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return {
        "overall": overall_df, "non_irradiance": non_irr_df, "irradiance": irr_df,
        "best_f1": best_f1_df, "paired_vs_cusum": paired_df,
        "test_curves": test_curves_df, "summary": summary,
    }


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Real-data Sandia training & one-shot test eval")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--stage", choices=["train", "eval"], required=True)
    ap.add_argument("--boot", type=int, default=2000)
    a = ap.parse_args()

    df = sandia_ingest.read_sandia(a.nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    parts = sandia_transfer.split_chronological_halves(frame["date"].unique())

    if a.stage == "train":
        # Strictly slice ONLY `val` (Feb 1 - Jul 16); `test` is NEVER passed to train_and_tune_on_val
        val_frame = frame[frame["date"].isin(parts["val"])].reset_index(drop=True)
        val_frame.attrs["site"] = df.attrs["site"]
        val_events = ev[ev["date_local"].isin(parts["val"])].reset_index(drop=True)

        res = train_and_tune_on_val(val_frame, val_events, site=df.attrs["site"], out_dir=a.out)
        frz = res["frozen"]
        print("\n=== VAL OOF NASIM-GBT VARIANT COMPARISON (AT 0.20 & 0.50 FA/DAY) ===")
        print(pd.DataFrame(frz["nasim_oof_variant_comparison"]).to_string(index=False))
        print("\n=== VAL-ONLY SELECTED SETTINGS AT 0.20 AND 0.50 FA/DAY (OVERALL RECALL SELECTOR) ===")
        for b in ("0.2", "0.5"):
            print(f"--- Budget {b} FA/day (val only) ---")
            rows = []
            for det, info in frz["selections_overall"][b].items():
                rows.append({"detector": det, "setting": "none"} if info is None else {"detector": det, **info})
            print(pd.DataFrame(rows).to_string(index=False))
        print("\n=== NASIM-GBT FEATURE IMPORTANCE (VAL-TRAINED 50 TREES) ===")
        print(pd.DataFrame(frz["nasim_feature_importance"]).sort_values("gain", ascending=False).to_string(index=False))
        return

    # Stage `eval`: strictly held-out `test` split (Jul 17 - Dec 31), evaluated ONCE from frozen Step 2 artifacts
    test_frame = frame[frame["date"].isin(parts["test"])].reset_index(drop=True)
    test_frame.attrs["site"] = df.attrs["site"]
    test_events = ev[ev["date_local"].isin(parts["test"])].reset_index(drop=True)

    res = evaluate_once_on_test(
        test_frame, test_events, site=df.attrs["site"], out_dir=a.out, n_boot=a.boot,
    )
    cols = [
        "detector", "setting", "test_FA_per_day",
        "test_recall_non_irradiance", "test_recall_irradiance", "test_recall_mixed",
        "test_recall", "test_F1", "test_lead_median_min",
    ]
    print("\n=== HELD-OUT TEST RESULTS (OVERALL SELECTOR, NON-IRRADIANCE FIRST) ===")
    for b in (0.1, 0.2, 0.5):
        print(f"--- Val Budget {b:g} FA/day ---")
        sub = res["overall"][np.isclose(res["overall"]["budget_FA_per_day"], b)]
        print(sub[cols].to_string(index=False))

    print("\n=== PAIRED DAY-BOOTSTRAP DIFFERENCES: NASIM-GBT MINUS CUSUM (OVERALL SELECTOR) ===")
    p_sub = res["paired_vs_cusum"][
        (res["paired_vs_cusum"]["selector"] == "overall")
        & (res["paired_vs_cusum"]["detector"] == sandia_transfer.NASIM_NAME)
    ]
    pcols = [
        "budget_FA_per_day",
        "diff_recall_non_irradiance", "diff_recall_non_irradiance_lo", "diff_recall_non_irradiance_hi",
        "diff_recall_irradiance", "diff_recall_irradiance_lo", "diff_recall_irradiance_hi",
        "diff_recall", "diff_recall_lo", "diff_recall_hi",
        "diff_FA_per_day", "diff_FA_per_day_lo", "diff_FA_per_day_hi",
        "diff_lead_median_min", "diff_lead_median_min_lo", "diff_lead_median_min_hi",
    ]
    print(p_sub[pcols].to_string(index=False))

    print("\n=== PREREGISTERED §8.5 VERDICT ===")
    print(json.dumps({
        "0.2_FA_per_day": res["summary"]["prereg_verdict_0_2"],
        "0.5_FA_per_day": res["summary"]["prereg_verdict_0_5"],
    }, indent=2))


if __name__ == "__main__":
    main()
