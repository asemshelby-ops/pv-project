"""Figures for docs/DL_BENCHMARK_SANDIA.md (secondary PC-only DL benchmark on Sandia 2020).

Every figure is stamped with `REAL_DATA_STAMP = "real data, Sandia 2020"`.
300 dpi PNG output in `docs/dl_benchmark_sandia/`.
"""
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import report, sandia_dl_benchmark, sandia_figures  # noqa: E402

REAL_DATA_STAMP = sandia_figures.REAL_DATA_STAMP  # "real data, Sandia 2020"
OUT_DIR = pathlib.Path("docs/dl_benchmark_sandia")

MODEL_STYLE = [
    ("GRU (10-min raw)", "GRU (10-min raw, PC)", "#6c3483", "-", "D"),
    ("1D-CNN (10-min raw)", "1D-CNN (10-min raw, PC)", "#1f618d", "-", "o"),
    ("NASIM-GBT", "NASIM-GBT (50 trees, ESP32)", report.SLOT[2], "-", "^"),
    ("CUSUM", "CUSUM (2 params, ESP32)", report.SLOT[1], "--", "s"),
    ("Dilated 1D-CNN (30-min raw)", "Dilated 1D-CNN (30-min, PC)", "#7f8c8d", ":", "v"),
    ("MLP (10 NASIM features)", "MLP (10 features, PC)", "#c0392b", "-.", "P"),
]


def _save(fig, out, name, stamp_y=-0.05):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fig.text(
        0.5, stamp_y, REAL_DATA_STAMP, ha="center", va="top",
        fontsize=7.5, color="#1a5c44", fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.22", facecolor="#eef8f4", edgecolor="#1a5c44", lw=0.6),
    )
    png_path = out / f"{name}.png"
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return png_path


def _pareto_frontier(df_sub, y_col, max_fa=0.65):
    """Upper-envelope recall vs FA/day curve (monotone non-decreasing in FA/day)."""
    d = df_sub[np.isfinite(df_sub["test_FA_per_day"]) & np.isfinite(df_sub[y_col])].copy()
    d = d[d["test_FA_per_day"] <= max_fa].sort_values(["test_FA_per_day", y_col], ascending=[True, False])
    xs, ys = [], []
    best = -1.0
    for fa, val in zip(d["test_FA_per_day"].to_numpy(), d[y_col].to_numpy()):
        if val > best + 1e-12:
            xs.append(float(fa))
            ys.append(float(val))
            best = float(val)
    if xs and xs[-1] < max_fa:
        xs.append(max_fa)
        ys.append(best)
    return np.array(xs), np.array(ys)


def fig_dl_recall_vs_far_curves(curves_df, results_df, out=OUT_DIR):
    """Fig 1: Wind-lull & overall recall vs test FA/day curves with val-calibrated 0.20 markers."""
    report.style()
    fig, ax = plt.subplots(1, 2, figsize=(8.2, 3.35), gridspec_kw={"wspace": 0.25})
    val02 = results_df[(results_df["eval_mode"] == "val_calibrated") & (results_df["budget_FA_per_day"] == 0.2)]

    panels = [
        (ax[0], "test_recall_non_irradiance", "Wind-lull recall on test (%)", "Wind-lull recall vs FA/day (primary)", (45, 103)),
        (ax[1], "test_recall", "Overall spike recall on test (%)", "Overall recall vs FA/day", (72, 102)),
    ]
    for pi, (a, ycol, ylab, title, ylim) in enumerate(panels):
        a.axvline(0.20, color="#b03a2e", lw=0.95, ls="--", zorder=1)
        for mkey, lbl, col, ls, mk in MODEL_STYLE:
            sub = curves_df[curves_df["model"] == mkey]
            if not len(sub):
                continue
            xs, ys = _pareto_frontier(sub, ycol, max_fa=0.60)
            if len(xs):
                a.step(xs, ys * 100.0, where="post", color=col, lw=1.65, ls=ls, label=lbl, zorder=3)
            vr = val02[val02["model"] == mkey]
            if len(vr):
                a.scatter(
                    float(vr["test_FA_per_day"].iloc[0]),
                    float(vr[ycol].iloc[0]) * 100.0,
                    s=38, color=col, marker=mk, edgecolors="white", linewidths=0.7, zorder=6,
                )
        a.set_xlim(0.0, 0.58)
        a.set_ylim(*ylim)
        a.set_xlabel("False alarms per day on test (FA/day)", fontsize=7.2)
        a.set_ylabel(ylab, fontsize=7.2)
        a.set_title(title, fontsize=7.8, fontweight="bold")
        if pi == 0:
            a.text(0.208, ylim[0] + 1.5, "0.20 FA/d\nbudget", fontsize=5.8, color="#b03a2e", va="bottom")
        else:
            a.text(0.192, ylim[0] + 1.0, "0.20 FA/d\nbudget", fontsize=5.8, color="#b03a2e",
                   va="bottom", ha="right")
            a.legend(loc="lower right", fontsize=5.6, frameon=True)

    fig.text(
        0.5, -0.045,
        "Step curves: test Pareto frontier across thresholds. Solid markers: strict val-calibrated 0.20 FA/day operating points.",
        ha="center", va="top", fontsize=6.0, color=report.MUTED,
    )
    fig.suptitle(
        f"PC-only deep learning vs ESP32 NASIM-GBT & CUSUM on Sandia 2020 ({REAL_DATA_STAMP})",
        y=1.03, fontsize=8.3, fontweight="bold",
    )
    return _save(fig, out, "fig1_dl_recall_vs_far_curves", stamp_y=-0.105)


def fig_dl_by_cause_and_paired_ci(results_df, paired_df, out=OUT_DIR):
    """Fig 2: Exact test-matched <= 0.20 FA/day recall by cause + paired diff vs NASIM-GBT (95% CI)."""
    report.style()
    fig, ax = plt.subplots(1, 2, figsize=(8.6, 3.65),
                           gridspec_kw={"wspace": 0.44, "width_ratios": [1.22, 1.0]})

    # Panel A: Recall by cause at exact test-matched <= 0.20 FA/day
    tm02 = results_df[
        (results_df["eval_mode"] == "test_matched_oracle_far") & (results_df["budget_FA_per_day"] == 0.2)
    ]
    causes = [
        ("test_recall_non_irradiance", "Wind-lull\n(n=103)"),
        ("test_recall_irradiance", "Irradiance\n(n=395)"),
        ("test_recall_mixed", "Mixed\n(n=93)"),
        ("test_recall", "All\n(n=591)"),
    ]
    x = np.arange(len(causes), dtype=float)
    n_m = len(MODEL_STYLE)
    w = 0.13
    for mi, (mkey, lbl, col, _, _) in enumerate(MODEL_STYLE):
        r = tm02[tm02["model"] == mkey]
        if not len(r):
            continue
        r = r.iloc[0]
        vals = [float(r[c]) * 100.0 for c, _ in causes]
        los = [max(0.0, (float(r[c]) - float(r[f"{c}_lo"])) * 100.0) for c, _ in causes]
        his = [max(0.0, (float(r[f"{c}_hi"]) - float(r[c])) * 100.0) for c, _ in causes]
        offs = x + (mi - (n_m - 1) / 2.0) * w
        ax[0].bar(offs, vals, width=w * 0.92, color=col, edgecolor="white", lw=0.4, label=lbl)
        ax[0].errorbar(offs, vals, yerr=[los, his], fmt="none", ecolor=report.INK,
                       elinewidth=0.75, capsize=1.5, zorder=5)

    ax[0].set_xticks(x, [lbl for _, lbl in causes], fontsize=6.8)
    ax[0].set_ylim(55.0, 104.0)
    ax[0].set_ylabel("Recall at exact matched ≤ 0.20 FA/day (%)", fontsize=7.0)
    ax[0].set_title("Recall by cause at matched ≤ 0.20 FA/day (95% CI)", fontsize=7.4, fontweight="bold")
    ax[0].legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=2, fontsize=5.5, frameon=True)

    # Panel B: Paired wind-lull recall diff vs NASIM-GBT (both val-calibrated & test-matched 0.20)
    comp_models = [
        ("GRU (10-min raw)", "GRU\n(10-min)"),
        ("1D-CNN (10-min raw)", "1D-CNN\n(10-min)"),
        ("Dilated 1D-CNN (30-min raw)", "Dilated CNN\n(30-min)"),
        ("CUSUM", "CUSUM"),
        ("MLP (10 NASIM features)", "MLP\n(10 feat.)"),
    ]
    y_pos = np.arange(len(comp_models), dtype=float)
    ax[1].axvline(0.0, color=report.INK, lw=0.9, ls="--", zorder=1)
    mode_specs = [
        ("test_matched_oracle_far", "Exact matched ≤ 0.20 FA/d", "#1f618d", "o", +0.15),
        ("val_calibrated", "Strict val-calibrated 0.20 FA/d", "#1a5c44", "s", -0.15),
    ]
    for mode, mlbl, col, mk, dy in mode_specs:
        psub = paired_df[
            (paired_df["eval_mode"] == mode)
            & (paired_df["budget_FA_per_day"] == 0.2)
            & (paired_df["reference"] == "NASIM-GBT")
        ]
        diffs, los, his = [], [], []
        for mkey, _ in comp_models:
            rr = psub[psub["model"] == mkey]
            if not len(rr):
                diffs.append(np.nan); los.append(0.0); his.append(0.0)
                continue
            rr = rr.iloc[0]
            d = float(rr["diff_recall_non_irradiance"]) * 100.0
            lo = float(rr["diff_recall_non_irradiance_lo"]) * 100.0
            hi = float(rr["diff_recall_non_irradiance_hi"]) * 100.0
            diffs.append(d)
            los.append(max(0.0, d - lo))
            his.append(max(0.0, hi - d))
        ax[1].errorbar(
            diffs, y_pos + dy, xerr=[los, his], fmt=mk, color=col, ecolor=col,
            elinewidth=1.2, capsize=2.5, ms=4.8, label=mlbl, zorder=4,
        )

    ax[1].set_yticks(y_pos, [lbl for _, lbl in comp_models], fontsize=6.6)
    ax[1].invert_yaxis()
    ax[1].set_xlabel("Paired Δ wind-lull recall vs NASIM-GBT (pp, 95% CI)", fontsize=6.9)
    ax[1].set_title("Paired gain over NASIM-GBT (wind-lull)", fontsize=7.4, fontweight="bold")
    ax[1].legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=1, fontsize=5.6, frameon=True)

    fig.suptitle(
        f"Per-cause recall and paired wind-lull gain vs NASIM-GBT ({REAL_DATA_STAMP})",
        y=1.02, fontsize=8.3, fontweight="bold",
    )
    return _save(fig, out, "fig2_dl_by_cause_and_paired_ci", stamp_y=-0.27)


def main(data_dir=sandia_dl_benchmark.DEFAULT_OUT, out=OUT_DIR):
    data_dir = pathlib.Path(data_dir)
    res_df = pd.read_csv(data_dir / "test_dl_results.csv")
    paired_df = pd.read_csv(data_dir / "test_dl_paired.csv")
    curves_df = pd.read_csv(data_dir / "test_dl_curves.csv")
    paths = [
        fig_dl_recall_vs_far_curves(curves_df, res_df, out=out),
        fig_dl_by_cause_and_paired_ci(res_df, paired_df, out=out),
    ]
    for p in paths:
        print("wrote", p)


if __name__ == "__main__":
    main()
