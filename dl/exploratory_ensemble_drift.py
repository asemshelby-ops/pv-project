"""Exploratory follow-up on NREL System 4 (1-min): 3-seed DL ensembles & causal rolling thresholds.

EXPLORATORY (validation fold only; TEST fold is never loaded or scored).
Uses the winning hyperparameters selected by `dl.score_all` (from `--results`,
default `out/dl_readiness/nrel_sys4_1min/20261207-202436/results.json`).

Caveats (see docs/dl_readiness/nrel_sys4_1min/exploratory_ensemble_drift.md):
  - Rolling-threshold hyperparameters (window 30 vs 60 days, cap 0.15 vs 0.20)
    and matched-FA <= 0.10 operating points were explored on the validation fold,
    so headline rolling/matched figures are exploratory (optimistic).
  - Causal rolling recalibration relies on trailing-window FA/day computed from
    automatic temperature-rise labels; on a physical rig with independent marker
    labels (or active spray cooling that suppresses temperature rises), weekly
    self-labelling cannot operate in this form.

Usage:
  python -m dl.exploratory_ensemble_drift
  python -m dl.exploratory_ensemble_drift --nasim-only     # fast smoke/parity check
"""
from __future__ import annotations

import argparse
import json
import pathlib
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from analysis import jeddah_transfer as jt
from analysis.sandia_real_train import P_GRID_DENSE
from dl import baselines as b
from dl import diagnostics as dg
from dl import score_all as sa

DEFAULT_DATA = pathlib.Path("out/dl_readiness/nrel_sys4_1min.parquet")
DEFAULT_RESULTS = pathlib.Path("out/dl_readiness/nrel_sys4_1min/20261207-202436/results.json")
DEFAULT_OUT = pathlib.Path("out/dl_readiness/nrel_sys4_1min/exploratory")
DEFAULT_FIG = pathlib.Path("docs/dl_readiness/nrel_sys4_1min/fig_exploratory_drift.png")


def pick_with_cap(scored: list[tuple[float, dict]], cap: float) -> tuple[float, dict, bool]:
    """Same tie-breaking order as `jeddah_transfer.pick`, parameterized by FA/day `cap`."""
    def key(s: dict):
        lull = s["recall_non_irradiance"]
        return (s["recall"], lull if lull == lull else -1.0, -s["FA_per_day"])

    ok = [x for x in scored if x[1]["FA_per_day"] <= cap + 1e-12 and x[1]["recall"] == x[1]["recall"]]
    if ok:
        best = max(reversed(ok), key=lambda x: key(x[1]))
        return float(best[0]), best[1], True
    best = min(reversed(scored), key=lambda x: (x[1]["FA_per_day"], -x[1]["recall"]))
    return float(best[0]), best[1], False


def rolling_alarms(
    d: dict,
    p: np.ndarray,
    window_days: int,
    cap: float,
    step_days: int = 7,
    precomputed: dict[float, np.ndarray] | None = None,
    pre_scored: dict[float, tuple[pd.DataFrame, pd.DataFrame]] | None = None,
) -> tuple[np.ndarray, list[float]]:
    """Strictly causal rolling threshold: every `step_days` days, select threshold from
    `P_GRID_DENSE` on the trailing `window_days` strictly past days (`tune + val[:t]`)
    subject to `FA/day <= cap`, and apply only to the next `step_days` unseen days."""
    pre = precomputed if precomputed is not None else {float(t): dg.alarms_of(d, p, float(t)) for t in P_GRID_DENSE}
    hist = list(d["days"]["tune"])
    val_days = list(d["days"]["report"])
    dates = d["frame"]["date"].to_numpy()
    alarms = np.zeros(len(dates), dtype=bool)
    thrs: list[float] = []
    for i in range(0, len(val_days), step_days):
        win = hist[-window_days:]
        if pre_scored is not None:
            win_set = set(win)
            scored = [
                (float(t), dg.point(ev[ev["date_local"].isin(win_set)], day.reindex(win)))
                for t in P_GRID_DENSE
                for ev, day in (pre_scored[float(t)],)
            ]
        else:
            scored = [(float(t), dg.point(*dg.evaluate(d, pre[float(t)], win))) for t in P_GRID_DENSE]
        thr, _, _ = pick_with_cap(scored, cap)
        thrs.append(thr)
        chunk = val_days[i : i + step_days]
        mask = np.isin(dates, chunk)
        alarms[mask] = pre[thr][mask]
        hist.extend(chunk)
    return alarms, thrs


def _eval_row(
    d: dict,
    name: str,
    kind: str,
    thr_summary: str,
    alarms: np.ndarray,
    val_days: list[str],
    p: np.ndarray | None = None,
    tune_days: list[str] | None = None,
    pre: dict[float, np.ndarray] | None = None,
    pre_scored: dict[float, tuple[pd.DataFrame, pd.DataFrame]] | None = None,
) -> tuple[dict, tuple[pd.DataFrame, pd.DataFrame]]:
    ev, day = dg.evaluate(d, alarms, val_days)
    pt = dg.point(ev, day)
    det = ev.loc[ev["detected"], "delay_min"]
    delay_min = float(det.median()) if len(det) else float("nan")
    tune_rec = float("nan")
    tune_fa = float("nan")
    matched = float("nan")
    if kind == "frozen" and p is not None and tune_days is not None:
        ev_t, day_t = dg.evaluate(d, alarms, tune_days)
        pt_t = dg.point(ev_t, day_t)
        tune_rec = float(pt_t["recall"])
        tune_fa = float(pt_t["FA_per_day"])
        if pre_scored is not None:
            val_set = set(val_days)
            val_grid = [
                (float(t), dg.point(e[e["date_local"].isin(val_set)], dy.reindex(val_days)))
                for t in P_GRID_DENSE
                for e, dy in (pre_scored[float(t)],)
            ]
        else:
            grid_alarms = pre if pre is not None else {float(t): dg.alarms_of(d, p, float(t)) for t in P_GRID_DENSE}
            val_grid = [(float(t), dg.point(*dg.evaluate(d, grid_alarms[float(t)], val_days))) for t in P_GRID_DENSE]
        matched = float(dg.best_at(val_grid, dg.CAP)[1]["recall"])
    row = {
        "name": name,
        "kind": kind,
        "thr_summary": thr_summary,
        "tune_rec": tune_rec,
        "tune_fa": tune_fa,
        "val_rec": float(pt["recall"]),
        "val_fa": float(pt["FA_per_day"]),
        "val_lull_rec": float(pt["recall_non_irradiance"]),
        "delay_min": delay_min,
        "matched_rec_010": matched,
    }
    return row, (ev, day)


def _plot_drift(rows: list[dict], tables: dict[str, tuple[pd.DataFrame, pd.DataFrame]], val_days: list[str], fig_path: pathlib.Path) -> None:
    by_name = {r["name"]: r for r in rows}
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 4.8), dpi=150)

    pairs = [
        ("NASIM-GBT (frozen)", "NASIM-GBT + roll30 (cap 0.15)", "#1976d2", "NASIM-GBT"),
        ("1D-CNN 3-seed ens (frozen)", "1D-CNN-ens + roll30 (cap 0.15)", "#d97724", "1D-CNN ens"),
        ("GRU 3-seed ens (frozen)", "GRU-ens + roll30 (cap 0.15)", "#7e3ff2", "GRU ens"),
        ("NASIM + 1D-CNN-ens (frozen)", "NASIM+CNN-ens + roll30 (cap 0.15)", "#159a6a", "NASIM+CNN-ens"),
    ]
    offsets_frz = {
        "NASIM-GBT": (6, -12),
        "1D-CNN ens": (7, 4),
        "GRU ens": (7, -10),
        "NASIM+CNN-ens": (-18, 9),
    }
    offsets_roll = {
        "NASIM-GBT": (6, -14),
        "1D-CNN ens": (7, 6),
        "GRU ens": (7, -8),
        "NASIM+CNN-ens": (-28, -16),
    }

    ax1.axvline(0.20, color="#b71c1c", linestyle="--", linewidth=1.2, label="FA budget (0.20/day)")
    for frz_k, roll_k, col, short in pairs:
        if frz_k not in by_name or roll_k not in by_name:
            continue
        rf, rr = by_name[frz_k], by_name[roll_k]
        xf, yf = rf["val_fa"], rf["val_rec"] * 100.0
        xr, yr = rr["val_fa"], rr["val_rec"] * 100.0
        ax1.scatter([xf], [yf], color=col, s=55, marker="o", zorder=4)
        ax1.scatter([xr], [yr], color=col, s=55, marker="s", zorder=4)
        ax1.annotate("", xy=(xr, yr), xytext=(xf, yf),
                     arrowprops=dict(arrowstyle="->", color=col, lw=1.4, alpha=0.8), zorder=3)
        ax1.annotate(f"{short} (frz)", (xf, yf), xytext=offsets_frz[short],
                     textcoords="offset points", fontsize=8)
        ax1.annotate(f"{short} (roll)", (xr, yr), xytext=offsets_roll[short],
                     textcoords="offset points", fontsize=8)
    ax1.set_title("A. Frozen winter threshold -> Causal 30-day rolling threshold (exploratory)")
    ax1.set_xlabel("Validation false alarms per day (Apr-Jul 2016)")
    ax1.set_ylabel("Validation recall, %")
    ax1.set_xlim(0.05, 0.75)
    ax1.set_ylim(58, 86)
    ax1.grid(True, alpha=0.3)
    ax1.legend(loc="lower right", frameon=False, fontsize=8.5)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Panel B: trailing 21-day FA/day across val_days
    series_cfg = [
        ("NASIM-GBT (frozen)", "#1976d2", "--", 1.8),
        ("NASIM-GBT + roll30 (cap 0.15)", "#1976d2", "-", 2.0),
        ("1D-CNN 3-seed ens (frozen)", "#d97724", "--", 1.8),
        ("1D-CNN-ens + roll30 (cap 0.15)", "#d97724", "-", 2.0),
    ]
    idx = pd.Index(val_days)
    x = np.arange(len(val_days))
    for name, col, ls, lw in series_cfg:
        if name not in tables:
            continue
        day = tables[name][1].reindex(idx)
        fp_roll = day["fp"].rolling(21, min_periods=7).sum()
        obs_roll = day["obs_h"].rolling(21, min_periods=7).sum() / jt.DAY_H
        fa_roll = (fp_roll / obs_roll).to_numpy()
        ax2.plot(x[6:], fa_roll[6:], color=col, linestyle=ls, linewidth=lw, label=name)
    ax2.axhline(0.20, color="#b71c1c", linestyle=":", linewidth=1.3, label="Budget (0.20 FA/day)")
    tick_pos = np.linspace(0, len(val_days) - 1, 5, dtype=int)
    ax2.set_xticks(tick_pos)
    ax2.set_xticklabels([val_days[i][5:] for i in tick_pos])
    ax2.set_title("B. Seasonal false-alarm drift across spring -> summer")
    ax2.set_xlabel("Validation date (2016, trailing 21-day window)")
    ax2.set_ylabel("Trailing 21-day FA/day")
    ax2.grid(True, alpha=0.3)
    ax2.legend(loc="upper left", frameon=False, fontsize=8)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.text(
        0.01, 0.01,
        "EXPLORATORY (validation only, 104 days Apr-Jul 2016; TEST 140 days locked). "
        "Rolling threshold recalibrates weekly on trailing 30 strictly past rule-labelled days.",
        fontsize=8, color="#444444",
    )
    fig.tight_layout(rect=[0, 0.04, 1, 1])
    fig_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_path, dpi=150)
    plt.close(fig)


def run(
    data_path: pathlib.Path = DEFAULT_DATA,
    results_path: pathlib.Path = DEFAULT_RESULTS,
    out_dir: pathlib.Path = DEFAULT_OUT,
    fig_path: pathlib.Path | None = DEFAULT_FIG,
    nasim_only: bool = False,
    cache_preds: bool = False,
) -> dict:
    t0 = time.time()
    df = pd.read_parquet(data_path)
    res = json.loads(results_path.read_text(encoding="utf-8"))
    folds = sa.default_split(df)
    # TEST fold is NEVER loaded into detector_data.
    d = sa.detector_data(df, folds, folds["val"], events=None)
    tune_days, val_days = list(folds["tune"]), list(folds["val"])

    sel = res["selected"]
    preds_cache = out_dir / "preds_cache.npz"
    preds: dict[str, np.ndarray] = {}
    if cache_preds and preds_cache.exists():
        loaded = np.load(preds_cache)
        preds = {k: loaded[k] for k in loaded.files}

    if "nasim" not in preds:
        preds["nasim"], _ = b.gbt_fit(d, sel[b.NASIM]["best"]["settings"])
    if not nasim_only:
        for s in b.DL_SEEDS:
            kc = f"cnn_s{s}"
            if kc not in preds:
                preds[kc], _ = b.dl_fit(d, b.CNN, sel[b.CNN]["best"]["settings"], s)
            kg = f"gru_s{s}"
            if kg not in preds:
                preds[kg], _ = b.dl_fit(d, b.GRU, sel[b.GRU]["best"]["settings"], s)
        preds["cnn_ens"] = (preds["cnn_s0"] + preds["cnn_s1"] + preds["cnn_s2"]) / 3.0
        preds["gru_ens"] = (preds["gru_s0"] + preds["gru_s1"] + preds["gru_s2"]) / 3.0
        preds["hybrid"] = 0.5 * (preds["nasim"] + preds["cnn_ens"])
        if cache_preds:
            out_dir.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(preds_cache, **preds)

    rows: list[dict] = []
    tables: dict[str, tuple[pd.DataFrame, pd.DataFrame]] = {}
    pre_cache: dict[str, dict[float, np.ndarray]] = {}
    pre_scored_cache: dict[str, dict[float, tuple[pd.DataFrame, pd.DataFrame]]] = {}
    all_eval_days = tune_days + val_days

    def get_pre(key: str) -> dict[float, np.ndarray]:
        if key not in pre_cache:
            p = preds[key]
            pre_cache[key] = {float(t): dg.alarms_of(d, p, float(t)) for t in P_GRID_DENSE}
        return pre_cache[key]

    def get_pre_scored(key: str) -> dict[float, tuple[pd.DataFrame, pd.DataFrame]]:
        if key not in pre_scored_cache:
            pre = get_pre(key)
            pre_scored_cache[key] = {float(t): dg.evaluate(d, pre[float(t)], all_eval_days) for t in P_GRID_DENSE}
        return pre_scored_cache[key]

    def add_frozen(name: str, key: str) -> None:
        p = preds[key]
        pre = get_pre(key)
        ps = get_pre_scored(key)
        tune_set = set(tune_days)
        scored = [
            (float(t), dg.point(ev[ev["date_local"].isin(tune_set)], day.reindex(tune_days)))
            for t in P_GRID_DENSE
            for ev, day in (ps[float(t)],)
        ]
        thr, _, _ = jt.pick(scored)
        row, tab = _eval_row(
            d, name, "frozen", f"{thr:.2f}", pre[float(thr)], val_days,
            p=p, tune_days=tune_days, pre=pre, pre_scored=ps,
        )
        rows.append(row)
        tables[name] = tab

    def add_rolling(name: str, key: str, window_days: int, cap: float) -> None:
        pre = get_pre(key)
        ps = get_pre_scored(key)
        al, thrs = rolling_alarms(
            d, preds[key], window_days=window_days, cap=cap, step_days=7, precomputed=pre, pre_scored=ps
        )
        row, tab = _eval_row(d, name, "rolling", f"{min(thrs):.2f}..{max(thrs):.2f}", al, val_days)
        rows.append(row)
        tables[name] = tab

    add_frozen("NASIM-GBT (frozen)", "nasim")
    if not nasim_only:
        for s in b.DL_SEEDS:
            add_frozen(f"1D-CNN s{s} (frozen)", f"cnn_s{s}")
        add_frozen("1D-CNN 3-seed ens (frozen)", "cnn_ens")
        add_frozen("GRU 3-seed ens (frozen)", "gru_ens")
        add_frozen("NASIM + 1D-CNN-ens (frozen)", "hybrid")

    add_rolling("NASIM-GBT + roll30 (cap 0.20)", "nasim", 30, 0.20)
    add_rolling("NASIM-GBT + roll30 (cap 0.15)", "nasim", 30, 0.15)
    add_rolling("NASIM-GBT + roll60 (cap 0.15)", "nasim", 60, 0.15)
    if not nasim_only:
        add_rolling("1D-CNN-ens + roll30 (cap 0.20)", "cnn_ens", 30, 0.20)
        add_rolling("1D-CNN-ens + roll30 (cap 0.15)", "cnn_ens", 30, 0.15)
        add_rolling("GRU-ens + roll30 (cap 0.15)", "gru_ens", 30, 0.15)
        add_rolling("NASIM+CNN-ens + roll30 (cap 0.15)", "hybrid", 30, 0.15)

    comparisons: dict[str, dict] = {}
    dr = dg.draws(tables, val_days)
    pairs = [
        ("1D-CNN 3-seed ens (frozen)", "NASIM-GBT (frozen)"),
        ("GRU 3-seed ens (frozen)", "NASIM-GBT (frozen)"),
        ("NASIM + 1D-CNN-ens (frozen)", "NASIM-GBT (frozen)"),
        ("NASIM-GBT + roll30 (cap 0.15)", "NASIM-GBT (frozen)"),
        ("1D-CNN-ens + roll30 (cap 0.15)", "NASIM-GBT + roll30 (cap 0.15)"),
        ("NASIM+CNN-ens + roll30 (cap 0.15)", "NASIM-GBT + roll30 (cap 0.15)"),
    ]
    by_name = {r["name"]: r for r in rows}
    for a_name, b_name in pairs:
        if a_name in dr and b_name in dr:
            c = dg.ci(dr[a_name] - dr[b_name])
            comparisons[f"{a_name} - {b_name}"] = {
                "recall_diff_pp": [round(v * 100.0, 2) for v in c["recall"]],
                "fa_diff": [round(v, 3) for v in c["FA_per_day"]],
                "fa_a": round(by_name[a_name]["val_fa"], 3),
                "fa_b": round(by_name[b_name]["val_fa"], 3),
            }

    summary = {
        "rows": rows,
        "comparisons": comparisons,
        "elapsed_s": round(time.time() - t0, 1),
    }
    if not nasim_only:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "exploratory_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        if fig_path is not None:
            _plot_drift(rows, tables, val_days, fig_path)
    return summary


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Exploratory NREL 1-min 3-seed ensembles & causal rolling thresholds.")
    ap.add_argument("--data", type=pathlib.Path, default=DEFAULT_DATA)
    ap.add_argument("--results", type=pathlib.Path, default=DEFAULT_RESULTS)
    ap.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    ap.add_argument("--fig", type=pathlib.Path, default=DEFAULT_FIG)
    ap.add_argument("--no-fig", action="store_true", help="Skip writing figure")
    ap.add_argument("--nasim-only", action="store_true", help="Run NASIM-GBT rows only (fast check)")
    ap.add_argument("--cache-preds", action="store_true", help="Cache/reuse model predictions in out/preds_cache.npz")
    args = ap.parse_args(argv)

    summary = run(
        data_path=args.data,
        results_path=args.results,
        out_dir=args.out,
        fig_path=None if args.no_fig else args.fig,
        nasim_only=args.nasim_only,
        cache_preds=args.cache_preds,
    )
    print(f"Done in {summary['elapsed_s']:.1f} s ({len(summary['rows'])} rows, {len(summary['comparisons'])} comparisons)")
    for r in summary["rows"]:
        print(f"  {r['name']:36s} thr={r['thr_summary']:10s} val_rec={r['val_rec']*100:5.2f}% val_fa={r['val_fa']:.4f}")


if __name__ == "__main__":
    main()
