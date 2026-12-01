"""Figures for the Sandia PSEL 2020 external transfer report (docs/TRANSFER_SANDIA.md).

Every figure is stamped with `REAL_DATA_STAMP = "real data, Sandia 2020"`.
Follows the repository's charting conventions (`analysis/report.py`):
  * fixed colorblind-safe categorical palette + distinct line styles / markers / hatches
  * one y-scale per panel (no twin axes)
  * 300 dpi PNG output in `docs/transfer_sandia/`
"""
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import report, sandia_ingest, sandia_spikes, sandia_transfer  # noqa: E402
from data.schema import BACK_SENSORS  # noqa: E402

REAL_DATA_STAMP = "real data, Sandia 2020"
OUT_DIR = pathlib.Path("docs/transfer_sandia")

DET_ORDER = [
    sandia_transfer.THR_TUNED,
    sandia_transfer.CUSUM_NAME,
    sandia_transfer.SLOPE_NAME,
    sandia_transfer.DG_DT_NAME,
    sandia_transfer.NASIM_NAME,
]
DET_STYLE = {
    sandia_transfer.THR_TUNED: (report.SLOT[0], "-", "s"),
    sandia_transfer.CUSUM_NAME: (report.SLOT[1], "--", "^"),
    sandia_transfer.SLOPE_NAME: (report.SLOT[5], ":", "P"),
    sandia_transfer.DG_DT_NAME: (report.SLOT[4], ":", "v"),
    sandia_transfer.NASIM_NAME: (report.SLOT[2], "-.", "o"),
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


def fig_monthly_spikes_and_wind(monthly_df, events_df, out=OUT_DIR):
    """Fig 1: Monthly natural spike rates by cause (Feb-Dec 2020) and wind-drop distribution."""
    report.style()
    m = monthly_df[monthly_df["month"] != "ALL"].copy()
    months_all = [f"2020-{k:02d}" for k in range(1, 13)]
    labels = ["Jan*\n(excl.)", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    m_idx = m.set_index("month")

    irr = np.array([m_idx.at[k, "irr_per_day"] if k in m_idx.index else 0.0 for k in months_all])
    non = np.array([m_idx.at[k, "non_irr_per_day"] if k in m_idx.index else 0.0 for k in months_all])
    mix = np.array([m_idx.at[k, "mixed_per_day"] if k in m_idx.index else 0.0 for k in months_all])

    fig, ax = plt.subplots(1, 2, figsize=(7.4, 2.9), gridspec_kw={"wspace": 0.28, "width_ratios": [1.35, 1.0]})
    x = np.arange(12)
    c_irr, h_irr, l_irr = report.CAUSE_STYLE["irradiance"]
    c_non, h_non, l_non = report.CAUSE_STYLE["non_irradiance"]
    c_mix, h_mix, l_mix = report.CAUSE_STYLE["mixed"]

    ax[0].bar(x, irr, width=0.72, color=c_irr, hatch=h_irr, edgecolor="white", lw=0.6, label=l_irr)
    ax[0].bar(x, non, width=0.72, bottom=irr, color=c_non, hatch=h_non, edgecolor="white", lw=0.6, label=l_non)
    ax[0].bar(x, mix, width=0.72, bottom=irr + non, color=c_mix, hatch=h_mix, edgecolor="white", lw=0.6, label=l_mix)
    ax[0].axvspan(-0.42, 0.42, color="#e6e4df", alpha=0.8, zorder=0)
    ax[0].text(0, 4.5, "Excluded: inv. off 15 Jan, gap 20–30 Jan", ha="center", va="center",
               rotation=90, fontsize=6.0, color=report.MUTED)
    ax[0].set_xticks(x, labels, fontsize=6.5)
    ax[0].set_ylabel("Valid natural spikes / 12-h day")
    ax[0].set_ylim(0, 9.2)
    ax[0].set_title(f"Monthly spike rate by cause ({REAL_DATA_STAMP})", fontsize=7.8, pad=6)
    ax[0].legend(loc="upper right", fontsize=6.5)

    # Panel B: Wind speed change (during spike minus 10-min pre-onset mean) by cause
    sp = events_df[(events_df["class"] == "spike") & events_df["valid"]]
    causes = ["irradiance", "non_irradiance", "mixed"]
    c_labels = [
        f"irradiance\n(n={int((sp['cause']=='irradiance').sum())})",
        f"non-irradiance\n(n={int((sp['cause']=='non_irradiance').sum())})",
        f"mixed\n(n={int((sp['cause']=='mixed').sum())})",
    ]
    data = [sp.loc[sp["cause"] == c, "d_wind"].dropna().to_numpy() for c in causes]
    bp = ax[1].boxplot(
        data, positions=[0, 1, 2], widths=0.52, patch_artist=True, showfliers=False,
        medianprops=dict(color=report.INK, lw=1.3),
        whiskerprops=dict(color=report.MUTED, lw=0.8),
        capprops=dict(color=report.MUTED, lw=0.8),
    )
    for patch, c in zip(bp["boxes"], causes):
        col, hatch, _ = report.CAUSE_STYLE[c]
        patch.set_facecolor(col)
        patch.set_alpha(0.55)
        patch.set_edgecolor(col)
        patch.set_hatch(hatch)
    ax[1].axhline(0.0, color=report.INK, lw=0.7, ls="--")
    for idx_c, arr in enumerate(data):
        if len(arr):
            med = float(np.median(arr))
            pct_neg = 100.0 * float((arr < 0).mean())
            ax[1].text(idx_c, 1.35, f"med {med:+.2f}\n({pct_neg:.0f}% < 0)",
                       ha="center", va="top", fontsize=6.0, color=report.INK)
    ax[1].set_xticks([0, 1, 2], c_labels, fontsize=6.5)
    ax[1].set_ylabel("Wind change $\\Delta v = \\bar{v}_{\\mathrm{ev}} - \\bar{v}_{\\mathrm{pre}}$ (m/s)")
    ax[1].set_ylim(-2.4, 1.55)
    ax[1].set_title(f"Wind drop during spikes ({REAL_DATA_STAMP})", fontsize=7.8, pad=6)
    return _save(fig, out, "fig1_monthly_spikes_and_wind")


def fig_example_day(frame, events_df, alarms_dict, date="2020-09-11", out=OUT_DIR):
    """Fig 2: Real Sandia 2020 test day showing both irradiance and wind-lull spikes + alarms."""
    report.style()
    m = (frame["date"] == date).to_numpy()
    d = frame.loc[m]
    t = d["t_local"]
    ev = events_df[(events_df["date_local"] == date) & (events_df["class"] == "spike") & events_df["valid"]]

    fig, ax = plt.subplots(
        4, 1, figsize=(7.4, 5.1), sharex=True,
        gridspec_kw={"height_ratios": [2.4, 1.6, 1.4, 1.5], "hspace": 0.14},
    )
    seen = set()
    for _, e in ev.iterrows():
        col, hatch, text = report.CAUSE_STYLE[e["cause"]]
        for k_ax in range(3):
            ax[k_ax].axvspan(
                pd.Timestamp(e["start"]), pd.Timestamp(e["end"]),
                facecolor=col, alpha=0.16, hatch=hatch, edgecolor=col, linewidth=0,
                label=None if (e["cause"] in seen or k_ax > 0) else f"spike ({text})",
            )
        seen.add(e["cause"])

    ax[0].plot(t, d[BACK_SENSORS].mean(axis=1), color=report.INK, lw=0.95, label="module (4-RTD mean)")
    ax[0].plot(t, d["T_ambient"], color=report.MUTED, lw=0.8, ls=":", label="ambient air")
    ax[0].set_ylabel("Temp. (°C)")
    ax[0].set_title(f"Held-out test day {date} ({REAL_DATA_STAMP})", fontsize=8.0, pad=18)
    ax[0].legend(loc="lower center", bbox_to_anchor=(0.5, 1.01), ncols=4, fontsize=6.5)

    ax[1].plot(t, d["irradiance"], color=report.INK, lw=0.85)
    ax[1].set_ylabel("POA (W/m²)")

    ax[2].plot(t, d["wind"], color="#1f6f8b", lw=0.85)
    ax[2].set_ylabel("Wind 10 m (m/s)")

    det_labels = list(alarms_dict.keys())
    for k, name in enumerate(det_labels):
        col = DET_STYLE.get(name, (report.INK, "-", "o"))[0]
        marker = DET_STYLE.get(name, (report.INK, "-", "o"))[2]
        hits = t[alarms_dict[name][m]]
        ax[3].plot(hits, np.full(len(hits), k), marker, color=col, ms=4.8, ls="none",
                   markeredgecolor="white", markeredgewidth=0.4)
    ax[3].set_yticks(range(len(det_labels)), det_labels, fontsize=6.5)
    ax[3].set_ylim(-0.6, len(det_labels) - 0.4)
    ax[3].grid(axis="y", visible=False)
    ax[3].set_xlabel(f"Local standard time MST, {date} ({REAL_DATA_STAMP})")
    ax[3].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    return _save(fig, out, "fig2_example_day")


def _pareto(curves, det, fa_col, y_col, rec_col=None, min_rec=None):
    c = curves[curves["detector"] == det].copy()
    if rec_col is not None and min_rec is not None:
        c = c[c[rec_col] >= min_rec]
    c = c.dropna(subset=[fa_col, y_col]).sort_values([fa_col, y_col], ascending=[True, False])
    keep, best = [], None
    for idx, val in zip(c.index, c[y_col]):
        if best is None or val > best:
            keep.append(idx)
            best = val
    return c.loc[keep]


def fig_matched_far_by_cause(curves_df, x_max=2.5, out=OUT_DIR):
    """Fig 3: Test-split Recall and Median Lead Time vs False Alarms/day, split by cause."""
    report.style()
    panels = [
        ("All spikes (n = 591)", "test_recall", "test_lead_median_min"),
        ("Irradiance-driven (n = 395)", "test_recall_irradiance", "test_lead_median_min_irradiance"),
        ("Non-irradiance / wind-lull (n = 103)", "test_recall_non_irradiance", "test_lead_median_min_non_irradiance"),
    ]
    fig, ax = plt.subplots(2, 3, figsize=(7.6, 4.4), sharex=True,
                           gridspec_kw={"wspace": 0.24, "hspace": 0.22})

    for col_i, (title, rec_col, lead_col) in enumerate(panels):
        # Row 0: Highest recall vs FA/day
        a_rec = ax[0, col_i]
        a_rec.axvline(0.2, color="#999999", lw=0.7, ls=":")
        a_rec.axvline(0.5, color="#bbbbbb", lw=0.6, ls="--")
        a_rec.axhline(0.9, color="#b03a10", lw=0.7, ls=":")
        for det in DET_ORDER:
            colour, ls, marker = DET_STYLE[det]
            p = _pareto(curves_df, det, "test_FA_per_day", rec_col)
            p = p[p["test_FA_per_day"] <= x_max]
            if not len(p):
                a_rec.plot([], [], color=colour, ls=ls, marker=marker, ms=3.0, label=det)
                continue
            xs = p["test_FA_per_day"].to_numpy()
            ys = p[rec_col].to_numpy()
            a_rec.plot(np.append(xs, x_max), np.append(ys, ys[-1]), color=colour, ls=ls,
                       drawstyle="steps-post", label=det)
            a_rec.plot(xs, ys, marker, color=colour, ms=3.0, ls="none")
        a_rec.set_title(title, fontsize=7.5)
        a_rec.set_ylim(0.0, 1.04)
        a_rec.set_xlim(-0.05, x_max)
        if col_i == 0:
            a_rec.set_ylabel("Highest recall (test)")
            a_rec.text(0.22, 0.06, "0.2", fontsize=6.0, color=report.MUTED)
            a_rec.text(0.52, 0.06, "0.5", fontsize=6.0, color=report.MUTED)

        # Row 1: Best median lead time vs FA/day (solid: recall >= 0.90; dashed faint: recall >= 0.70)
        a_lead = ax[1, col_i]
        a_lead.axvline(0.2, color="#999999", lw=0.7, ls=":")
        a_lead.axvline(0.5, color="#bbbbbb", lw=0.6, ls="--")
        a_lead.axhline(0.0, color=report.INK, lw=0.6, ls="-")
        for det in DET_ORDER:
            colour, ls, marker = DET_STYLE[det]
            # Dashed reference curve at recall >= 0.70
            p70 = _pareto(curves_df, det, "test_FA_per_day", lead_col, rec_col=rec_col, min_rec=0.70)
            p70 = p70[p70["test_FA_per_day"] <= x_max]
            if len(p70):
                xs = p70["test_FA_per_day"].to_numpy()
                ys = p70[lead_col].to_numpy()
                a_lead.plot(np.append(xs, x_max), np.append(ys, ys[-1]), color=colour, ls=":",
                            alpha=0.45, lw=1.0, drawstyle="steps-post")
                a_lead.plot(xs, ys, marker, color=colour, ms=3.2, markerfacecolor="none",
                            markeredgewidth=0.7, alpha=0.65, ls="none")
            # Primary curve at recall >= 0.90
            p90 = _pareto(curves_df, det, "test_FA_per_day", lead_col, rec_col=rec_col, min_rec=0.90)
            p90 = p90[p90["test_FA_per_day"] <= x_max]
            if len(p90):
                xs = p90["test_FA_per_day"].to_numpy()
                ys = p90[lead_col].to_numpy()
                a_lead.plot(np.append(xs, x_max), np.append(ys, ys[-1]), color=colour, ls=ls,
                            lw=1.35, drawstyle="steps-post")
                a_lead.plot(xs, ys, marker, color=colour, ms=3.6, ls="none")
        a_lead.set_ylim(-1.6, 3.6)
        a_lead.set_xlabel("False alarms / 12-h day (test)")
        if col_i == 0:
            a_lead.set_ylabel("Median lead before 3 °C (min)\nsolid: rec≥0.90; open: rec≥0.70")

    handles, labels = ax[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.03),
               ncols=5, fontsize=6.8, columnspacing=1.0, handlelength=2.2)
    fig.suptitle(f"Matched false-alarm comparison without retraining ({REAL_DATA_STAMP})",
                 y=1.08, fontsize=8.4, fontweight="bold")
    return _save(fig, out, "fig3_matched_far_by_cause")


def fig_feature_shift(shift_df, out=OUT_DIR):
    """Fig 4: Domain shift of frozen NASIM features (synthetic 10-s Makkah vs real 1-min Sandia)."""
    report.style()
    key_feats = [
        ("rise_2m", "rise_2m (°C)", (-1.0, 2.2)),
        ("rise_10m", "rise_10m (°C)", (-2.6, 4.0)),
        ("kc", "clear-sky index kc", (0.0, 1.45)),
        ("cos_zenith", "cos(zenith)", (0.0, 1.0)),
        ("excess_per_g", "excess_per_g (°C/(kW/m²))", (-48.0, 38.0)),
        ("cusum_d", "thermal residual d (°C)", (-2.4, 2.3)),
        ("cusum_S", "hybrid cusum_S (°C·10s)", (0.0, 1200.0)),
    ]
    s_idx = shift_df.set_index("feature")
    fig, axes = plt.subplots(2, 4, figsize=(7.6, 3.4), gridspec_kw={"wspace": 0.34, "hspace": 0.45})
    axes_flat = axes.ravel()
    y_pos = [0, 1]
    for k, (feat, title, xlim) in enumerate(key_feats):
        a = axes_flat[k]
        row = s_idx.loc[feat]
        # Synthetic Makkah (p10..p90 bar + p50 dot)
        a.plot([row["synth_p10"], row["synth_p90"]], [1, 1], color=report.SLOT[0], lw=3.0, solid_capstyle="round")
        a.plot(row["synth_p50"], 1, "o", color="white", markeredgecolor=report.SLOT[0], ms=5.0, mew=1.4)
        # Real Sandia all valid rows (p10..p90 bar + p50 dot)
        a.plot([row["sandia_all_p10"], row["sandia_all_p90"]], [0, 0], color=report.SLOT[1], lw=3.0, solid_capstyle="round")
        a.plot(row["sandia_all_p50"], 0, "s", color="white", markeredgecolor=report.SLOT[1], ms=5.0, mew=1.4)
        # Real Sandia spike-onset median diamond
        if np.isfinite(row["sandia_spike_p50"]):
            a.plot(row["sandia_spike_p50"], 0, "D", color="#1a5c44", ms=4.2, zorder=5)
        if k % 4 == 0:
            a.set_yticks(y_pos, ["Sandia\n2020", "Synth.\nMakkah"], fontsize=6.5)
        else:
            a.set_yticks(y_pos, ["", ""])
        a.set_ylim(-0.55, 1.55)
        a.set_xlim(*xlim)
        a.set_title(title, fontsize=7.2, pad=3)

    # Legend in 8th subplot slot
    leg_ax = axes_flat[7]
    leg_ax.axis("off")
    leg_ax.plot([], [], color=report.SLOT[0], lw=3.0, marker="o", mfc="white", mec=report.SLOT[0], ms=5,
                label="Synth. 10-s Makkah\n(p10–p90, median)")
    leg_ax.plot([], [], color=report.SLOT[1], lw=3.0, marker="s", mfc="white", mec=report.SLOT[1], ms=5,
                label="Real 1-min Sandia 2020\n(p10–p90, median)")
    leg_ax.plot([], [], ls="none", marker="D", color="#1a5c44", ms=4.5,
                label="Sandia spike-onset\nmedian (first 10 min)")
    leg_ax.legend(loc="center", fontsize=6.5, frameon=False)

    fig.suptitle(f"NASIM feature distribution shift: synthetic training vs {REAL_DATA_STAMP}",
                 y=1.01, fontsize=8.2, fontweight="bold")
    return _save(fig, out, "fig4_feature_shift")


def generate_all(nc_path=sandia_ingest.DEFAULT_NC_PATH,
                 results_dir="out/transfer_sandia", out_dir=OUT_DIR):
    """Generate all four Sandia 2020 figures stamped with 'real data, Sandia 2020'."""
    results_dir = pathlib.Path(results_dir)
    monthly = pd.read_csv(results_dir / "monthly_spike_rates.csv")
    events_df = pd.read_csv(results_dir / "sandia_events.csv")
    curves_df = pd.read_csv(results_dir / "curves.csv")
    shift_df = pd.read_csv(results_dir / "feature_shift.csv")

    df = sandia_ingest.read_sandia(nc_path, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    X, t_f = sandia_transfer.build_features_1min(frame, site=df.attrs["site"])
    seg = frame["segment"].to_numpy()
    p = sandia_transfer.FrozenCModel().predict_proba(X)

    # Best-F1 / nominal alarms for the example day plot
    alarms_ex = {
        sandia_transfer.THR_TUNED: sandia_transfer.alarm_rule_1min(X[:, 2], 2.8, seg),
        sandia_transfer.CUSUM_NAME: sandia_transfer.cusum_inc_alarms_1min(t_f, seg, 0.18, 1.5),
        sandia_transfer.SLOPE_NAME: sandia_transfer.short_slope_alarms_1min(t_f, seg, 1.1),
        sandia_transfer.DG_DT_NAME: sandia_transfer.dg_dt_alarms_1min(
            frame["irradiance"].to_numpy(dtype=float), seg, 150.0),
        sandia_transfer.NASIM_NAME: sandia_transfer.alarm_rule_1min(p, 0.98, seg, persist=1),
    }

    paths = [
        fig_monthly_spikes_and_wind(monthly, events_df, out=out_dir),
        fig_example_day(frame, events_df, alarms_ex, date="2020-09-11", out=out_dir),
        fig_matched_far_by_cause(curves_df, x_max=2.5, out=out_dir),
        fig_feature_shift(shift_df, out=out_dir),
    ]
    for pth in paths:
        print(f"wrote {pth}")
    return paths


if __name__ == "__main__":
    generate_all()
