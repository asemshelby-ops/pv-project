"""Zero-retraining external transfer evaluation on Sandia PSEL 2020 1-minute data
(pre-registered in docs/PREREGISTRATION.md §7.4-7.6).

Compares five causal detectors at 1-minute resolution without retraining NASIM-GBT:
  1. Threshold (fixed 3.0 degC and tuned 1.0..4.0 degC)   -- 10-min temperature rise
  2. CUSUM (increment CUSUM)                              -- kappa scaled 6x to degC/min
  3. Short-window slope                                   -- 2-min temperature rise
  4. Irradiance step (dG/dt)                              -- 2-min absolute POA rise
  5. NASIM-GBT (frozen synthetic model, zero retraining)  -- parsed directly from
     `export/c/generated/nasim_model_nowind.c` (50 trees, 10 hybrid no-wind features,
     trained on synthetic 10-s Makkah hard-variant seed 5).

All features and baselines preserve physical durations (2, 5, 10 min windows; 10-min
warm-up; 10-min post-alarm silence) and reset at every segment boundary (day boundary
or missing 1-min row). See `FEATURE_CHANGES_1MIN` for the complete list of changes
relative to the 10-s Makkah implementation.
"""
import itertools
import json
import math
import pathlib
import re

import numpy as np
import pandas as pd

import config
from analysis import detection, metrics, sandia_ingest, sandia_spikes
from data.schema import BACK_SENSORS
from detect.features import feature_names
from sim import thermal

DT_S = sandia_ingest.DT_S  # 60.0 s
N2_1M = 2
N5_1M = 5
N10_1M = config.DET_WINDOW_MIN        # 10 samples = 10 min
SILENCE_1M = config.SILENCE_MIN       # 10 samples = 10 min
WARMUP_1M = N10_1M                    # 10 samples = 10 min (MEDIAN_N = 1)
CUSUM_S_SCALE_1M = DT_S / config.DT_S  # 6.0: exact piecewise-constant equiv. of six 10-s steps

FROZEN_MODEL_C = pathlib.Path("export/c/generated/nasim_model_nowind.c")
FROZEN_TUNED_H = pathlib.Path("export/c/generated/nasim_tuned.h")

NAMES = feature_names(use_wind=False, hybrid=True)  # exact 10-feature order of nasim_model_nowind.c
THR_FIXED = "Threshold (fixed 3.0)"
THR_TUNED = "Threshold (tuned)"
CUSUM_NAME = "CUSUM"
SLOPE_NAME = "Short-window slope"
DG_DT_NAME = "Irradiance step (dG/dt)"
NASIM_NAME = "NASIM-GBT"
SWEPT_DETECTORS = [THR_TUNED, CUSUM_NAME, SLOPE_NAME, DG_DT_NAME, NASIM_NAME]

THR_GRID = list(detection.THR_GRID)
KAPPA_GRID_1M = [round(k * CUSUM_S_SCALE_1M, 4) for k in detection.KAPPA_GRID]  # degC/min
H_GRID = list(detection.H_GRID)
SLOPE_GRID = list(detection.SLOPE_GRID)
DG_DT_GRID = list(detection.DG_DT_GRID)
P_GRID_EXT = [0.005, 0.01, 0.02, 0.03] + list(detection.P_GRID) + [0.998, 0.999]
BUDGETS = (0.05, 0.1, 0.2, 0.5, 1.0)  # pre-registered §7.5 (primary: 0.2 FA/day)

# Explicit manifest of every change made to run 10-s Makkah NASIM features at 1-min Sandia
FEATURE_CHANGES_1MIN = [
    ("dt_s", "10.0 s", "60.0 s", "Sandia PSEL dataset is 1-minute averages"),
    ("MEDIAN_N", "3 samples (30 s)", "1 sample (disabled)",
     "1-min averages already integrate 1-5 s raw RTD readings; a 3-sample median at 1 min "
     "would impose a 3-min causal lag filter"),
    ("N2, N5, N10", "12, 30, 60 samples", "2, 5, 10 samples",
     "Preserves exact 2-, 5-, and 10-min physical windows"),
    ("warm-up & silence", "62 & 60 samples (10.3 & 10 min)", "10 & 10 samples (10 & 10 min)",
     "Preserves 10-min warm-up and 10-min post-alarm silence"),
    ("rise_2m, rise_5m, rise_10m", "T[k] - T[k-{12,30,60}]", "T[k] - T[k-{2,5,10}]",
     "Identical physical units (degC) over 2, 5, 10 min"),
    ("g_change_2m", "(G[k]-G[k-12])/max(G[k-12],50)", "(G[k]-G[k-2])/max(G[k-2],50)",
     "Identical 2-min relative POA change"),
    ("g_range_10m", "max-min over 61 ten-sec samples / max(G,50)",
     "max-min over 11 one-min averages / max(G,50)",
     "Same 10-min span; sub-minute cloud spikes are smoothed by 1-min averaging"),
    ("cos_zenith, kc", "Makkah (21.42 N, 39.83 E, UTC+3, 20 deg tilt)",
     "Sandia PSEL (35.0545 N, 106.54 W, UTC-7 MST, 35 deg tilt, 180 deg az)",
     "Site solar geometry required so cos_zenith and clear-sky index kc are physically valid"),
    ("excess_per_g", "(T - Ta) / max(G, 50) * 1000", "Unchanged formula",
     "Identical units (degC / (kW/m2)); differs in distribution across module/climate"),
    ("cusum_d", "thermal.step(dt=10 s), a_res=1-exp(-10/1800), frozen Makkah params",
     "thermal.step(dt=60 s), a_res=1-exp(-60/1800), SAME frozen Makkah thermal params",
     "Exact continuous-time step and 30-min EWMA at dt=60 s; C, A, u0, u1, v_const NOT refit"),
    ("cusum_S", "S = max(0, S + d - 0.2) per 10-s step",
     "S = max(0, S + 6.0 * (d - 0.2)) per 1-min step",
     "Exact piecewise-constant integral of six 10-s steps; preserves degC*(10-s-sample) units "
     "of the frozen tree splits"),
    ("GBT_PERSIST", "2 samples (20 s)", "1 sample (60 s; persist=2 checked as sensitivity)",
     "A single 1-min average already spans 3x the 20-s persistence window at 10 s"),
]


# --- 1. Exact parser/evaluator for frozen m2cgen C model (zero retraining) ----------------

class _Node:
    __slots__ = ("feat", "op", "thresh", "left", "right", "leaf")

    def __init__(self, feat=None, op=None, thresh=None, left=None, right=None, leaf=None):
        self.feat = feat
        self.op = op
        self.thresh = thresh
        self.left = left    # taken when condition is True
        self.right = right  # else branch
        self.leaf = leaf


class FrozenCModel:
    """Exact pure-Python/NumPy evaluator parsed directly from `export/c/generated/nasim_model_nowind.c`.

    Guarantees zero retraining: evaluates the exact 50-tree ensemble exported to the ESP32.
    """

    def __init__(self, c_path=FROZEN_MODEL_C):
        self.c_path = pathlib.Path(c_path)
        text = self.c_path.read_text(encoding="utf-8")
        m_names = re.search(r"input\[\] order:\s*([^\n*]+)", text)
        self.feature_names = ([s.strip() for s in m_names.group(1).split(",")]
                              if m_names else list(NAMES))
        self.trees = self._parse_trees(text)
        if not self.trees:
            raise ValueError(f"no trees parsed from {self.c_path}")

    @staticmethod
    def _parse_trees(text):
        # Extract each `real varK;` block up to `real varN;` (where varN = sigmoid_...)
        lines = [ln.strip() for ln in text.splitlines()]
        trees = []
        i = 0
        n = len(lines)
        while i < n:
            m = re.match(r"real\s+(var\d+);$", lines[i])
            if m and i + 1 < n and lines[i + 1].startswith("if (input["):
                node, next_i = FrozenCModel._parse_block(lines, i + 1)
                trees.append(node)
                i = next_i
            else:
                i += 1
        return trees

    @staticmethod
    def _parse_block(lines, i):
        ln = lines[i]
        m_if = re.match(r"if\s*\(input\[(\d+)\]\s*(<=|>=|<|>)\s*([0-9eE.+\-]+)\)\s*\{$", ln)
        if m_if:
            feat = int(m_if.group(1))
            op = m_if.group(2)
            thresh = float(m_if.group(3))
            left, j = FrozenCModel._parse_block(lines, i + 1)
            if lines[j] != "} else {":
                raise ValueError(f"expected '}} else {{' at line {j}, got {lines[j]!r}")
            right, k = FrozenCModel._parse_block(lines, j + 1)
            if lines[k] != "}":
                raise ValueError(f"expected '}}' at line {k}, got {lines[k]!r}")
            return _Node(feat=feat, op=op, thresh=thresh, left=left, right=right), k + 1
        m_leaf = re.match(r"var\d+\s*=\s*([0-9eE.+\-]+);$", ln)
        if m_leaf:
            return _Node(leaf=float(m_leaf.group(1))), i + 1
        raise ValueError(f"unexpected line {i}: {ln!r}")

    @staticmethod
    def _eval_tree(node, X):
        if node.leaf is not None:
            return np.full(X.shape[0], node.leaf, dtype=np.float64)
        out = np.empty(X.shape[0], dtype=np.float64)
        col = X[:, node.feat]
        if node.op == ">":
            go_left = col > node.thresh
        elif node.op == "<=":
            go_left = col <= node.thresh
        elif node.op == "<":
            go_left = col < node.thresh
        else:
            go_left = col >= node.thresh
        if go_left.any():
            out[go_left] = FrozenCModel._eval_tree(node.left, X[go_left])
        go_right = ~go_left
        if go_right.any():
            out[go_right] = FrozenCModel._eval_tree(node.right, X[go_right])
        return out

    def predict_proba(self, X):
        """Return P(spike) for each row of 2D array X (rows with NaN give NaN)."""
        X = np.asarray(X, dtype=np.float64)
        p = np.full(X.shape[0], np.nan, dtype=np.float64)
        ok = np.isfinite(X).all(axis=1)
        if not ok.any():
            return p
        Xv = X[ok]
        margin = np.zeros(Xv.shape[0], dtype=np.float64)
        for tree in self.trees:
            margin += self._eval_tree(tree, Xv)
        # Exact numerically stable sigmoid matching `sigmoid_nowind` in C
        prob = np.empty_like(margin)
        neg = margin < 0.0
        z = np.exp(margin[neg])
        prob[neg] = z / (1.0 + z)
        prob[~neg] = 1.0 / (1.0 + np.exp(-margin[~neg]))
        p[ok] = prob
        return p


def read_frozen_tuned_settings(h_path=FROZEN_TUNED_H):
    """Read frozen synthetic operating points from `export/c/generated/nasim_tuned.h`."""
    text = pathlib.Path(h_path).read_text(encoding="utf-8")
    out = {}
    for macro, key in (
        ("NASIM_TUNED_P_THRESHOLD", "nasim_p_threshold"),
        ("NASIM_TUNED_THR_RISE_C", "threshold_rise_C"),
        ("NASIM_TUNED_CUSUM_KAPPA_C", "cusum_kappa_10s"),
        ("NASIM_TUNED_CUSUM_H_C", "cusum_h_C"),
    ):
        m = re.search(rf"#define\s+{macro}\s+(\S+)", text)
        if m:
            out[key] = float(m.group(1))
    if "cusum_kappa_10s" in out:
        out["cusum_kappa_1m"] = round(out["cusum_kappa_10s"] * CUSUM_S_SCALE_1M, 6)
    return out


# --- 2. 1-minute causal feature extractor (strictly zero look-ahead) ----------------------

def build_features_1min(frame, site=None, median_n=1, cusum_s_scale=CUSUM_S_SCALE_1M,
                        model_params=None):
    """Compute the 10 hybrid no-wind NASIM features at 1-minute resolution.

    Strictly causal, reset at every segment boundary. Returns (X, t_filt) where X has
    columns in `NAMES` order and NaN during the 10-min warm-up of each segment.
    """
    site = site or frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    mp = model_params or {}
    seg = frame["segment"].to_numpy()
    t_raw = frame[BACK_SENSORS].mean(axis=1).to_numpy(dtype=np.float64)
    ta = frame["T_ambient"].to_numpy(dtype=np.float64)
    g = frame["irradiance"].to_numpy(dtype=np.float64)

    ts = pd.to_datetime(frame["t_local"])
    doy = ts.dt.day_of_year.to_numpy(dtype=int)
    minute = (ts.dt.hour * 60.0 + ts.dt.minute + ts.dt.second / 60.0).to_numpy(dtype=np.float64)

    a_res = 1.0 - math.exp(-DT_S / (config.CUSUM_RES_TAU_MIN * 60.0))
    v_const = config.CUSUM_WIND_CONST
    k_cusum = config.HYBRID_CUSUM_K
    g_floor = config.G_FLOOR
    tilt = site["tilt_deg"]

    n = len(frame)
    X = np.full((n, len(NAMES)), np.nan, dtype=np.float64)
    t_filt = np.full(n, np.nan, dtype=np.float64)

    raw_hist = []
    t_hist = []
    g_hist = []
    model_t = None
    prev_gt = None
    r_base = 0.0
    S = 0.0
    d_val = 0.0

    for i in range(n):
        if i == 0 or seg[i] != seg[i - 1]:
            raw_hist.clear()
            t_hist.clear()
            g_hist.clear()
            model_t = None
            prev_gt = None
            r_base = 0.0
            S = 0.0
            d_val = 0.0

        raw_hist.append(t_raw[i])
        g_hist.append(g[i])
        if median_n == 3:
            if len(raw_hist) < 3:
                continue
            a0, a1, a2 = raw_hist[-1], raw_hist[-2], raw_hist[-3]
            tf = max(min(a0, a1), min(max(a0, a1), a2))
        else:
            tf = t_raw[i]
        t_filt[i] = tf
        t_hist.append(tf)

        # Online thermal model residual + CUSUM core (exact dt=60 s step, frozen Makkah params)
        if model_t is None:
            model_t = tf
            prev_gt = (g[i], ta[i], v_const)
            d_val = 0.0
        else:
            model_t = thermal.step(model_t, prev_gt[0], prev_gt[1], prev_gt[2],
                                   dt=DT_S, **mp)
            prev_gt = (g[i], ta[i], v_const)
            r = tf - model_t
            d_val = r - r_base
            r_base += a_res * (r - r_base)
            S = max(0.0, S + cusum_s_scale * (d_val - k_cusum))

        # Wait until 10-min ring is full (N10_1M + 1 = 11 filtered samples, index >= 10)
        if len(t_hist) <= N10_1M or len(g_hist) <= N10_1M:
            continue

        g0 = g_hist[-1]
        g_win = g_hist[-(N10_1M + 1):]
        g_max = max(g_win)
        g_min = min(g_win)
        g2 = g_hist[-1 - N2_1M]

        cos_z, cos_aoi = sandia_spikes.solar_angles_site(int(doy[i]), float(minute[i]), site=site)
        g_cs = sandia_spikes.clear_sky_poa_site(cos_z, cos_aoi, tilt_deg=tilt)

        X[i, 0] = tf - t_hist[-1 - N2_1M]                             # rise_2m
        X[i, 1] = tf - t_hist[-1 - N5_1M]                             # rise_5m
        X[i, 2] = tf - t_hist[-1 - N10_1M]                            # rise_10m
        X[i, 3] = (g0 - g2) / max(g2, g_floor)                        # g_change_2m
        X[i, 4] = (g_max - g_min) / max(g0, g_floor)                  # g_range_10m
        X[i, 5] = g0 / max(g_cs, g_floor)                             # kc
        X[i, 6] = cos_z                                               # cos_zenith
        X[i, 7] = (tf - ta[i]) / max(g0, g_floor) * 1000.0            # excess_per_g
        X[i, 8] = d_val                                               # cusum_d
        X[i, 9] = S                                                   # cusum_S

    return X, t_filt


# --- 3. 1-minute causal alarm rules -------------------------------------------------------

def alarm_rule_1min(score, thr, seg, persist=1, silence_n=SILENCE_1M):
    """Alarm when score >= thr for `persist` consecutive 1-min samples, then 10-min silence."""
    out = np.zeros(len(score), dtype=bool)
    quiet = run = 0
    for i in range(len(score)):
        if i == 0 or seg[i] != seg[i - 1]:
            quiet = run = 0
        if quiet > 0:
            quiet -= 1
        si = score[i]
        if si != si:  # NaN
            run = 0
            continue
        run = run + 1 if si >= thr else 0
        if quiet == 0 and run >= persist:
            out[i], quiet, run = True, silence_n, 0
    return out


def cusum_inc_alarms_1min(t_f, seg, kappa_1m, h, warmup_n=N10_1M, silence_n=SILENCE_1M):
    """1-minute increment CUSUM: S[k] = max(0, S[k-1] + (T[k] - T[k-1]) - kappa_1m)."""
    out = np.zeros(len(t_f), dtype=bool)
    prev, S, n, quiet = None, 0.0, 0, 0
    for i in range(len(t_f)):
        if i == 0 or seg[i] != seg[i - 1]:
            prev, S, n, quiet = None, 0.0, 0, 0
        ti = t_f[i]
        if ti != ti:
            continue
        if prev is None:
            prev = ti
            continue
        S = max(0.0, S + (ti - prev) - kappa_1m)
        prev = ti
        n += 1
        if quiet > 0:
            quiet -= 1
        if n >= warmup_n and quiet == 0 and S >= h:
            out[i], S, quiet = True, 0.0, silence_n
    return out


def dg_dt_alarms_1min(g, seg, step_w_m2, window_n=N2_1M, warmup_n=WARMUP_1M,
                      silence_n=SILENCE_1M):
    """1-minute absolute dG/dt baseline: G[k] - G[k - window_n] >= step_w_m2."""
    out = np.zeros(len(g), dtype=bool)
    hist = []
    quiet = 0
    for i in range(len(g)):
        if i == 0 or seg[i] != seg[i - 1]:
            hist.clear()
            quiet = 0
        gi = g[i]
        if not math.isfinite(gi):
            continue
        hist.append(gi)
        if quiet > 0:
            quiet -= 1
        if len(hist) <= warmup_n or quiet > 0:
            continue
        if gi - hist[-1 - window_n] >= step_w_m2:
            out[i] = True
            quiet = silence_n
    return out


def short_slope_alarms_1min(t_f, seg, rise_c, window_n=N2_1M, warmup_n=WARMUP_1M,
                            silence_n=SILENCE_1M):
    """1-minute short-window temperature slope baseline: T[k] - T[k - window_n] >= rise_c."""
    out = np.zeros(len(t_f), dtype=bool)
    hist = []
    quiet = 0
    for i in range(len(t_f)):
        if i == 0 or seg[i] != seg[i - 1]:
            hist.clear()
            quiet = 0
        if quiet > 0:
            quiet -= 1
        ti = t_f[i]
        if not math.isfinite(ti):
            continue
        hist.append(ti)
        if len(hist) <= warmup_n or quiet > 0:
            continue
        if ti - hist[-1 - window_n] >= rise_c:
            out[i] = True
            quiet = silence_n
    return out


# --- 4. Scoring & matched-FAR evaluation at 1-minute resolution ---------------------------

def score_1min(ts, alarms, events, excluded=None, temp=None, pre_grace_s=0):
    """Event-level scoring with optional pre-onset grace (0 s primary; 60 s sensitivity)."""
    if pre_grace_s == 0:
        return metrics.score(ts, alarms, events, excluded=excluded, temp=temp)
    ts_arr = pd.to_datetime(pd.Series(ts)).to_numpy()
    t_al = ts_arr[np.asarray(alarms, dtype=bool)]
    spike = (events["class"] == "spike") & events["valid"]
    sp = events[spike].reset_index(drop=True)
    s0 = pd.to_datetime(sp["start"]).to_numpy()
    s1 = pd.to_datetime(sp["end"]).to_numpy()
    pre = np.timedelta64(int(pre_grace_s), "s")
    other = events[~spike]
    n0 = list(pd.to_datetime(other["start"]).to_numpy())
    n1 = list(pd.to_datetime(other["end"]).to_numpy())
    if excluded is not None and len(excluded):
        n0 += list(pd.to_datetime(excluded["start"]).to_numpy())
        n1 += list(pd.to_datetime(excluded["end"]).to_numpy())
    n0, n1 = np.array(n0, dtype="datetime64[ns]"), np.array(n1, dtype="datetime64[ns]")

    first, false_alarms, neutral = {}, [], 0
    for t in t_al:
        k = np.flatnonzero((s0 - pre <= t) & (t <= s1 + metrics.GRACE))
        if len(k):
            first.setdefault(int(k[0]), t)
        elif len(n0) and np.any((n0 <= t) & (t <= n1)):
            neutral += 1
        else:
            false_alarms.append(t)

    m = sp[["event_id", "date_local", "cause", "origin", "size_C"]].copy()
    m["detected"] = [k in first for k in range(len(sp))]
    t_first = np.array([first.get(k, np.datetime64("NaT", "ns")) for k in range(len(sp))],
                       dtype="datetime64[ns]")
    sec = np.timedelta64(1, "s")
    m["delay_s"] = (t_first - s0) / sec
    m["lead_s"] = (pd.to_datetime(sp["t_theta"]).to_numpy() - t_first) / sec
    m["length_s"] = (s1 - s0) / sec
    m["remaining"] = np.nan
    if temp is not None and len(sp):
        temp = np.asarray(temp, dtype=float)
        i_pk = np.clip(np.searchsorted(ts_arr, s1), 0, len(ts_arr) - 1)
        for k, t in first.items():
            i_al = min(int(np.searchsorted(ts_arr, t)), len(ts_arr) - 1)
            m.loc[k, "remaining"] = (temp[i_pk[k]] - temp[i_al]) / sp.at[k, "size_C"]
    return m, np.array(false_alarms, dtype="datetime64[ns]"), neutral


class Scorer1Min:
    """Scores 1-minute alarm arrays on a subset of whole local days."""

    def __init__(self, frame, events, dates, excluded=None, pre_grace_s=0):
        self.mask = frame["date"].isin(dates).to_numpy()
        self.ts = frame.loc[self.mask, "t_local"].to_numpy()
        self.temp = frame.loc[self.mask, BACK_SENSORS].mean(axis=1).to_numpy(dtype=float)
        self.events = events[events["date_local"].isin(dates)].reset_index(drop=True)
        self.excluded = excluded
        self.dates = sorted(dates)
        self.pre_grace_s = int(pre_grace_s)
        self.obs_h = sandia_spikes.observation_hours_1min(self.ts, excluded)

    def __call__(self, alarms):
        m, fa, neutral = score_1min(self.ts, alarms[self.mask], self.events,
                                    excluded=self.excluded, temp=self.temp,
                                    pre_grace_s=self.pre_grace_s)
        table = metrics.per_day(m, fa, self.dates, self.obs_h)
        return {**metrics.summarise(table, m), "alarms_neutral": neutral}, table, m


def split_chronological_halves(dates):
    """Strictly chronological 50% / 50% split by whole local days (cal/val vs held-out test)."""
    dates = sorted(dates)
    mid = len(dates) // 2
    return {"val": dates[:mid], "test": dates[mid:]}


def _pick_matched(scored, budget, cause=None, min_recall=config.MATCH_MIN_RECALL):
    """Select setting on validation split with shortest median delay (longest lead)
    subject to val FA_per_day <= budget and val recall >= min_recall."""
    rec_k = "recall" if cause is None else f"recall_{cause}"
    dly_k = "delay_median_min" if cause is None else f"delay_median_min_{cause}"
    best = None
    for item in scored:
        v = item[2]
        if not (v["FA_per_day"] <= budget + 1e-12
                and np.isfinite(v[rec_k]) and v[rec_k] >= min_recall - 1e-12
                and np.isfinite(v[dly_k])):
            continue
        key = (-v[dly_k], v[rec_k], -v["FA_per_day"])
        if best is None or key > best[0]:
            best = (key, item)
    return None if best is None else best[1]


def _pick_best_recall_under_budget(scored, budget, cause=None):
    """Diagnostic selector when no setting meets recall >= 0.90: highest validation recall
    within budget (ties -> longest lead, then fewest FA/day)."""
    rec_k = "recall" if cause is None else f"recall_{cause}"
    dly_k = "delay_median_min" if cause is None else f"delay_median_min_{cause}"
    best = None
    for item in scored:
        v = item[2]
        if not (v["FA_per_day"] <= budget + 1e-12 and np.isfinite(v[rec_k])):
            continue
        dly = v[dly_k] if np.isfinite(v[dly_k]) else 1e9
        key = (v[rec_k], -dly, -v["FA_per_day"])
        if best is None or key > best[0]:
            best = (key, item)
    return None if best is None else best[1]


# --- 4b. Fast exact NumPy whole-day bootstrap (matches analysis.metrics.bootstrap) --------

def _prep_boot(day_table, matches):
    days = list(day_table.index)
    day_to_idx = {d: i for i, d in enumerate(days)}
    n_days = len(days)
    causes = list(metrics.CAUSES)
    n_c = np.column_stack([day_table[f"n_{c}"].to_numpy(dtype=np.int64) for c in causes])
    tp_c = np.column_stack([day_table[f"tp_{c}"].to_numpy(dtype=np.int64) for c in causes])
    fp = day_table["fp"].to_numpy(dtype=np.int64)
    obs_h = day_table["obs_h"].to_numpy(dtype=np.float64)

    det = matches[matches["detected"]]
    dly_all = [[] for _ in range(n_days)]
    lead_all = [[] for _ in range(n_days)]
    dly_c = [[[] for _ in range(n_days)] for _ in causes]
    lead_c = [[[] for _ in range(n_days)] for _ in causes]
    c_map = {c: ci for ci, c in enumerate(causes)}
    for d_str, c_str, d_s, l_s in zip(det["date_local"], det["cause"],
                                      det["delay_s"], det["lead_s"]):
        di = day_to_idx.get(d_str)
        if di is None:
            continue
        dly_all[di].append(float(d_s))
        lead_all[di].append(float(l_s))
        ci = c_map.get(c_str)
        if ci is not None:
            dly_c[ci][di].append(float(d_s))
            lead_c[ci][di].append(float(l_s))

    return {
        "n_days": n_days, "causes": causes, "c_map": c_map,
        "n_c": n_c, "tp_c": tp_c, "fp": fp, "obs_h": obs_h,
        "dly_all": [np.array(x, dtype=np.float64) for x in dly_all],
        "lead_all": [np.array(x, dtype=np.float64) for x in lead_all],
        "dly_c": [[np.array(x, dtype=np.float64) for x in per_d] for per_d in dly_c],
        "lead_c": [[np.array(x, dtype=np.float64) for x in per_d] for per_d in lead_c],
    }


def _eval_boot_draw(prep, idx, keys):
    n_c = prep["n_c"][idx].sum(axis=0)
    tp_c = prep["tp_c"][idx].sum(axis=0)
    fp = int(prep["fp"][idx].sum())
    hours = float(prep["obs_h"][idx].sum())
    n_tot = int(n_c.sum())
    tp_tot = int(tp_c.sum())
    p = tp_tot / (tp_tot + fp) if (tp_tot + fp) else np.nan
    r = tp_tot / n_tot if n_tot else np.nan
    f1 = 2.0 * p * r / (p + r) if tp_tot else 0.0

    out = {}
    for k in keys:
        if k == "F1":
            out[k] = f1
        elif k == "recall":
            out[k] = r
        elif k == "precision":
            out[k] = p
        elif k == "FA_per_day":
            out[k] = fp / (hours / metrics.DAY_H) if hours else np.nan
        elif k == "delay_median_min":
            arrs = [prep["dly_all"][i] for i in idx if len(prep["dly_all"][i])]
            out[k] = float(np.median(np.concatenate(arrs))) / 60.0 if arrs else np.nan
        elif k == "lead_median_min":
            arrs = [prep["lead_all"][i] for i in idx if len(prep["lead_all"][i])]
            out[k] = float(np.median(np.concatenate(arrs))) / 60.0 if arrs else np.nan
        elif k.startswith("recall_"):
            ci = prep["c_map"][k[len("recall_"):]]
            out[k] = tp_c[ci] / n_c[ci] if n_c[ci] else np.nan
        elif k.startswith("delay_median_min_"):
            ci = prep["c_map"][k[len("delay_median_min_"):]]
            arrs = [prep["dly_c"][ci][i] for i in idx if len(prep["dly_c"][ci][i])]
            out[k] = float(np.median(np.concatenate(arrs))) / 60.0 if arrs else np.nan
        elif k.startswith("lead_median_min_"):
            ci = prep["c_map"][k[len("lead_median_min_"):]]
            arrs = [prep["lead_c"][ci][i] for i in idx if len(prep["lead_c"][ci][i])]
            out[k] = float(np.median(np.concatenate(arrs))) / 60.0 if arrs else np.nan
        else:
            raise KeyError(f"unsupported bootstrap key: {k}")
    return out


def fast_bootstrap(day_table, matches, keys, n=2000, seed=0):
    """Exact NumPy counterpart of `analysis.metrics.bootstrap` (identical RNG draws)."""
    import warnings

    prep = _prep_boot(day_table, matches)
    rng = np.random.default_rng(seed)
    draws = {k: np.empty(n, dtype=np.float64) for k in keys}
    for b in range(n):
        idx = rng.integers(0, prep["n_days"], prep["n_days"])
        s = _eval_boot_draw(prep, idx, keys)
        for k in keys:
            draws[k][b] = s[k]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return {k: (float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5)))
                for k, v in draws.items()}


def fast_bootstrap_difference(a, b, keys, n=2000, seed=0):
    """Exact NumPy counterpart of `analysis.metrics.bootstrap_difference`."""
    import warnings

    pa, pb = _prep_boot(*a), _prep_boot(*b)
    rng = np.random.default_rng(seed)
    diff = {k: np.empty(n, dtype=np.float64) for k in keys}
    for it in range(n):
        idx = rng.integers(0, pa["n_days"], pa["n_days"])
        sa, sb = _eval_boot_draw(pa, idx, keys), _eval_boot_draw(pb, idx, keys)
        for k in keys:
            diff[k][it] = sa[k] - sb[k]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return {k: (float(np.nanmean(v)), float(np.nanpercentile(v, 2.5)),
                    float(np.nanpercentile(v, 97.5)))
                for k, v in diff.items()}


def evaluate_transfer(frame, events, site=None, excluded=None, model=None,
                      persist=1, median_n=1, cusum_s_scale=CUSUM_S_SCALE_1M,
                      pre_grace_s=0, budgets=BUDGETS, n_boot=2000, seed=0,
                      log=print):
    """Run all five detectors on Sandia 1-minute data with ZERO model retraining."""
    site = site or frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    model = model or FrozenCModel()
    frozen_cfg = read_frozen_tuned_settings()

    parts = split_chronological_halves(frame["date"].unique())
    all_dates = sorted(frame["date"].unique())
    seg = frame["segment"].to_numpy()
    val = Scorer1Min(frame, events, parts["val"], excluded=excluded, pre_grace_s=pre_grace_s)
    test = Scorer1Min(frame, events, parts["test"], excluded=excluded, pre_grace_s=pre_grace_s)
    full = Scorer1Min(frame, events, all_dates, excluded=excluded, pre_grace_s=pre_grace_s)

    log("Computing 1-minute NASIM features (no retraining) ...")
    X, t_f = build_features_1min(frame, site=site, median_n=median_n,
                                 cusum_s_scale=cusum_s_scale)
    rise_10m = X[:, NAMES.index("rise_10m")]
    g_arr = frame["irradiance"].to_numpy(dtype=float)

    log("Scoring frozen NASIM-GBT (export/c/generated/nasim_model_nowind.c) ...")
    p = model.predict_proba(X)

    def sweep(candidates):
        return [(s, al, val(al)[0], test(al)[0], full(al)[0]) for s, al in candidates]

    scored = {}
    scored[THR_TUNED] = sweep((x, alarm_rule_1min(rise_10m, x, seg)) for x in THR_GRID)
    log("Sweeping CUSUM grid (1-min scaled kappa) ...")
    scored[CUSUM_NAME] = sweep(
        ((k, hh), cusum_inc_alarms_1min(t_f, seg, k, hh))
        for k, hh in itertools.product(KAPPA_GRID_1M, H_GRID)
    )
    scored[SLOPE_NAME] = sweep((x, short_slope_alarms_1min(t_f, seg, x)) for x in SLOPE_GRID)
    scored[DG_DT_NAME] = sweep((x, dg_dt_alarms_1min(g_arr, seg, x)) for x in DG_DT_GRID)
    scored[NASIM_NAME] = sweep((x, alarm_rule_1min(p, x, seg, persist=persist))
                               for x in P_GRID_EXT)

    # 1. Completely frozen zero-shot operating points (synthetic tuned.h + nominal defaults)
    frozen_alarms = {
        THR_FIXED: alarm_rule_1min(rise_10m, config.SPIKE_THETA_C, seg),
        "Threshold (synthetic 2.7 C)": alarm_rule_1min(rise_10m, frozen_cfg["threshold_rise_C"], seg),
        "CUSUM (synthetic 0.12/2.0)": cusum_inc_alarms_1min(
            t_f, seg, frozen_cfg["cusum_kappa_1m"], frozen_cfg["cusum_h_C"]),
        "Short-window slope (0.50 C/2m)": short_slope_alarms_1min(t_f, seg, 0.50),
        "Irradiance step dG/dt (100 W/m2)": dg_dt_alarms_1min(g_arr, seg, 100.0),
        "NASIM-GBT (synthetic p>=0.98)": alarm_rule_1min(
            p, frozen_cfg["nasim_p_threshold"], seg, persist=persist),
    }
    frozen_rows = []
    for part_name, sc in (("test", test), ("full", full)):
        for name, al in frozen_alarms.items():
            s, tbl, m = sc(al)
            ci = fast_bootstrap(tbl, m, keys=("recall", "F1", "FA_per_day",
                                              "lead_median_min", "delay_median_min"),
                                n=n_boot, seed=seed)
            frozen_rows.append({
                "split": part_name, "detector": name, **s,
                **{f"{k}_lo": v[0] for k, v in ci.items()},
                **{f"{k}_hi": v[1] for k, v in ci.items()},
            })

    # 2. Best validation F1 summary per detector (threshold selected on val, scored on test)
    best_f1_rows, best_f1_alarms, best_f1_detail = [], {}, {}
    best_f1_alarms[THR_FIXED] = frozen_alarms[THR_FIXED]
    for name in SWEPT_DETECTORS:
        item = max(scored[name], key=lambda it: (it[2]["F1"], -it[2]["FA_per_day"]))
        best_f1_alarms[name] = item[1]
        s, tbl, m = test(item[1])
        ci = fast_bootstrap(tbl, m, keys=("recall", "precision", "F1", "FA_per_day",
                                          "lead_median_min", "delay_median_min"),
                            n=n_boot, seed=seed)
        best_f1_rows.append({
            "detector": name, "setting": str(item[0]), **s,
            **{f"{k}_lo": v[0] for k, v in ci.items()},
            **{f"{k}_hi": v[1] for k, v in ci.items()},
        })
        best_f1_detail[name] = (tbl, m)

    # Also add Threshold (fixed 3.0) to best_f1_rows for reference
    s_fix, tbl_fix, m_fix = test(frozen_alarms[THR_FIXED])
    ci_fix = fast_bootstrap(tbl_fix, m_fix, keys=("recall", "precision", "F1", "FA_per_day",
                                                  "lead_median_min", "delay_median_min"),
                            n=n_boot, seed=seed)
    best_f1_rows.insert(0, {
        "detector": THR_FIXED, "setting": "3.0", **s_fix,
        **{f"{k}_lo": v[0] for k, v in ci_fix.items()},
        **{f"{k}_hi": v[1] for k, v in ci_fix.items()},
    })
    best_f1_detail[THR_FIXED] = (tbl_fix, m_fix)

    # 3. Full curves table (val, test, and full 11-month metrics for every grid setting)
    keep = (["FA_per_day", "recall", "precision", "F1", "FP", "delay_median_min",
             "lead_median_min", "remaining_median"]
            + [f"{m}_{c}" for c in metrics.CAUSES
               for m in ("delay_median_min", "lead_median_min", "recall")])
    curves = pd.DataFrame([
        {"detector": name, "setting": str(s),
         "tuned_F1": al is best_f1_alarms[name],
         **{f"val_{k}": v[k] for k in keep},
         **{f"test_{k}": t[k] for k in keep},
         **{f"full_{k}": fu[k] for k in keep}}
        for name in SWEPT_DETECTORS
        for s, al, v, t, fu in scored[name]
    ])

    # 4. Matched-FAR tables (overall and per cause) — strict recall >= 0.90 + unconstrained diag
    log("Computing matched-FAR tables and day-bootstrap CIs ...")
    matched_rows = []
    for budget in budgets:
        picks = {name: _pick_matched(scored[name], budget) for name in SWEPT_DETECTORS}
        ref = None if picks[NASIM_NAME] is None else test(picks[NASIM_NAME][1])[1:]
        for name in SWEPT_DETECTORS:
            row = {"budget_FA_per_day": budget, "detector": name, "qualifies_rec90": picks[name] is not None}
            if picks[name] is not None:
                s, al, v, t, fu = picks[name]
                t_tbl, t_m = test(al)[1:]
                ci = fast_bootstrap(t_tbl, t_m, keys=("FA_per_day", "recall",
                                                      "lead_median_min", "delay_median_min"),
                                    n=n_boot, seed=seed)
                row.update({
                    "setting": str(s),
                    "val_FA_per_day": v["FA_per_day"], "val_recall": v["recall"],
                    **{f"test_{k}": t[k] for k in keep},
                    "test_spikes": t["spikes"],
                    **{f"test_n_{c}": t[f"n_{c}"] for c in metrics.CAUSES},
                    **{f"test_{k}_lo": ci[k][0] for k in ci},
                    **{f"test_{k}_hi": ci[k][1] for k in ci},
                    "full_FA_per_day": fu["FA_per_day"], "full_recall": fu["recall"],
                    "full_lead_median_min": fu["lead_median_min"],
                })
                if ref is not None and name != NASIM_NAME:
                    diff = fast_bootstrap_difference(
                        ref, (t_tbl, t_m), ("lead_median_min", "delay_median_min", "recall"),
                        n=n_boot, seed=seed)
                    for key, short in (("lead_median_min", "lead"),
                                       ("delay_median_min", "delay"), ("recall", "recall")):
                        d = diff[key]
                        row.update({f"nasim_minus_{short}": d[0],
                                    f"nasim_minus_{short}_lo": d[1],
                                    f"nasim_minus_{short}_hi": d[2]})
            else:
                # Record best-recall diagnostic under budget so failures are transparent
                diag = _pick_best_recall_under_budget(scored[name], budget)
                if diag is not None:
                    s, al, v, t, fu = diag
                    row.update({
                        "diag_best_setting": str(s),
                        "diag_val_FA_per_day": v["FA_per_day"],
                        "diag_val_recall": v["recall"],
                        "diag_test_FA_per_day": t["FA_per_day"],
                        "diag_test_recall": t["recall"],
                        "diag_test_lead_median_min": t["lead_median_min"],
                    })
            matched_rows.append(row)

    matched_cause_rows = []
    for budget in budgets:
        for cause in metrics.CAUSES:
            dly_k = f"delay_median_min_{cause}"
            lead_k = f"lead_median_min_{cause}"
            rec_k = f"recall_{cause}"
            picks_c = {name: _pick_matched(scored[name], budget, cause=cause)
                       for name in SWEPT_DETECTORS}
            ref_c = None if picks_c[NASIM_NAME] is None else test(picks_c[NASIM_NAME][1])[1:]
            for name in SWEPT_DETECTORS:
                row = {
                    "budget_FA_per_day": budget, "cause": cause, "detector": name,
                    "qualifies_rec90": picks_c[name] is not None,
                    "setting": np.nan, "val_FA_per_day": np.nan, "val_recall": np.nan,
                    "test_FA_per_day": np.nan, "test_n": np.nan, "test_recall": np.nan,
                    "test_delay_median_min": np.nan, "test_lead_median_min": np.nan,
                    "test_lead_median_min_lo": np.nan, "test_lead_median_min_hi": np.nan,
                    "test_delay_median_min_lo": np.nan, "test_delay_median_min_hi": np.nan,
                    "full_FA_per_day": np.nan, "full_recall": np.nan,
                    "full_lead_median_min": np.nan,
                }
                if picks_c[name] is not None:
                    s, al, v, t, fu = picks_c[name]
                    t_tbl, t_m = test(al)[1:]
                    ci = fast_bootstrap(t_tbl, t_m, keys=(lead_k, dly_k, rec_k),
                                        n=n_boot, seed=seed)
                    row.update({
                        "setting": str(s), "val_FA_per_day": v["FA_per_day"],
                        "val_recall": v[rec_k], "test_FA_per_day": t["FA_per_day"],
                        "test_n": t[f"n_{cause}"], "test_recall": t[rec_k],
                        "test_delay_median_min": t[dly_k], "test_lead_median_min": t[lead_k],
                        "test_lead_median_min_lo": ci[lead_k][0],
                        "test_lead_median_min_hi": ci[lead_k][1],
                        "test_delay_median_min_lo": ci[dly_k][0],
                        "test_delay_median_min_hi": ci[dly_k][1],
                        "full_FA_per_day": fu["FA_per_day"], "full_recall": fu[rec_k],
                        "full_lead_median_min": fu[lead_k],
                    })
                    if ref_c is not None and name != NASIM_NAME:
                        diff = fast_bootstrap_difference(
                            ref_c, (t_tbl, t_m), (lead_k, dly_k, rec_k),
                            n=n_boot, seed=seed)
                        for key, short in ((lead_k, "lead"), (dly_k, "delay"), (rec_k, "recall")):
                            d = diff[key]
                            row.update({f"nasim_minus_{short}": d[0],
                                        f"nasim_minus_{short}_lo": d[1],
                                        f"nasim_minus_{short}_hi": d[2]})
                else:
                    diag = _pick_best_recall_under_budget(scored[name], budget, cause=cause)
                    if diag is not None:
                        s, al, v, t, fu = diag
                        row.update({
                            "diag_best_setting": str(s),
                            "diag_val_FA_per_day": v["FA_per_day"],
                            "diag_val_recall": v[rec_k],
                            "diag_test_FA_per_day": t["FA_per_day"],
                            "diag_test_n": t[f"n_{cause}"],
                            "diag_test_recall": t[rec_k],
                            "diag_test_lead_median_min": t[lead_k],
                            "diag_full_recall": fu[rec_k],
                            "diag_full_lead_median_min": fu[lead_k],
                        })
                matched_cause_rows.append(row)

    # 5. Unconstrained recall-at-budget table (highest validation recall under each budget)
    unconstrained_rows = []
    for budget in budgets:
        for cause in [None] + list(metrics.CAUSES):
            c_label = "all" if cause is None else cause
            rec_k = "recall" if cause is None else f"recall_{cause}"
            lead_k = "lead_median_min" if cause is None else f"lead_median_min_{cause}"
            for name in SWEPT_DETECTORS:
                diag = _pick_best_recall_under_budget(scored[name], budget, cause=cause)
                if diag is None:
                    unconstrained_rows.append({
                        "budget_FA_per_day": budget, "cause": c_label, "detector": name,
                        "setting": "none", "val_FA_per_day": np.nan, "val_recall": np.nan,
                        "test_FA_per_day": np.nan, "test_recall": np.nan,
                        "test_lead_median_min": np.nan,
                        "full_FA_per_day": np.nan, "full_recall": np.nan,
                        "full_lead_median_min": np.nan,
                    })
                else:
                    s, al, v, t, fu = diag
                    unconstrained_rows.append({
                        "budget_FA_per_day": budget, "cause": c_label, "detector": name,
                        "setting": str(s),
                        "val_FA_per_day": v["FA_per_day"], "val_recall": v[rec_k],
                        "test_FA_per_day": t["FA_per_day"], "test_recall": t[rec_k],
                        "test_lead_median_min": t[lead_k],
                        "full_FA_per_day": fu["FA_per_day"], "full_recall": fu[rec_k],
                        "full_lead_median_min": fu[lead_k],
                    })

    counts = {
        k: {
            "days": len(v),
            "valid_spikes": int(((events["class"] == "spike") & events["valid"]
                                 & events["date_local"].isin(v)).sum()),
            **{c: int(((events["class"] == "spike") & events["valid"]
                       & (events["cause"] == c) & events["date_local"].isin(v)).sum())
               for c in metrics.CAUSES},
        }
        for k, v in parts.items()
    }

    return {
        "parts": parts,
        "split_counts": counts,
        "frozen_config": frozen_cfg,
        "frozen_results": pd.DataFrame(frozen_rows),
        "best_f1_results": pd.DataFrame(best_f1_rows),
        "best_f1_alarms": best_f1_alarms,
        "best_f1_detail": best_f1_detail,
        "curves": curves,
        "matched": pd.DataFrame(matched_rows),
        "matched_by_cause": pd.DataFrame(matched_cause_rows),
        "unconstrained_at_budget": pd.DataFrame(unconstrained_rows),
        "X": X,
        "p": p,
        "t_filt": t_f,
        "feature_changes": FEATURE_CHANGES_1MIN,
    }


def feature_shift_diagnostic(sandia_X, sandia_frame, sandia_events, seed=config.EXPORT_SEED,
                             n_synth_days=30):
    """Compare quantiles of the 10 NASIM features on synthetic 10-s Makkah training data
    vs real 1-min Sandia 2020 data (all valid rows and during first 10 min of valid spikes)."""
    from data import synth
    from detect import gbt

    syn_days, _ = synth.generate(seed, n_days=n_synth_days, hard=True)
    syn_X = gbt.build_features(syn_days, use_wind=False, hybrid=True)
    syn_ok = np.isfinite(syn_X).all(axis=1)

    san_ok = np.isfinite(sandia_X).all(axis=1)
    # Mark first 10 min of each valid Sandia spike
    ts = pd.to_datetime(sandia_frame["t_local"]).to_numpy()
    sp = sandia_events[(sandia_events["class"] == "spike") & sandia_events["valid"]]
    in_sp = np.zeros(len(sandia_frame), dtype=bool)
    pos_len = np.timedelta64(int(config.GBT_POS_WINDOW_MIN * 60), "s")
    for _, e in sp.iterrows():
        s0 = np.datetime64(pd.Timestamp(e["start"]))
        i0 = int(np.searchsorted(ts, s0))
        i1 = int(np.searchsorted(ts, s0 + pos_len))
        in_sp[i0:i1] = True

    rows = []
    for j, name in enumerate(NAMES):
        sv = syn_X[syn_ok, j]
        rv = sandia_X[san_ok, j]
        rs = sandia_X[san_ok & in_sp, j]
        rows.append({
            "feature": name,
            "synth_p10": round(float(np.percentile(sv, 10)), 3),
            "synth_p50": round(float(np.percentile(sv, 50)), 3),
            "synth_p90": round(float(np.percentile(sv, 90)), 3),
            "sandia_all_p10": round(float(np.percentile(rv, 10)), 3),
            "sandia_all_p50": round(float(np.percentile(rv, 50)), 3),
            "sandia_all_p90": round(float(np.percentile(rv, 90)), 3),
            "sandia_spike_p50": round(float(np.percentile(rs, 50)), 3) if len(rs) else np.nan,
            "sandia_spike_p90": round(float(np.percentile(rs, 90)), 3) if len(rs) else np.nan,
        })
    return pd.DataFrame(rows)


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Run zero-retraining Sandia 2020 transfer evaluation")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--out", default="out/transfer_sandia")
    ap.add_argument("--n-boot", type=int, default=2000)
    a = ap.parse_args()

    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df = sandia_ingest.read_sandia(a.nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])

    res = evaluate_transfer(frame, ev, site=df.attrs["site"], n_boot=a.n_boot)
    res["frozen_results"].to_csv(out / "frozen_results.csv", index=False)
    res["best_f1_results"].to_csv(out / "best_f1_results.csv", index=False)
    res["curves"].to_csv(out / "curves.csv", index=False)
    res["matched"].to_csv(out / "matched.csv", index=False)
    res["matched_by_cause"].to_csv(out / "matched_by_cause.csv", index=False)
    res["unconstrained_at_budget"].to_csv(out / "unconstrained_at_budget.csv", index=False)

    # Pre-registered sensitivities: -1 min pre-onset grace, persist=2, unscaled cusum_S
    sens = {}
    for label, kwargs in (
        ("pre_grace_60s", dict(pre_grace_s=60, n_boot=500)),
        ("nasim_persist2", dict(persist=2, n_boot=500)),
        ("nasim_median3", dict(median_n=3, n_boot=500)),
        ("nasim_unscaled_cusumS", dict(cusum_s_scale=1.0, n_boot=500)),
    ):
        sr = evaluate_transfer(frame, ev, site=df.attrs["site"], log=lambda *_: None, **kwargs)
        sr["matched"].to_csv(out / f"matched_{label}.csv", index=False)
        sr["matched_by_cause"].to_csv(out / f"matched_by_cause_{label}.csv", index=False)
        sr["frozen_results"].to_csv(out / f"frozen_{label}.csv", index=False)
        sens[label] = {
            "frozen_nasim_test": sr["frozen_results"][
                (sr["frozen_results"]["split"] == "test")
                & (sr["frozen_results"]["detector"] == "NASIM-GBT (synthetic p>=0.98)")
            ][["recall", "FA_per_day", "F1", "lead_median_min"]].to_dict("records")[0],
            "matched_02": sr["matched"][
                (sr["matched"]["budget_FA_per_day"] - 0.2).abs() < 1e-9
            ][["detector", "qualifies_rec90", "setting", "test_FA_per_day",
               "test_recall", "test_lead_median_min"]].to_dict("records"),
        }

    shift = feature_shift_diagnostic(res["X"], frame, ev)
    shift.to_csv(out / "feature_shift.csv", index=False)

    summary = {
        "split_counts": res["split_counts"],
        "frozen_config": res["frozen_config"],
        "feature_changes": [
            {"item": a, "makkah_10s": b, "sandia_1m": c, "reason": d}
            for a, b, c, d in FEATURE_CHANGES_1MIN
        ],
        "sensitivities": sens,
    }
    (out / "transfer_summary.json").write_text(json.dumps(summary, indent=2, default=str),
                                               encoding="utf-8")

    print("\n=== SPLIT COUNTS ===")
    print(json.dumps(res["split_counts"], indent=2))
    print("\n=== ZERO-SHOT FROZEN OPERATING POINTS (TEST SPLIT) ===")
    ft = res["frozen_results"][res["frozen_results"]["split"] == "test"]
    print(ft[["detector", "TP", "FN", "FP", "precision", "recall", "F1",
              "FA_per_day", "lead_median_min", "delay_median_min"]].to_string(index=False))
    print("\n=== MATCHED FALSE-ALARM BUDGETS (OVERALL, RECALL >= 0.90 ON VAL) ===")
    cols = [c for c in ["budget_FA_per_day", "detector", "qualifies_rec90", "setting",
                        "val_FA_per_day", "val_recall", "test_FA_per_day", "test_recall",
                        "test_lead_median_min", "test_delay_median_min",
                        "diag_test_recall", "diag_test_FA_per_day", "diag_test_lead_median_min"]
            if c in res["matched"].columns]
    print(res["matched"][cols].to_string(index=False))
    print("\n=== MATCHED BY CAUSE AT 0.2 AND 0.5 FA/DAY ===")
    mc = res["matched_by_cause"]
    mc_sub = mc[mc["budget_FA_per_day"].isin([0.2, 0.5, 1.0])]
    mcols = [c for c in ["budget_FA_per_day", "cause", "detector", "qualifies_rec90", "setting",
                         "test_FA_per_day", "test_recall", "test_lead_median_min",
                         "diag_test_recall", "diag_test_lead_median_min"]
             if c in mc_sub.columns]
    print(mc_sub[mcols].to_string(index=False))
    print("\n=== FEATURE SHIFT DIAGNOSTIC ===")
    print(shift.to_string(index=False))


if __name__ == "__main__":
    main()
