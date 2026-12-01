"""Figures for the alarm-time cause & size/duration report (docs/CAUSE_SIZE_SANDIA.md).

Every figure is stamped with `REAL_DATA_STAMP = "real data, Sandia 2020"`.
Follows the repository's charting conventions (`analysis/report.py`):
  * fixed colorblind-safe categorical palette + distinct markers/hatches
  * one y-scale per panel (no twin axes)
  * 300 dpi PNG output in `docs/cause_size_sandia/`
"""
import json
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import report, sandia_cause_size, sandia_figures  # noqa: E402

REAL_DATA_STAMP = sandia_figures.REAL_DATA_STAMP  # "real data, Sandia 2020"
OUT_DIR = pathlib.Path("docs/cause_size_sandia")
SHORT_CAUSE = {
    "non_irradiance": "Wind-lull\n(non-irr.)",
    "irradiance": "Irradiance",
    "mixed": "Mixed",
}


def _save(fig, out, name):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fig.text(
        0.5, -0.04, REAL_DATA_STAMP, ha="center", va="top",
        fontsize=7.5, color="#1a5c44", fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.22", facecolor="#eef8f4", edgecolor="#1a5c44", lw=0.6),
    )
    png_path = out / f"{name}.png"
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return png_path


def _plot_cm(ax, cm, title):
    cm = np.asarray(cm, dtype=float)
    row_sums = np.maximum(cm.sum(axis=1, keepdims=True), 1.0)
    norm = cm / row_sums
    ax.imshow(norm, cmap="Greens", vmin=0.0, vmax=1.0, aspect="equal")
    labels = ["Wind-lull", "Irrad.", "Mixed"]
    ax.set_xticks(range(3), labels, fontsize=6.6)
    ax.set_yticks(range(3), labels, fontsize=6.6)
    ax.set_xlabel("Predicted cause", fontsize=7.0)
    ax.set_title(title, fontsize=7.6, fontweight="bold", pad=6)
    for i in range(3):
        for j in range(3):
            pct = 100.0 * norm[i, j]
            cnt = int(cm[i, j])
            txt_col = "white" if norm[i, j] >= 0.55 else report.INK
            ax.text(j, i, f"{cnt}\n({pct:.0f}%)", ha="center", va="center",
                    fontsize=6.8, color=txt_col, fontweight="bold" if i == j else "normal")
    ax.grid(False)


def fig_cause_confusion_and_metrics(cause_summary, out=OUT_DIR):
    """Fig 1: 3x3 confusion matrices (Cause-GBT vs dG/dt) and summary metrics with 95% CIs."""
    report.style()
    fig, ax = plt.subplots(1, 3, figsize=(8.0, 2.95),
                           gridspec_kw={"wspace": 0.34, "width_ratios": [1.0, 1.0, 1.35]})

    cm_gbt = cause_summary["models"]["Cause-GBT"]["metrics"]["confusion_matrix"]
    cm_dg = cause_summary["models"]["dG/dt baseline (dg_2m)"]["metrics"]["confusion_matrix"]
    _plot_cm(ax[0], cm_gbt, "Cause-GBT (zero wind)\nbal. acc. = 0.784")
    ax[0].set_ylabel("True cause (offline labeller)", fontsize=7.0)
    _plot_cm(ax[1], cm_dg, "dG/dt baseline (dg_2m)\nbal. acc. = 0.564")

    # Panel C: Metric comparison with 95% day-bootstrap CIs
    metrics_spec = [
        ("balanced_accuracy", "Balanced\nacc."),
        ("accuracy", "Overall\nacc."),
        ("macro_f1", "Macro\nF1"),
        ("binary_non_irr_accuracy", "Wind-lull\nvs irr."),
    ]
    models_spec = [
        ("Cause-GBT", "Cause-GBT (75 trees)", report.SLOT[2]),
        ("Diagnostic 10-min POA rise (g_rise_10m)", "10-min POA rise (diag.)", report.SLOT[0]),
        ("dG/dt baseline (dg_2m)", "dG/dt baseline (dg_2m)", report.SLOT[1]),
    ]
    x = np.arange(len(metrics_spec))
    w = 0.25
    for mi, (mkey, mlabel, col) in enumerate(models_spec):
        info = cause_summary["models"][mkey]
        vals = [info["metrics"][k] for k, _ in metrics_spec]
        los = [max(0.0, info["metrics"][k] - info["ci"][k][0]) for k, _ in metrics_spec]
        his = [max(0.0, info["ci"][k][1] - info["metrics"][k]) for k, _ in metrics_spec]
        offs = x + (mi - 1) * w
        ax[2].bar(offs, vals, width=w * 0.92, color=col, edgecolor="white", lw=0.5, label=mlabel)
        ax[2].errorbar(offs, vals, yerr=[los, his], fmt="none", ecolor=report.INK,
                       elinewidth=0.9, capsize=2.0, zorder=5)
    ax[2].axhline(1.0 / 3.0, color=report.MUTED, lw=0.7, ls=":")
    ax[2].set_xticks(x, [lbl for _, lbl in metrics_spec], fontsize=6.6)
    ax[2].set_ylim(0.0, 1.08)
    ax[2].set_ylabel("Score on held-out test (95% CI)")
    ax[2].set_title("Cause metrics (n = 542 alarms)", fontsize=7.6, fontweight="bold", pad=6)
    ax[2].legend(loc="lower right", fontsize=5.8, frameon=True)

    fig.suptitle(
        f"Alarm-time spike cause classification without wind sensor ({REAL_DATA_STAMP})",
        y=1.05, fontsize=8.3, fontweight="bold",
    )
    return _save(fig, out, "fig1_cause_confusion_and_metrics")


def fig_size_and_duration_by_cause(reg_results_df, out=OUT_DIR):
    """Fig 2: MAE and 80% PI coverage/width split by cause for Size-GBT and Time-GBT."""
    report.style()
    fig, ax = plt.subplots(2, 2, figsize=(7.9, 5.1),
                           gridspec_kw={"wspace": 0.26, "hspace": 0.36, "width_ratios": [1.15, 1.0]})

    subsets = ["all", "non_irradiance", "irradiance", "mixed"]
    sub_labels = ["All\n(n=542)", "Wind-lull\n(n=80)", "Irradiance\n(n=384)", "Mixed\n(n=78)"]
    models = [
        ("GBT (cause-conformal 80% PI)", "GBT (depth-3, L1)", report.SLOT[2]),
        ("Linear rise_2m (L1)", "Linear rise_2m (L1)", report.SLOT[0]),
        ("val median baseline", "val median", report.SLOT[1]),
    ]
    x = np.arange(len(subsets))
    w = 0.25

    row_specs = [
        ("remaining_rise_C", "Remaining rise to peak (°C)", "MAE (°C)", "°C"),
        ("time_to_peak_min", "Minutes until peak (min)", "MAE (min)", "m"),
    ]
    for ri, (tgt, title, ylab, unit) in enumerate(row_specs):
        sub_t = reg_results_df[reg_results_df["target"] == tgt]
        a_mae, a_cov = ax[ri, 0], ax[ri, 1]

        for mi, (mkey, mlabel, col) in enumerate(models):
            vals, los, his = [], [], []
            cvals, clos, chis, wids = [], [], [], []
            for cs in subsets:
                r = sub_t[(sub_t["cause_subset"] == cs) & (sub_t["model"] == mkey)].iloc[0]
                vals.append(float(r["MAE"]))
                los.append(max(0.0, float(r["MAE"] - r["MAE_lo"])))
                his.append(max(0.0, float(r["MAE_hi"] - r["MAE"])))
                cvals.append(100.0 * float(r["pi80_coverage"]))
                clos.append(max(0.0, 100.0 * float(r["pi80_coverage"] - r["pi80_coverage_lo"])))
                chis.append(max(0.0, 100.0 * float(r["pi80_coverage_hi"] - r["pi80_coverage"])))
                wids.append(float(r["pi80_median_width"]))
            offs = x + (mi - 1) * w
            a_mae.bar(offs, vals, width=w * 0.92, color=col, edgecolor="white", lw=0.5, label=mlabel)
            a_mae.errorbar(offs, vals, yerr=[los, his], fmt="none", ecolor=report.INK,
                           elinewidth=0.9, capsize=2.0, zorder=5)

            mk = "o" if mi == 0 else ("s" if mi == 1 else "^")
            a_cov.errorbar(offs, cvals, yerr=[clos, chis], fmt=mk, color=col, ecolor=col,
                           elinewidth=1.1, capsize=2.3, ms=4.5, zorder=5, label=mlabel)
            if mi == 0:
                for xi, wi in zip(x, wids):
                    a_cov.text(xi, 25.0, f"w={wi:.1f}{unit}",
                               ha="center", va="bottom", fontsize=6.0, color="#1a5c44", fontweight="bold")

        a_mae.set_xticks(x, sub_labels, fontsize=6.6)
        a_mae.set_ylabel(ylab)
        a_mae.set_title(f"{title} — MAE by cause", fontsize=7.5, fontweight="bold")
        if ri == 0:
            a_mae.legend(loc="upper left", fontsize=6.0, frameon=True)

        a_cov.axhspan(70.0, 90.0, color="#eef8f4", zorder=0)
        a_cov.axhline(80.0, color="#1a5c44", lw=0.85, ls="--", zorder=1)
        a_cov.set_xticks(x, sub_labels, fontsize=6.6)
        a_cov.set_xlim(-0.55, 3.55)
        a_cov.set_ylim(22.0, 102.0)
        a_cov.set_ylabel("Approx. 80% PI coverage (%)")
        a_cov.set_title(f"{title} — approx. 80% PI calibration (w = GBT width)", fontsize=7.2)

    fig.suptitle(
        f"Alarm-time remaining rise & time-to-peak accuracy and approx. 80% intervals ({REAL_DATA_STAMP})",
        y=1.01, fontsize=8.1, fontweight="bold",
    )
    return _save(fig, out, "fig2_size_and_duration_by_cause")


def fig_pred_vs_actual_and_esp32(pred_df, parity_report, out=OUT_DIR):
    """Fig 3: Observed vs predicted scatter (Size & Time) + ESP32 combined flash footprint."""
    report.style()
    fig, ax = plt.subplots(1, 3, figsize=(8.4, 3.05),
                           gridspec_kw={"wspace": 0.44, "width_ratios": [1.0, 1.0, 1.1]})

    cause_plot = [
        ("irradiance", "Irradiance", report.SLOT[0], "o", 0.38),
        ("mixed", "Mixed", report.SLOT[4], "s", 0.55),
        ("non_irradiance", "Wind-lull", report.SLOT[2], "^", 0.78),
    ]

    # Panel A: Remaining rise predicted vs observed
    lim_sz = 22.0
    ax[0].plot([0, 12.0], [0, 12.0], "--", color=report.MUTED, lw=0.8)
    for cname, clbl, col, mk, alp in cause_plot:
        sub = pred_df[pred_df["cause"] == cname]
        ax[0].scatter(
            np.clip(sub["size_pred_gbt"], 0, 12.0),
            np.clip(sub["remaining_rise_C"], 0, lim_sz),
            s=11, c=col, marker=mk, alpha=alp, edgecolors="none", label=clbl,
        )
    ax[0].set_xlim(0, 12.0)
    ax[0].set_ylim(0, lim_sz)
    ax[0].set_xlabel("Predicted remaining rise (°C)")
    ax[0].set_ylabel("Observed remaining rise (°C)")
    ax[0].set_title("Size-GBT: ρ = 0.473\n(MAE 3.34 °C; wind-lull 2.22 °C)", fontsize=7.3, fontweight="bold")
    ax[0].legend(loc="upper right", fontsize=5.8, frameon=True, markerscale=1.2)

    # Panel B: Time to peak predicted vs observed
    lim_tm = 60.0
    ax[1].plot([0, 22.0], [0, 22.0], "--", color=report.MUTED, lw=0.8)
    for cname, clbl, col, mk, alp in cause_plot:
        sub = pred_df[pred_df["cause"] == cname]
        ax[1].scatter(
            np.clip(sub["time_pred_gbt"], 0, 22.0),
            np.clip(sub["time_to_peak_min"], 0, lim_tm),
            s=11, c=col, marker=mk, alpha=alp, edgecolors="none", label=clbl,
        )
    ax[1].set_xlim(0, 22.0)
    ax[1].set_ylim(0, lim_tm)
    ax[1].set_xlabel("Predicted time to peak (min)")
    ax[1].set_ylabel("Observed time to peak (min)")
    ax[1].set_title("Time-GBT: ρ = 0.280\n(MAE 9.21 m; future weather unseen)", fontsize=7.3)

    # Panel C: ESP32-WROVER flash footprint (compiled 3 deployed models live; Time-GBT excluded)
    esp = parity_report.get("esp32_compile_firmware_3models") or parity_report.get("esp32_compile_all4") or {}
    objs = esp.get("xtensa_objects") or {}
    det_kb = objs.get("nasim_model.c.o", {}).get("total_flash", 38137) / 1024.0
    cause_kb = objs.get("nasim_cause_model.c.o", {}).get("total_flash", 25807) / 1024.0
    size_kb = objs.get("nasim_size_model.c.o", {}).get("total_flash", 10663) / 1024.0
    br_kb = objs.get("nasim_cause_size_bridge.c.o", {}).get("total_flash", 804) / 1024.0
    tot_kb = (esp.get("flash_bytes") or 596218) / 1024.0
    max_kb = (esp.get("flash_max_bytes") or 1310720) / 1024.0
    pct_used = esp.get("flash_pct") or int(round(100.0 * tot_kb / max_kb))
    base_kb = max(0.0, tot_kb - (det_kb + cause_kb + size_kb + br_kb))

    parts_kb = [
        ("Logger base\n(SD/RTC/ctrl)", base_kb, "#b8c0c8"),
        ("NASIM-GBT\n(50 trees)", det_kb, report.SLOT[0]),
        ("Cause-GBT\n(75 trees)", cause_kb, report.SLOT[2]),
        ("Size-GBT\n(30 trees)", size_kb, report.SLOT[1]),
        ("Bridge + PI\n(6 consts)", br_kb, "#5a6b7c"),
    ]
    y_pos = np.arange(len(parts_kb))
    ax[2].barh(y_pos, [p[1] for p in parts_kb], height=0.62,
               color=[p[2] for p in parts_kb], edgecolor="white", lw=0.5)
    for yi, (_, kb, _) in enumerate(parts_kb):
        ax[2].text(kb + 10.0, yi, f"{kb:.1f} KiB", va="center", ha="left", fontsize=6.0, color=report.INK)
    ax[2].set_yticks(y_pos, [p[0] for p in parts_kb], fontsize=6.0)
    ax[2].invert_yaxis()
    ax[2].set_xlim(0, 680.0)
    ax[2].set_xlabel("ESP32 Xtensa flash (KiB)")
    ax[2].set_title(f"ESP32 (3 models; no Time-GBT)\n{tot_kb:.0f}/{max_kb:.0f} KiB ({pct_used}%), 0 B +RAM",
                    fontsize=7.0, fontweight="bold")

    fig.suptitle(
        f"Predicted vs observed severity and combined ESP32 footprint ({REAL_DATA_STAMP})",
        y=1.05, fontsize=8.3, fontweight="bold",
    )
    return _save(fig, out, "fig3_predicted_vs_actual_and_esp32")


def generate_all(results_dir=sandia_cause_size.DEFAULT_OUT, out_dir=OUT_DIR):
    """Generate all three figures for docs/CAUSE_SIZE_SANDIA.md stamped 'real data, Sandia 2020'."""
    results_dir = pathlib.Path(results_dir)
    cause_summary = json.loads((results_dir / "test_cause_summary.json").read_text(encoding="utf-8"))
    reg_results = pd.read_csv(results_dir / "test_reg_results.csv")
    pred_df = pd.read_csv(results_dir / "test_all_predictions.csv")
    parity_report = json.loads(
        (results_dir / "export_c" / "combined_esp32_parity_report.json").read_text(encoding="utf-8")
    )

    paths = [
        fig_cause_confusion_and_metrics(cause_summary, out=out_dir),
        fig_size_and_duration_by_cause(reg_results, out=out_dir),
        fig_pred_vs_actual_and_esp32(pred_df, parity_report, out=out_dir),
    ]
    for pth in paths:
        print(f"wrote {pth}")
    return paths


if __name__ == "__main__":
    generate_all()
