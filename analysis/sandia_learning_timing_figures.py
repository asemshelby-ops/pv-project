"""Figures for docs/LEARNING_CURVE_AND_TIMING.md (secondary analyses on Sandia 2020).

Every figure is stamped with `REAL_DATA_STAMP = "real data, Sandia 2020"`.
300 dpi PNG output in `docs/learning_curve_sandia/`.
"""
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import report, sandia_figures, sandia_learning_curve  # noqa: E402

REAL_DATA_STAMP = sandia_figures.REAL_DATA_STAMP  # "real data, Sandia 2020"
OUT_DIR = pathlib.Path("docs/learning_curve_sandia")


def _save(fig, out, name, stamp_y=-0.04):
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


def _plot_lc_panels(sum_df, experiment, det_specs, x_ticks, suptitle, out, filename):
    report.style()
    fig, ax = plt.subplots(1, 3, figsize=(8.4, 2.95), gridspec_kw={"wspace": 0.30})
    sub = sum_df[sum_df["experiment"] == experiment]

    panels = [
        ("test_recall_non_irradiance", "Wind-lull recall on test (%)", 100.0, (0, 106), False),
        ("test_recall", "Overall recall on test (%)", 100.0, (55, 104), False),
        ("test_FA_per_day", "Achieved test FA/day", 1.0, (0, None), True),
    ]
    x_pos = np.arange(len(x_ticks), dtype=float)
    x_map = {int(v): float(i) for i, v in enumerate(x_ticks)}

    for pi, (col, ylab, scale, ylim, is_fa) in enumerate(panels):
        a = ax[pi]
        max_y = 0.28
        for det_key, lbl, col_hex, mk, ls in det_specs:
            dg = sub[sub["detector"] == det_key].sort_values("n_days")
            if not len(dg):
                continue
            xs = np.array([x_map[int(n)] for n in dg["n_days"]])
            med = dg[f"rand_med_{col}"].to_numpy(dtype=float) * scale
            lo = dg[f"rand_min_{col}"].to_numpy(dtype=float) * scale
            hi = dg[f"rand_max_{col}"].to_numpy(dtype=float) * scale
            pref = dg[f"prefix_{col}"].to_numpy(dtype=float) * scale

            a.fill_between(xs, lo, hi, color=col_hex, alpha=0.14, lw=0)
            a.plot(xs, med, color=col_hex, lw=1.7, ls=ls, marker=mk, ms=4.5, label=lbl, zorder=4)
            # Chronological prefix as hollow marker
            a.plot(xs, pref, color=col_hex, lw=0.0, marker=mk, ms=5.0,
                   mfc="white", mec=col_hex, mew=1.1, zorder=5)
            max_y = max(max_y, float(np.nanmax(hi)), float(np.nanmax(pref)))

        if is_fa:
            a.axhline(0.20, color="#b03a2e", lw=0.95, ls="--", zorder=2, label="0.20 FA/day budget")
            cap = min(max(0.45, max_y * 1.12), 1.20)
            a.set_ylim(0.0, cap)
        else:
            a.set_ylim(*ylim)
        a.set_xticks(x_pos, [str(v) for v in x_ticks], fontsize=6.8)
        a.set_xlabel("Local training / adaptation days (N)", fontsize=7.0)
        a.set_ylabel(ylab, fontsize=7.0)
        if pi == 0:
            a.set_title("Wind-lull recall (primary)", fontsize=7.5, fontweight="bold")
            a.legend(loc="lower right", fontsize=5.6, frameon=True)
        elif pi == 1:
            a.set_title("Overall spike recall", fontsize=7.5, fontweight="bold")
        else:
            a.set_title("Achieved test FA/day (target ≤ 0.20)", fontsize=7.5, fontweight="bold")
            a.legend(loc="upper right", fontsize=5.6, frameon=True)

    fig.text(
        0.5, -0.055,
        "Solid markers/shading: median & min–max across 5 random whole-day subsets; hollow markers: chronological prefix.",
        ha="center", va="top", fontsize=6.0, color=report.MUTED,
    )
    fig.suptitle(suptitle, y=1.04, fontsize=8.2, fontweight="bold")
    return _save(fig, out, filename, stamp_y=-0.125)


def fig_learning_curve_cold_start(lc_summary_df, out=OUT_DIR):
    """Fig 1: Cold-start learning curve (7, 14, 30, 60, all=167 val days)."""
    sub = lc_summary_df[lc_summary_df["experiment"] == "cold_start"]
    ticks = sorted(int(v) for v in sub["n_days"].unique())
    specs = [
        ("NASIM-GBT", "NASIM-GBT (50 trees)", report.SLOT[2], "o", "-"),
        ("CUSUM", "CUSUM (same days)", report.SLOT[1], "s", "--"),
    ]
    return _plot_lc_panels(
        lc_summary_df, "cold_start", specs, ticks,
        f"Cold-start learning curve on Sandia 2020 (secondary analysis; {REAL_DATA_STAMP})",
        out, "fig1_learning_curve_cold_start",
    )


def fig_learning_curve_finetune(lc_summary_df, out=OUT_DIR):
    """Fig 2: Pre-train Feb-Apr (90d), fine-tune on N later days (May 1 - Jul 16)."""
    sub = lc_summary_df[lc_summary_df["experiment"] == "pretrain_feb_apr_finetune"]
    ticks = sorted(int(v) for v in sub["n_days"].unique())
    specs = [
        ("NASIM-GBT (fine-tuned)", "NASIM fine-tuned (35+15)", report.SLOT[2], "o", "-"),
        ("NASIM-GBT (threshold-recal only)", "NASIM thresh.-recal only", report.SLOT[0], "^", "-."),
        ("CUSUM (later days)", "CUSUM (same N days)", report.SLOT[1], "s", "--"),
    ]
    return _plot_lc_panels(
        lc_summary_df, "pretrain_feb_apr_finetune", specs, ticks,
        f"Pre-train Feb–Apr, adapt on N later days (May–Jul 16; {REAL_DATA_STAMP})",
        out, "fig2_learning_curve_finetune",
    )


def fig_alarm_timing_by_cause(timing_summary_df, out=OUT_DIR):
    """Fig 3: Median & IQR alarm timing and remaining rise fraction by cause (NASIM vs CUSUM)."""
    report.style()
    fig, ax = plt.subplots(2, 2, figsize=(8.0, 5.0), gridspec_kw={"wspace": 0.28, "hspace": 0.38})

    causes = ["non_irradiance", "irradiance", "mixed", "all"]
    clabels = ["Wind-lull\n(n=103)", "Irradiance\n(n=395)", "Mixed\n(n=93)", "All spikes\n(n=591)"]
    dets = [
        ("NASIM-GBT", "NASIM-GBT (0.060 FA/d)", report.SLOT[2], "o", -0.14),
        ("CUSUM", "CUSUM (0.071 FA/d)", report.SLOT[1], "s", +0.14),
    ]
    panels = [
        (ax[0, 0], "onset_to_alarm_min", "Onset → alarm (min)", "Minutes from spike onset to alarm", 1.0, False),
        (ax[0, 1], "cross3c_to_alarm_min", "3 °C crossing → alarm (min)", "Minutes relative to 3 °C crossing (< 0 = early)", 1.0, True),
        (ax[1, 0], "alarm_to_peak_min", "Alarm → peak (min)", "Remaining minutes from alarm to peak", 1.0, False),
        (ax[1, 1], "frac_rise_remaining", "Rise still to come (%)", "Fraction of temperature rise remaining at alarm", 100.0, False),
    ]
    x = np.arange(len(causes), dtype=float)

    for pi, (a, col, ylab, title, scale, zero_line) in enumerate(panels):
        if zero_line:
            a.axhspan(-4.0, 0.0, color="#eef8f4", zorder=0)
            a.axhline(0.0, color="#1a5c44", lw=0.85, ls="--", zorder=1)
        for dkey, dlbl, col_hex, mk, dx in dets:
            sub = timing_summary_df[timing_summary_df["detector"] == dkey]
            meds, los, his = [], [], []
            for c in causes:
                r = sub[sub["cause"] == c].iloc[0]
                m = float(r[f"{col}_median"]) * scale
                q25 = float(r[f"{col}_q25"]) * scale
                q75 = float(r[f"{col}_q75"]) * scale
                meds.append(m)
                los.append(max(0.0, m - q25))
                his.append(max(0.0, q75 - m))
            a.errorbar(
                x + dx, meds, yerr=[los, his], fmt=mk, color=col_hex, ecolor=col_hex,
                elinewidth=1.4, capsize=3.0, ms=5.0, label=dlbl, zorder=4,
            )
        a.set_xticks(x, clabels, fontsize=6.6)
        a.set_xlim(-0.5, 3.5)
        a.set_ylabel(ylab, fontsize=7.0)
        a.set_title(title, fontsize=7.4, fontweight="bold")
        if pi == 0:
            a.legend(loc="upper left", fontsize=6.0, frameon=True)
        elif pi == 1:
            a.set_ylim(-3.2, 3.2)
            a.text(3.42, -2.95, "Early warning (< 3 °C)", ha="right", va="bottom",
                   fontsize=5.8, color="#1a5c44", style="italic")
        elif pi == 3:
            a.set_ylim(0.0, 100.0)

    fig.suptitle(
        f"Alarm timing (median & IQR) at frozen 0.20 FA/day points on test ({REAL_DATA_STAMP})",
        y=1.01, fontsize=8.3, fontweight="bold",
    )
    return _save(fig, out, "fig3_alarm_timing_by_cause")


def main(data_dir=sandia_learning_curve.DEFAULT_OUT, out=OUT_DIR):
    data_dir = pathlib.Path(data_dir)
    lc_sum = pd.read_csv(data_dir / "learning_curve_summary.csv")
    tm_sum = pd.read_csv(data_dir / "test_alarm_timing_summary.csv")
    paths = [
        fig_learning_curve_cold_start(lc_sum, out=out),
        fig_learning_curve_finetune(lc_sum, out=out),
        fig_alarm_timing_by_cause(tm_sum, out=out),
    ]
    for p in paths:
        print("wrote", p)


if __name__ == "__main__":
    main()
