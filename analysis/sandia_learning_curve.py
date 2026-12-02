"""Secondary analysis A (docs/PREREGISTRATION.md §10.1): Sandia 2020 learning curve & adaptation.

NOTE — SECONDARY ANALYSIS: The Sandia 2020 `test` split (2020-07-17 .. 2020-12-31) was
already evaluated in prior studies (docs/TRANSFER_SANDIA.md, docs/REAL_TRAIN_SANDIA.md,
docs/CAUSE_SIZE_SANDIA.md). Results here are secondary/exploratory analyses used to
establish the local-data sample-size rule for prospective Makkah evaluation (§11).

Two experiments, strictly tuning every model on its own subset days only:
  1. Cold-start learning curve: train NASIM-GBT and tune CUSUM on the first N ∈ {7, 14, 30, 60, 167}
     `val` days (chronological prefix) PLUS 5 random whole-day subsets per N ∈ {7, 14, 30, 60}
     (seeds 100..104).
  2. Adaptation ("pre-train Feb-Apr, fine-tune on N later days"): pre-train a 35-tree base
     NASIM-GBT on 2020-02-01..2020-04-30 (90 days), then warm-start fine-tune +15 trees
     (50 trees total = exact ESP32 budget) on N ∈ {7, 14, 30, 60, 77} days from the disjoint
     May 1 - Jul 16 pool (chronological prefix + 5 random whole-day subsets per N < 77,
     seeds 200..204), calibrating `(p_thr, persist)` strictly via 5-fold blocked OOF CV on
     those N later days. Also logs `N = 0` (50-tree Feb-Apr zero-shot), threshold-recalibration-only
     sensitivity, and CUSUM tuned on the same N later days.
"""
import itertools
import json
import pathlib

import lightgbm as lgb
import numpy as np
import pandas as pd

import config
from analysis import detection, metrics, sandia_ingest, sandia_real_train, sandia_spikes, sandia_transfer
from detect import gbt

DEFAULT_OUT = pathlib.Path("out/learning_curve_sandia")
COLD_SIZES = (7, 14, 30, 60)  # plus "all" = len(val_dates) = 167
ADAPT_SIZES = (7, 14, 30, 60)  # plus 0 (Feb-Apr zero-shot) and "all" = len(may_jul) = 77
PRETRAIN_END_DATE = "2020-04-30"
N_RANDOM_REPS = 5
COLD_SEEDS = tuple(100 + r for r in range(N_RANDOM_REPS))
ADAPT_SEEDS = tuple(200 + r for r in range(N_RANDOM_REPS))
BASE_TREES = 35
FINETUNE_TREES = config.GBT_N_ESTIMATORS - BASE_TREES  # 15 -> 35 + 15 = 50 (exact ESP32 budget)
BUDGET = sandia_real_train.PRIMARY_BUDGET  # 0.20 FA/day
N_OOF_FOLDS = sandia_real_train.N_OOF_FOLDS  # 5
TRAIN_SEED = sandia_real_train.TRAIN_SEED  # 0
_GRACE_NS = int(metrics.GRACE / np.timedelta64(1, "ns"))
_SEC_NS = 1_000_000_000.0


# --- Fast, bit-identical 1-minute alarm rule & scorer (verified by unit test) -------------

def fast_alarm_rule_1min(score, thr, seg, persist=1, silence_n=sandia_transfer.SILENCE_1M):
    """Bit-identical fast counterpart of `sandia_transfer.alarm_rule_1min`."""
    n = len(score)
    out = np.zeros(n, dtype=bool)
    if n == 0:
        return out
    ok = (score >= thr) & np.isfinite(score)
    if persist == 1:
        cands = np.flatnonzero(ok)
    elif persist == 2:
        same_prev = np.zeros(n, dtype=bool)
        same_prev[1:] = seg[1:] == seg[:-1]
        ok_prev = np.zeros(n, dtype=bool)
        ok_prev[1:] = ok[:-1]
        cands = np.flatnonzero(ok & ok_prev & same_prev)
    else:
        return sandia_transfer.alarm_rule_1min(score, thr, seg, persist=persist, silence_n=silence_n)

    if len(cands) == 0:
        return out
    last_seg = None
    last_al = -10**9
    for idx in cands:
        i = int(idx)
        sg = seg[i]
        if sg != last_seg or (i - last_al) >= silence_n:
            out[i] = True
            last_seg = sg
            last_al = i
    return out


class FastScorer1Min:
    """Bit-identical NumPy counterpart of `sandia_transfer.Scorer1Min` (no pandas in inner loop)."""

    def __init__(self, frame, events, dates):
        self.dates = sorted(dates)
        mask = frame["date"].isin(self.dates).to_numpy()
        self.mask = mask
        ts = frame.loc[mask, "t_local"].to_numpy()
        self.ts_ns = pd.to_datetime(pd.Series(ts)).to_numpy(dtype="datetime64[ns]").astype(np.int64)
        self.obs_h = sandia_spikes.observation_hours_1min(ts, None)
        self.total_hours = float(self.obs_h.reindex(self.dates, fill_value=0.0).sum())
        self.valid_days = self.total_hours / metrics.DAY_H

        ev = events[events["date_local"].isin(self.dates)].reset_index(drop=True)
        spike_mask = (ev["class"] == "spike") & ev["valid"]
        sp = ev[spike_mask].reset_index(drop=True)
        other = ev[~spike_mask]

        self.s0 = pd.to_datetime(sp["start"]).to_numpy(dtype="datetime64[ns]").astype(np.int64)
        self.s1g = pd.to_datetime(sp["end"]).to_numpy(dtype="datetime64[ns]").astype(np.int64) + _GRACE_NS
        self.st = pd.to_datetime(sp["t_theta"]).to_numpy(dtype="datetime64[ns]").astype(np.int64)
        self.n_spikes = len(sp)
        cause_map = {c: i for i, c in enumerate(metrics.CAUSES)}
        self.cause_idx = np.array([cause_map[c] for c in sp["cause"]], dtype=np.int8)
        self.n_by_cause = [int((self.cause_idx == i).sum()) for i in range(len(metrics.CAUSES))]
        self.sp_order = np.argsort(self.s0, kind="mergesort")
        self.s0_ord = self.s0[self.sp_order]

        self.n0 = pd.to_datetime(other["start"]).to_numpy(dtype="datetime64[ns]").astype(np.int64)
        self.n1 = pd.to_datetime(other["end"]).to_numpy(dtype="datetime64[ns]").astype(np.int64)

    def match_arrays(self, alarms_sub):
        """Return (first_t_ns per spike [-1 if missed], fp_count, neutral_count)."""
        t_al = self.ts_ns[np.asarray(alarms_sub, dtype=bool)]
        first = np.full(self.n_spikes, -1, dtype=np.int64)
        fp = 0
        neutral = 0
        s0, s1g, n0, n1 = self.s0, self.s1g, self.n0, self.n1
        n_sp = self.n_spikes
        has_n = len(n0) > 0

        for t in t_al:
            matched = -1
            if n_sp:
                pos = int(np.searchsorted(self.s0_ord, t, side="right"))
                # Check candidate window (small lookback handles any grace overlap identically to flatnonzero[0])
                lo = max(0, pos - 4)
                best_k = n_sp
                for p in range(lo, pos):
                    k = int(self.sp_order[p])
                    if s0[k] <= t <= s1g[k] and k < best_k:
                        best_k = k
                if best_k < n_sp:
                    matched = best_k
            if matched >= 0:
                if first[matched] < 0:
                    first[matched] = t
            elif has_n and bool(np.any((n0 <= t) & (t <= n1))):
                neutral += 1
            else:
                fp += 1
        return first, fp, neutral

    def summarise_from_matches(self, first, fp):
        det = first >= 0
        tp = int(det.sum())
        n = self.n_spikes
        fn = n - tp
        prec = tp / (tp + fp) if (tp + fp) else np.nan
        rec = tp / (tp + fn) if (tp + fn) else np.nan
        f1 = (2.0 * prec * rec / (prec + rec)) if tp else 0.0
        fa_day = fp / self.valid_days if self.valid_days else np.nan
        lead_all = (self.st[det] - first[det]) / (_SEC_NS * 60.0) if tp else np.empty(0)
        out = {
            "spikes": int(n), "TP": tp, "FN": fn, "FP": int(fp),
            "precision": float(prec), "recall": float(rec), "F1": float(f1),
            "obs_hours": self.total_hours,
            "FA_per_day": float(fa_day),
            "lead_median_min": float(np.median(lead_all)) if len(lead_all) else np.nan,
        }
        for ci, c in enumerate(metrics.CAUSES):
            nc = self.n_by_cause[ci]
            mc = det & (self.cause_idx == ci)
            tpc = int(mc.sum())
            out[f"recall_{c}"] = float(tpc / nc) if nc else np.nan
            out[f"lead_median_min_{c}"] = (
                float(np.median((self.st[mc] - first[mc]) / (_SEC_NS * 60.0))) if tpc else np.nan
            )
        return out

    def __call__(self, alarms_sub):
        first, fp, _ = self.match_arrays(alarms_sub)
        return self.summarise_from_matches(first, fp)


class PrecomputedCusumIndex:
    """Precompute per-day CUSUM matches once on `val`, enabling O(N) subset scoring."""

    def __init__(self, frame, events, t_f, seg, pairs):
        self.dates = sorted(frame["date"].unique())
        self.date_to_idx = {d: i for i, d in enumerate(self.dates)}
        n_days = len(self.dates)
        ts = frame["t_local"].to_numpy()
        self.obs_h_day = (
            sandia_spikes.observation_hours_1min(ts, None)
            .reindex(self.dates, fill_value=0.0)
            .to_numpy(dtype=np.float64)
        )
        full_scorer = FastScorer1Min(frame, events, self.dates)
        ev = events[events["date_local"].isin(self.dates)].reset_index(drop=True)
        sp = ev[(ev["class"] == "spike") & ev["valid"]].reset_index(drop=True)
        self.sp_day = np.array([self.date_to_idx[d] for d in sp["date_local"]], dtype=np.int32)
        self.sp_cause = full_scorer.cause_idx
        self.sp_st = full_scorer.st
        self.n_spikes = len(sp)

        # Precompute day index per row in `frame` so FAs map directly to days
        row_day = np.array([self.date_to_idx[d] for d in frame["date"]], dtype=np.int32)
        ts_ns = full_scorer.ts_ns
        s0, s1g, n0, n1 = full_scorer.s0, full_scorer.s1g, full_scorer.n0, full_scorer.n1
        sp_order, s0_ord = full_scorer.sp_order, full_scorer.s0_ord
        has_n = len(n0) > 0
        n_sp = self.n_spikes

        self.pairs = list(pairs)
        self.first_mat = np.full((len(self.pairs), n_sp), -1, dtype=np.int64)
        self.fp_day_mat = np.zeros((len(self.pairs), n_days), dtype=np.int32)

        for pi, (k, hh) in enumerate(self.pairs):
            al = sandia_transfer.cusum_inc_alarms_1min(t_f, seg, k, hh)
            al_idx = np.flatnonzero(al)
            for idx in al_idx:
                t = ts_ns[idx]
                matched = -1
                if n_sp:
                    pos = int(np.searchsorted(s0_ord, t, side="right"))
                    lo = max(0, pos - 4)
                    best_k = n_sp
                    for p in range(lo, pos):
                        sk = int(sp_order[p])
                        if s0[sk] <= t <= s1g[sk] and sk < best_k:
                            best_k = sk
                    if best_k < n_sp:
                        matched = best_k
                if matched >= 0:
                    if self.first_mat[pi, matched] < 0:
                        self.first_mat[pi, matched] = t
                elif has_n and bool(np.any((n0 <= t) & (t <= n1))):
                    pass
                else:
                    self.fp_day_mat[pi, row_day[idx]] += 1

    def score_subset(self, sub_days):
        """Return list of `((kappa, h), summary_dict)` over all 460 settings on `sub_days`."""
        d_idx = np.array([self.date_to_idx[d] for d in sub_days], dtype=np.int32)
        day_mask = np.zeros(len(self.dates), dtype=bool)
        day_mask[d_idx] = True
        sp_mask = day_mask[self.sp_day]
        valid_days = float(self.obs_h_day[d_idx].sum()) / metrics.DAY_H

        sp_c = self.sp_cause[sp_mask]
        sp_st = self.sp_st[sp_mask]
        n = int(sp_mask.sum())
        n_by_c = [int((sp_c == ci).sum()) for ci in range(len(metrics.CAUSES))]
        first_sub = self.first_mat[:, sp_mask]
        fp_tot = self.fp_day_mat[:, d_idx].sum(axis=1)

        out = []
        for pi, pair in enumerate(self.pairs):
            f_row = first_sub[pi]
            det = f_row >= 0
            tp = int(det.sum())
            fp = int(fp_tot[pi])
            fn = n - tp
            prec = tp / (tp + fp) if (tp + fp) else np.nan
            rec = tp / (tp + fn) if (tp + fn) else np.nan
            f1 = (2.0 * prec * rec / (prec + rec)) if tp else 0.0
            fa_day = fp / valid_days if valid_days else np.nan
            lead_all = (sp_st[det] - f_row[det]) / (_SEC_NS * 60.0) if tp else np.empty(0)
            summ = {
                "spikes": n, "TP": tp, "FN": fn, "FP": fp,
                "precision": float(prec), "recall": float(rec), "F1": float(f1),
                "FA_per_day": float(fa_day),
                "lead_median_min": float(np.median(lead_all)) if len(lead_all) else np.nan,
            }
            for ci, c in enumerate(metrics.CAUSES):
                nc = n_by_c[ci]
                mc = det & (sp_c == ci)
                tpc = int(mc.sum())
                summ[f"recall_{c}"] = float(tpc / nc) if nc else np.nan
                summ[f"lead_median_min_{c}"] = (
                    float(np.median((sp_st[mc] - f_row[mc]) / (_SEC_NS * 60.0))) if tpc else np.nan
                )
            out.append((pair, summ))
        return out


# --- LightGBM training, OOF tuning, and selection -----------------------------------------

def _train_gbt_subset(X, y, use, n_estimators=config.GBT_N_ESTIMATORS, weighting="none",
                      seed=TRAIN_SEED, init_model_str=None):
    """Fit LightGBM within ESP32 depth/leaf bounds, with small-N positive-count guard."""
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
        random_state=seed,
        deterministic=True,
        force_row_wise=True,
        n_jobs=1,
        verbose=-1,
    )
    init_booster = lgb.Booster(model_str=init_model_str) if init_model_str is not None else None
    clf.fit(Xt, yt, feature_name=list(sandia_transfer.NAMES), init_model=init_booster)
    return clf


def _pick_at_budget_with_fallback(scored, budget=BUDGET):
    """Primary §8.3 selection at `FA_per_day <= budget`, falling back to lowest FA/day."""
    pick = sandia_real_train._pick_max_recall(scored, budget, target_cause=None)
    if pick is not None:
        return pick
    best = None
    for setting, summ in scored:
        rec = float(summ["recall"]) if np.isfinite(summ["recall"]) else -1.0
        rnon = float(summ["recall_non_irradiance"]) if np.isfinite(summ["recall_non_irradiance"]) else -1.0
        lead = float(summ["lead_median_min"]) if np.isfinite(summ["lead_median_min"]) else -1e9
        key = (-float(summ["FA_per_day"]), rec, rnon, lead)
        if best is None or key > best[0]:
            best = (key, (setting, summ))
    return best[1]


def _oof_probs_subset(sub_frame, X_sub, y_sub, use_sub, weighting="none",
                      n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, init_model_str=None,
                      n_estimators=config.GBT_N_ESTIMATORS):
    """Blocked whole-day OOF probabilities strictly inside `sub_frame`."""
    days = sorted(sub_frame["date"].unique())
    k_folds = min(int(n_folds), len(days))
    folds = sandia_real_train.blocked_day_folds(days, n_folds=k_folds)
    p_oof = np.full(len(sub_frame), np.nan, dtype=np.float64)
    ok_all = np.isfinite(X_sub).all(axis=1)
    dates_arr = sub_frame["date"].to_numpy()
    base_fallback = lgb.Booster(model_str=init_model_str) if init_model_str is not None else None

    for fold_days in folds:
        is_hold = np.isin(dates_arr, fold_days)
        is_tr = ~is_hold
        clf = _train_gbt_subset(
            X_sub[is_tr], y_sub[is_tr], use_sub[is_tr],
            n_estimators=n_estimators, weighting=weighting,
            seed=seed, init_model_str=init_model_str,
        )
        pred_mask = is_hold & ok_all
        if not pred_mask.any():
            continue
        if clf is not None:
            p_oof[pred_mask] = clf.booster_.predict(X_sub[pred_mask])
        elif base_fallback is not None:
            p_oof[pred_mask] = base_fallback.predict(X_sub[pred_mask])
        else:
            p_oof[pred_mask] = 0.0
    return p_oof


def _score_probs_grid(p_arr, seg, fast_scorer, persist):
    return [
        (thr, fast_scorer(fast_alarm_rule_1min(p_arr, thr, seg, persist=persist)))
        for thr in sandia_real_train.P_GRID_DENSE
    ]


def _oracle_test_at_budget(p_test, seg_test, fast_test_scorer, persist, budget=BUDGET):
    scored = _score_probs_grid(p_test, seg_test, fast_test_scorer, persist)
    pick = sandia_real_train._pick_max_recall(scored, budget, target_cause=None)
    if pick is None:
        return np.nan, np.nan, np.nan
    _, summ = pick
    return (
        float(summ["recall"]),
        float(summ["recall_non_irradiance"]),
        float(summ["FA_per_day"]),
    )


def _eval_record(experiment, regime, rep, n_days, detector, sub_days, sub_spikes,
                 setting_str, val_summ, test_summ, oracle_rec, oracle_non, oracle_fa):
    return {
        "experiment": experiment,
        "regime": regime,
        "rep": int(rep),
        "n_days": int(n_days),
        "detector": detector,
        "date_start": sub_days[0],
        "date_end": sub_days[-1],
        "n_train_valid_spikes": int(sub_spikes),
        "setting": setting_str,
        "train_FA_per_day": float(val_summ["FA_per_day"]),
        "train_recall": float(val_summ["recall"]),
        "train_recall_non_irradiance": float(val_summ["recall_non_irradiance"]),
        "test_FA_per_day": float(test_summ["FA_per_day"]),
        "test_recall": float(test_summ["recall"]),
        "test_recall_non_irradiance": float(test_summ["recall_non_irradiance"]),
        "test_recall_irradiance": float(test_summ["recall_irradiance"]),
        "test_recall_mixed": float(test_summ["recall_mixed"]),
        "test_precision": float(test_summ["precision"]),
        "test_F1": float(test_summ["F1"]),
        "test_lead_median_min": float(test_summ["lead_median_min"]),
        "test_oracle_02_recall": float(oracle_rec),
        "test_oracle_02_recall_non_irradiance": float(oracle_non),
        "test_oracle_02_FA_per_day": float(oracle_fa),
    }


def _tune_cold_nasim_on_subset(sub_frame, X_sub, y_sub, use_sub, sub_scorer,
                               X_test, seg_test, test_scorer,
                               n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, budget=BUDGET):
    """Exact same own-days-only tuning rule as `sandia_real_train.train_and_tune_on_val`."""
    seg_sub = sub_frame["segment"].to_numpy()
    candidates = []
    for w_mode in sandia_real_train.GBT_WEIGHTINGS:
        p_oof = _oof_probs_subset(
            sub_frame, X_sub, y_sub, use_sub,
            weighting=w_mode, n_folds=n_folds, seed=seed,
            n_estimators=config.GBT_N_ESTIMATORS,
        )
        for pers in sandia_real_train.GBT_PERSISTS:
            scored = _score_probs_grid(p_oof, seg_sub, sub_scorer, pers)
            thr, summ = _pick_at_budget_with_fallback(scored, budget=budget)
            r_all = float(summ["recall"]) if np.isfinite(summ["recall"]) else -1.0
            r_non = float(summ["recall_non_irradiance"]) if np.isfinite(summ["recall_non_irradiance"]) else -1.0
            lead = float(summ["lead_median_min"]) if np.isfinite(summ["lead_median_min"]) else -1e9
            fa = float(summ["FA_per_day"]) if np.isfinite(summ["FA_per_day"]) else 1e9
            meets = 1 if fa <= budget + 1e-12 else 0
            rank = (meets, r_all if meets else -fa, r_non, lead, -fa)
            candidates.append((rank, w_mode, pers, thr, summ))

    _, best_w, best_p, best_thr, val_summ = max(candidates, key=lambda item: item[0])
    final_clf = _train_gbt_subset(
        X_sub, y_sub, use_sub,
        n_estimators=config.GBT_N_ESTIMATORS, weighting=best_w, seed=seed,
    )
    if final_clf is not None:
        p_test = sandia_real_train.predict_proba_booster(final_clf.booster_, X_test)
    else:
        p_test = np.zeros(len(X_test), dtype=np.float64)
    al_test = fast_alarm_rule_1min(p_test, best_thr, seg_test, persist=best_p)
    test_summ = test_scorer(al_test)
    oracle = _oracle_test_at_budget(p_test, seg_test, test_scorer, best_p, budget=budget)
    return (
        f"w={best_w},persist={best_p},p>={best_thr:.3g}",
        val_summ,
        test_summ,
        oracle,
    )


def _tune_finetuned_nasim_on_subset(sub_frame, X_sub, y_sub, use_sub, sub_scorer,
                                    base35_str, base50_booster,
                                    X_test, seg_test, test_scorer,
                                    n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, budget=BUDGET):
    """Warm-start fine-tune (+15 trees onto 35-tree Feb-Apr base) + threshold-only sensitivity."""
    seg_sub = sub_frame["segment"].to_numpy()

    # (a) Warm-start fine-tune: 35 base trees + 15 local trees = 50 trees total
    p_oof_ft = _oof_probs_subset(
        sub_frame, X_sub, y_sub, use_sub,
        weighting="none", n_folds=n_folds, seed=seed,
        init_model_str=base35_str, n_estimators=FINETUNE_TREES,
    )
    ft_cands = []
    for pers in sandia_real_train.GBT_PERSISTS:
        scored = _score_probs_grid(p_oof_ft, seg_sub, sub_scorer, pers)
        thr, summ = _pick_at_budget_with_fallback(scored, budget=budget)
        r_all = float(summ["recall"]) if np.isfinite(summ["recall"]) else -1.0
        r_non = float(summ["recall_non_irradiance"]) if np.isfinite(summ["recall_non_irradiance"]) else -1.0
        lead = float(summ["lead_median_min"]) if np.isfinite(summ["lead_median_min"]) else -1e9
        fa = float(summ["FA_per_day"]) if np.isfinite(summ["FA_per_day"]) else 1e9
        meets = 1 if fa <= budget + 1e-12 else 0
        ft_cands.append(((meets, r_all if meets else -fa, r_non, lead, -fa), pers, thr, summ))
    _, ft_pers, ft_thr, ft_val_summ = max(ft_cands, key=lambda item: item[0])

    ft_clf = _train_gbt_subset(
        X_sub, y_sub, use_sub,
        n_estimators=FINETUNE_TREES, weighting="none", seed=seed,
        init_model_str=base35_str,
    )
    if ft_clf is not None:
        assert ft_clf.booster_.num_trees() == config.GBT_N_ESTIMATORS
        p_test_ft = sandia_real_train.predict_proba_booster(ft_clf.booster_, X_test)
    else:
        p_test_ft = sandia_real_train.predict_proba_booster(lgb.Booster(model_str=base35_str), X_test)
    ft_test_summ = test_scorer(
        fast_alarm_rule_1min(p_test_ft, ft_thr, seg_test, persist=ft_pers)
    )
    ft_oracle = _oracle_test_at_budget(p_test_ft, seg_test, test_scorer, ft_pers, budget=budget)

    # (b) Threshold-recalibration-only sensitivity on the frozen 50-tree Feb-Apr model
    p_sub_50 = sandia_real_train.predict_proba_booster(base50_booster, X_sub)
    tr_cands = []
    for pers in sandia_real_train.GBT_PERSISTS:
        scored = _score_probs_grid(p_sub_50, seg_sub, sub_scorer, pers)
        thr, summ = _pick_at_budget_with_fallback(scored, budget=budget)
        r_all = float(summ["recall"]) if np.isfinite(summ["recall"]) else -1.0
        r_non = float(summ["recall_non_irradiance"]) if np.isfinite(summ["recall_non_irradiance"]) else -1.0
        lead = float(summ["lead_median_min"]) if np.isfinite(summ["lead_median_min"]) else -1e9
        fa = float(summ["FA_per_day"]) if np.isfinite(summ["FA_per_day"]) else 1e9
        meets = 1 if fa <= budget + 1e-12 else 0
        tr_cands.append(((meets, r_all if meets else -fa, r_non, lead, -fa), pers, thr, summ))
    _, tr_pers, tr_thr, tr_val_summ = max(tr_cands, key=lambda item: item[0])
    p_test_50 = sandia_real_train.predict_proba_booster(base50_booster, X_test)
    tr_test_summ = test_scorer(
        fast_alarm_rule_1min(p_test_50, tr_thr, seg_test, persist=tr_pers)
    )
    tr_oracle = _oracle_test_at_budget(p_test_50, seg_test, test_scorer, tr_pers, budget=budget)

    return (
        (f"35+15trees,persist={ft_pers},p>={ft_thr:.3g}", ft_val_summ, ft_test_summ, ft_oracle),
        (f"50base,recal_persist={tr_pers},p>={tr_thr:.3g}", tr_val_summ, tr_test_summ, tr_oracle),
    )


def sample_day_subsets(all_days, sizes, seeds):
    """Build deterministic chronological-prefix and random whole-day subsets."""
    all_days = sorted(all_days)
    subsets = []
    for n in sizes:
        if n >= len(all_days):
            continue
        subsets.append(("prefix", 0, int(n), all_days[:n]))
        for rep, seed in enumerate(seeds):
            rng = np.random.default_rng(int(seed) + int(n) * 1000)
            chosen = sorted(rng.choice(all_days, size=int(n), replace=False).tolist())
            subsets.append(("random", rep, int(n), chosen))
    subsets.append(("prefix", 0, len(all_days), list(all_days)))
    return subsets


def summarize_learning_curve(df):
    """Aggregate prefix and random-subset medians/IQRs and find the crossover day count."""
    summary_rows = []
    for (exp, det, n_days), g in df.groupby(["experiment", "detector", "n_days"], sort=True):
        pref = g[g["regime"] == "prefix"]
        rand = g[g["regime"] == "random"]
        rec = {
            "experiment": exp,
            "detector": det,
            "n_days": int(n_days),
            "n_random": int(len(rand)),
        }
        for col in ("test_recall_non_irradiance", "test_recall", "test_FA_per_day",
                    "test_oracle_02_recall_non_irradiance", "test_oracle_02_recall"):
            rec[f"prefix_{col}"] = float(pref[col].iloc[0]) if len(pref) else np.nan
            if len(rand):
                rec[f"rand_med_{col}"] = float(rand[col].median())
                rec[f"rand_min_{col}"] = float(rand[col].min())
                rec[f"rand_max_{col}"] = float(rand[col].max())
                rec[f"rand_q25_{col}"] = float(rand[col].quantile(0.25))
                rec[f"rand_q75_{col}"] = float(rand[col].quantile(0.75))
            else:
                for stat in ("med", "min", "max", "q25", "q75"):
                    rec[f"rand_{stat}_{col}"] = rec[f"prefix_{col}"]
        summary_rows.append(rec)
    sum_df = pd.DataFrame(summary_rows)

    def _find_crossover(exp_name, nasim_det, cusum_det):
        sub = sum_df[sum_df["experiment"] == exp_name]
        ns = sorted(sub["n_days"].unique())
        per_n = []
        for n in ns:
            rn = sub[(sub["detector"] == nasim_det) & (sub["n_days"] == n)]
            rc = sub[(sub["detector"] == cusum_det) & (sub["n_days"] == n)]
            if not len(rn) or not len(rc):
                continue
            rn, rc = rn.iloc[0], rc.iloc[0]
            pref_ok = bool(
                (rn["prefix_test_recall_non_irradiance"] > rc["prefix_test_recall_non_irradiance"])
                and (rn["prefix_test_recall"] > rc["prefix_test_recall"])
                and (rn["prefix_test_FA_per_day"] <= BUDGET + 1e-9)
                and (rn["prefix_test_FA_per_day"] <= rc["prefix_test_FA_per_day"] + 0.02)
            )
            rand_ok = bool(
                (rn["rand_med_test_recall_non_irradiance"] > rc["rand_med_test_recall_non_irradiance"])
                and (rn["rand_med_test_recall"] > rc["rand_med_test_recall"])
                and (rn["rand_med_test_FA_per_day"] <= BUDGET + 1e-9)
                and (rn["rand_med_test_FA_per_day"] <= rc["rand_med_test_FA_per_day"] + 0.02)
            )
            oracle_ok = bool(
                (rn["prefix_test_oracle_02_recall_non_irradiance"] > rc["prefix_test_oracle_02_recall_non_irradiance"])
                and (rn["rand_med_test_oracle_02_recall_non_irradiance"] > rc["rand_med_test_oracle_02_recall_non_irradiance"])
            )
            per_n.append({
                "n_days": int(n),
                "prefix_beats_cusum": pref_ok,
                "random_median_beats_cusum": rand_ok,
                "both_beat_cusum": bool(pref_ok and rand_ok),
                "oracle_02_beats_cusum": oracle_ok,
            })
        strict_n = None
        for i, item in enumerate(per_n):
            if item["both_beat_cusum"] and all(x["both_beat_cusum"] for x in per_n[i:]):
                strict_n = item["n_days"]
                break
        rand_only_n = None
        for i, item in enumerate(per_n):
            if item["random_median_beats_cusum"] and all(x["random_median_beats_cusum"] for x in per_n[i:]):
                rand_only_n = item["n_days"]
                break
        oracle_n = None
        for i, item in enumerate(per_n):
            if item["oracle_02_beats_cusum"] and all(x["oracle_02_beats_cusum"] for x in per_n[i:]):
                oracle_n = item["n_days"]
                break
        return {
            "strict_both_prefix_and_random_median_days": strict_n,
            "random_median_days": rand_only_n,
            "oracle_02_days": oracle_n,
            "per_n": per_n,
        }

    cross = {
        "cold_start": _find_crossover("cold_start", "NASIM-GBT", "CUSUM"),
        "pretrain_feb_apr_finetune": _find_crossover(
            "pretrain_feb_apr_finetune", "NASIM-GBT (fine-tuned)", "CUSUM (later days)"
        ),
    }
    return sum_df, cross


def run_learning_curve(val_frame, val_events, test_frame, test_events, site=None,
                       cold_sizes=COLD_SIZES, adapt_sizes=ADAPT_SIZES,
                       cold_seeds=COLD_SEEDS, adapt_seeds=ADAPT_SEEDS,
                       pretrain_end_date=PRETRAIN_END_DATE,
                       out_dir=DEFAULT_OUT, log=print):
    """Run both cold-start and pre-train/fine-tune learning curves and save CSV/JSON."""
    site = site or val_frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    val_dates = sorted(val_frame["date"].unique())
    test_dates = sorted(test_frame["date"].unique())
    log(f"[Learning curve] Precomputing 1-min features & 460 CUSUM day-tables on val ({len(val_dates)}d) "
        f"and test ({len(test_dates)}d) ...")

    X_val, t_f_val = sandia_transfer.build_features_1min(val_frame, site=site)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    seg_val = val_frame["segment"].to_numpy()
    dates_val_arr = val_frame["date"].to_numpy()

    X_test, t_f_test = sandia_transfer.build_features_1min(test_frame, site=site)
    seg_test = test_frame["segment"].to_numpy()
    test_scorer = FastScorer1Min(test_frame, test_events, test_dates)

    cusum_pairs = list(itertools.product(sandia_real_train.KAPPA_GRID_DENSE, sandia_real_train.H_GRID_DENSE))
    cusum_val_idx = PrecomputedCusumIndex(val_frame, val_events, t_f_val, seg_val, cusum_pairs)
    cusum_test_scores = {
        (k, hh): test_scorer(sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, k, hh))
        for k, hh in cusum_pairs
    }
    pick_ora_c = sandia_real_train._pick_max_recall(list(cusum_test_scores.items()), BUDGET, target_cause=None)
    cusum_oracle = (
        (float(pick_ora_c[1]["recall"]),
         float(pick_ora_c[1]["recall_non_irradiance"]),
         float(pick_ora_c[1]["FA_per_day"]))
        if pick_ora_c is not None else (np.nan, np.nan, np.nan)
    )

    rows = []

    # --- Experiment 1: Cold-start learning curve ---
    cold_subsets = sample_day_subsets(val_dates, cold_sizes, cold_seeds)
    log(f"[Learning curve] Experiment 1 (cold-start): {len(cold_subsets)} subsets ...")
    for si, (regime, rep, n_days, sub_days) in enumerate(cold_subsets, 1):
        sub_mask = np.isin(dates_val_arr, sub_days)
        sub_frame = val_frame.loc[sub_mask].reset_index(drop=True)
        sub_ev = val_events[val_events["date_local"].isin(sub_days)].reset_index(drop=True)
        sub_spikes = int(((sub_ev["class"] == "spike") & sub_ev["valid"]).sum())
        sub_scorer = FastScorer1Min(sub_frame, sub_ev, sub_days)

        c_scored = cusum_val_idx.score_subset(sub_days)
        (bk, bh), c_val = _pick_at_budget_with_fallback(c_scored, budget=BUDGET)
        c_test = cusum_test_scores[(bk, bh)]
        rows.append(_eval_record(
            "cold_start", regime, rep, n_days, "CUSUM", sub_days, sub_spikes,
            f"kappa={bk:g},h={bh:g}", c_val, c_test, *cusum_oracle,
        ))

        n_set, n_val, n_test, n_ora = _tune_cold_nasim_on_subset(
            sub_frame, X_val[sub_mask], y_val[sub_mask], use_val[sub_mask], sub_scorer,
            X_test, seg_test, test_scorer, n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, budget=BUDGET,
        )
        rows.append(_eval_record(
            "cold_start", regime, rep, n_days, "NASIM-GBT", sub_days, sub_spikes,
            n_set, n_val, n_test, *n_ora,
        ))
        if si % 5 == 0 or si == len(cold_subsets):
            log(f"  cold-start {si}/{len(cold_subsets)} done (last: {regime} N={n_days})")

    # --- Experiment 2: Pre-train Feb-Apr, fine-tune on N later days (May 1 - Jul 16) ---
    pre_days = [d for d in val_dates if d <= pretrain_end_date]
    later_days = [d for d in val_dates if d > pretrain_end_date]
    if len(pre_days) >= N_OOF_FOLDS and len(later_days) >= min(adapt_sizes):
        log(f"[Learning curve] Experiment 2 (pre-train {pre_days[0]}..{pre_days[-1]} [{len(pre_days)}d], "
            f"fine-tune on {later_days[0]}..{later_days[-1]} [{len(later_days)}d]) ...")
        pre_mask = np.isin(dates_val_arr, pre_days)
        pre_frame = val_frame.loc[pre_mask].reset_index(drop=True)
        pre_ev = val_events[val_events["date_local"].isin(pre_days)].reset_index(drop=True)
        pre_spikes = int(((pre_ev["class"] == "spike") & pre_ev["valid"]).sum())
        pre_scorer = FastScorer1Min(pre_frame, pre_ev, pre_days)

        base35_clf = _train_gbt_subset(
            X_val[pre_mask], y_val[pre_mask], use_val[pre_mask],
            n_estimators=BASE_TREES, weighting="none", seed=TRAIN_SEED,
        )
        base35_str = base35_clf.booster_.model_to_string()

        base50_clf = _train_gbt_subset(
            X_val[pre_mask], y_val[pre_mask], use_val[pre_mask],
            n_estimators=config.GBT_N_ESTIMATORS, weighting="none", seed=TRAIN_SEED,
        )
        p_oof_pre50 = _oof_probs_subset(
            pre_frame, X_val[pre_mask], y_val[pre_mask], use_val[pre_mask],
            weighting="none", n_folds=N_OOF_FOLDS, seed=TRAIN_SEED,
            n_estimators=config.GBT_N_ESTIMATORS,
        )
        seg_pre = pre_frame["segment"].to_numpy()
        z_cands = []
        for pers in sandia_real_train.GBT_PERSISTS:
            scored = _score_probs_grid(p_oof_pre50, seg_pre, pre_scorer, pers)
            thr, summ = _pick_at_budget_with_fallback(scored, budget=BUDGET)
            fa = float(summ["FA_per_day"])
            meets = 1 if fa <= BUDGET + 1e-12 else 0
            z_cands.append(((meets, float(summ["recall"]) if meets else -fa,
                             float(summ["recall_non_irradiance"]), -fa), pers, thr, summ))
        _, z_pers, z_thr, z_val_summ = max(z_cands, key=lambda item: item[0])
        p_test_pre50 = sandia_real_train.predict_proba_booster(base50_clf.booster_, X_test)
        z_test_summ = test_scorer(
            fast_alarm_rule_1min(p_test_pre50, z_thr, seg_test, persist=z_pers)
        )
        z_oracle = _oracle_test_at_budget(p_test_pre50, seg_test, test_scorer, z_pers, budget=BUDGET)

        c0_scored = cusum_val_idx.score_subset(pre_days)
        (bk0, bh0), c0_val = _pick_at_budget_with_fallback(c0_scored, budget=BUDGET)
        c0_test = cusum_test_scores[(bk0, bh0)]
        rows.append(_eval_record(
            "pretrain_feb_apr_finetune", "prefix", 0, 0, "CUSUM (later days)",
            pre_days, pre_spikes, f"kappa={bk0:g},h={bh0:g}", c0_val, c0_test, *cusum_oracle,
        ))
        rows.append(_eval_record(
            "pretrain_feb_apr_finetune", "prefix", 0, 0, "NASIM-GBT (fine-tuned)",
            pre_days, pre_spikes, f"50base_zeroshot,persist={z_pers},p>={z_thr:.3g}",
            z_val_summ, z_test_summ, *z_oracle,
        ))
        rows.append(_eval_record(
            "pretrain_feb_apr_finetune", "prefix", 0, 0, "NASIM-GBT (threshold-recal only)",
            pre_days, pre_spikes, f"50base_zeroshot,persist={z_pers},p>={z_thr:.3g}",
            z_val_summ, z_test_summ, *z_oracle,
        ))

        adapt_subsets = sample_day_subsets(later_days, adapt_sizes, adapt_seeds)
        for si, (regime, rep, n_days, sub_days) in enumerate(adapt_subsets, 1):
            sub_mask = np.isin(dates_val_arr, sub_days)
            sub_frame = val_frame.loc[sub_mask].reset_index(drop=True)
            sub_ev = val_events[val_events["date_local"].isin(sub_days)].reset_index(drop=True)
            sub_spikes = int(((sub_ev["class"] == "spike") & sub_ev["valid"]).sum())
            sub_scorer = FastScorer1Min(sub_frame, sub_ev, sub_days)

            c_scored = cusum_val_idx.score_subset(sub_days)
            (bk, bh), c_val = _pick_at_budget_with_fallback(c_scored, budget=BUDGET)
            c_test = cusum_test_scores[(bk, bh)]
            rows.append(_eval_record(
                "pretrain_feb_apr_finetune", regime, rep, n_days, "CUSUM (later days)",
                sub_days, sub_spikes, f"kappa={bk:g},h={bh:g}", c_val, c_test, *cusum_oracle,
            ))

            (ft_set, ft_val, ft_test, ft_ora), (tr_set, tr_val, tr_test, tr_ora) = (
                _tune_finetuned_nasim_on_subset(
                    sub_frame, X_val[sub_mask], y_val[sub_mask], use_val[sub_mask], sub_scorer,
                    base35_str, base50_clf.booster_, X_test, seg_test, test_scorer,
                    n_folds=N_OOF_FOLDS, seed=TRAIN_SEED, budget=BUDGET,
                )
            )
            rows.append(_eval_record(
                "pretrain_feb_apr_finetune", regime, rep, n_days, "NASIM-GBT (fine-tuned)",
                sub_days, sub_spikes, ft_set, ft_val, ft_test, *ft_ora,
            ))
            rows.append(_eval_record(
                "pretrain_feb_apr_finetune", regime, rep, n_days, "NASIM-GBT (threshold-recal only)",
                sub_days, sub_spikes, tr_set, tr_val, tr_test, *tr_ora,
            ))
            if si % 5 == 0 or si == len(adapt_subsets):
                log(f"  fine-tune {si}/{len(adapt_subsets)} done (last: {regime} N={n_days})")

    res_df = pd.DataFrame(rows)
    sum_df, crossover = summarize_learning_curve(res_df)
    res_df.to_csv(out_dir / "learning_curve_runs.csv", index=False)
    sum_df.to_csv(out_dir / "learning_curve_summary.csv", index=False)
    meta = {
        "secondary_analysis_note": (
            "Sandia 2020 test split (2020-07-17..2020-12-31) was already evaluated in prior "
            "studies; this learning curve is a secondary analysis (docs/PREREGISTRATION.md §10.1)."
        ),
        "val_dates": [val_dates[0], val_dates[-1], len(val_dates)],
        "pretrain_dates": [pre_days[0], pre_days[-1], len(pre_days)] if pre_days else [],
        "later_pool_dates": [later_days[0], later_days[-1], len(later_days)] if later_days else [],
        "test_dates": [test_dates[0], test_dates[-1], len(test_dates)],
        "target_FA_per_day": BUDGET,
        "crossover": crossover,
    }
    (out_dir / "learning_curve_summary.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"runs": res_df, "summary": sum_df, "meta": meta}


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Sandia 2020 secondary learning-curve analysis (§10.1)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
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

    res = run_learning_curve(val_frame, val_events, test_frame, test_events,
                             site=df.attrs["site"], out_dir=a.out)
    cols = [
        "experiment", "detector", "n_days",
        "prefix_test_recall_non_irradiance", "rand_med_test_recall_non_irradiance",
        "prefix_test_recall", "rand_med_test_recall",
        "prefix_test_FA_per_day", "rand_med_test_FA_per_day",
        "rand_med_test_oracle_02_recall_non_irradiance",
    ]
    print("\n=== LEARNING CURVE SUMMARY (SECONDARY ANALYSIS, SANDIA 2020 TEST) ===")
    print(res["summary"][cols].to_string(index=False))
    print("\n=== CROSSOVER ANALYSIS ===")
    print(json.dumps(res["meta"]["crossover"], indent=2))


if __name__ == "__main__":
    main()
