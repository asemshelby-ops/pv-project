"""Figures for the real-data Sandia training report (docs/REAL_TRAIN_SANDIA.md).

Every figure is stamped with `REAL_DATA_STAMP = "real data, Sandia 2020"`.
Follows the repository's charting conventions (`analysis/report.py`):
  * fixed colorblind-safe categorical palette + distinct line styles / markers
  * one y-scale per panel (no twin axes)
  * non-irradiance (wind-lull) spikes highlighted first
  * 300 dpi PNG output in `docs/real_train_sandia/`
"""
import json
import pathlib

import lightgbm as lgb
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from analysis import (  # noqa: E402
    report,
    sandia_figures,
    sandia_ingest,
    sandia_real_train,
    sandia_spikes,
    sandia_transfer,
)
from data.schema import BACK_SENSORS  # noqa: E402

REAL_DATA_STAMP = sandia_figures.REAL_DATA_STAMP  # "real data, Sandia 2020"
OUT_DIR = pathlib.Path("docs/real_train_sandia")
ZERO_SHOT_NAME = "NASIM-GBT (zero-shot synthetic)"

DET_ORDER = [
    sandia_transfer.NASIM_NAME,
    sandia_transfer.CUSUM_NAME,
    sandia_transfer.THR_TUNED,
    sandia_transfer.SLOPE_NAME,
    sandia_transfer.DG_DT_NAME,
    ZERO_SHOT_NAME,
]
DET_STYLE = {
    sandia_transfer.NASIM_NAME: (report.SLOT[2], "-", "o", "NASIM-GBT (real-trained)"),
    sandia_transfer.CUSUM_NAME: (report.SLOT[1], "--", "^", "CUSUM"),
    sandia_transfer.THR_TUNED: (report.SLOT[0], "-.", "s", "Threshold (tuned)"),
    sandia_transfer.SLOPE_NAME: (report.SLOT[5], ":", "P", "Short-window slope"),
    sandia_transfer.DG_DT_NAME: (report.SLOT[4], ":", "v", "Irradiance step (dG/dt)"),
    ZERO_SHOT_NAME: ("#8b8b8b", ":", "x", "NASIM-GBT (zero-shot synth.)"),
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


def fig_recall_at_matched_far_by_cause(curves_df, overall_df=None, x_max=1.1, out=OUT_DIR):
    """Fig 1: Test-split Recall and Lead Time vs FA/day, non-irradiance (wind-lull) FIRST."""
    report.style()
    panels = [
        ("Non-irradiance / wind-lull (n = 103)", "test_recall_non_irradiance",
         "test_lead_median_min_non_irradiance"),
        ("Irradiance-driven (n = 395)", "test_recall_irradiance",
         "test_lead_median_min_irradiance"),
        ("All valid spikes (n = 591)", "test_recall", "test_lead_median_min"),
    ]
    fig, ax = plt.subplots(2, 3, figsize=(7.8, 4.6), sharex=True,
                           gridspec_kw={"wspace": 0.24, "hspace": 0.24})

    for col_i, (title, rec_col, lead_col) in enumerate(panels):
        a_rec = ax[0, col_i]
        a_rec.axvline(0.2, color="#888888", lw=0.75, ls=":")
        a_rec.axvline(0.5, color="#aaaaaa", lw=0.65, ls="--")
        a_rec.axhline(0.9, color="#b03a10", lw=0.65, ls=":")
        for det in DET_ORDER:
            colour, ls, marker, label = DET_STYLE[det]
            p = _pareto(curves_df, det, "test_FA_per_day", rec_col)
            p = p[p["test_FA_per_day"] <= x_max]
            if not len(p):
                a_rec.plot([], [], color=colour, ls=ls, marker=marker, ms=3.0, label=label)
                continue
            xs = p["test_FA_per_day"].to_numpy()
            ys = p[rec_col].to_numpy()
            lw = 1.65 if det == sandia_transfer.NASIM_NAME else (1.3 if det == sandia_transfer.CUSUM_NAME else 1.05)
            alpha = 0.85 if det == ZERO_SHOT_NAME else 1.0
            a_rec.plot(np.append(xs, x_max), np.append(ys, ys[-1]), color=colour, ls=ls,
                       lw=lw, alpha=alpha, drawstyle="steps-post", label=label)
            a_rec.plot(xs, ys, marker, color=colour, ms=3.0, alpha=alpha, ls="none")

        # Mark frozen val <= 0.20 FA/day operating points for NASIM-GBT and CUSUM
        if overall_df is not None and len(overall_df):
            sub02 = overall_df[np.isclose(overall_df["budget_FA_per_day"], 0.2)]
            for det_hl in (sandia_transfer.NASIM_NAME, sandia_transfer.CUSUM_NAME):
                r_hl = sub02[sub02["detector"] == det_hl]
                if not r_hl.empty and np.isfinite(r_hl.iloc[0]["test_FA_per_day"]):
                    col_hl, _, mk_hl, _ = DET_STYLE[det_hl]
                    a_rec.plot(
                        r_hl.iloc[0]["test_FA_per_day"], r_hl.iloc[0][rec_col],
                        marker=mk_hl, ms=6.2, color=col_hl, markeredgecolor="black",
                        markeredgewidth=0.9, zorder=8, ls="none",
                    )

        a_rec.set_title(title, fontsize=7.5, fontweight="bold" if col_i == 0 else "normal")
        a_rec.set_ylim(0.0, 1.04)
        a_rec.set_xlim(-0.03, x_max)
        if col_i == 0:
            a_rec.set_ylabel("Highest recall (test)")
            a_rec.text(0.21, 0.05, "0.2", fontsize=6.0, color=report.MUTED)
            a_rec.text(0.51, 0.05, "0.5", fontsize=6.0, color=report.MUTED)

        # Bottom row: median lead time vs FA/day (solid: rec >= 0.90; open/dotted: rec >= 0.70)
        a_lead = ax[1, col_i]
        a_lead.axvline(0.2, color="#888888", lw=0.75, ls=":")
        a_lead.axvline(0.5, color="#aaaaaa", lw=0.65, ls="--")
        a_lead.axhline(0.0, color=report.INK, lw=0.6, ls="-")
        for det in DET_ORDER:
            colour, ls, marker, _ = DET_STYLE[det]
            p70 = _pareto(curves_df, det, "test_FA_per_day", lead_col, rec_col=rec_col, min_rec=0.70)
            p70 = p70[p70["test_FA_per_day"] <= x_max]
            if len(p70):
                xs = p70["test_FA_per_day"].to_numpy()
                ys = p70[lead_col].to_numpy()
                a_lead.plot(np.append(xs, x_max), np.append(ys, ys[-1]), color=colour, ls=":",
                            alpha=0.45, lw=0.95, drawstyle="steps-post")
                a_lead.plot(xs, ys, marker, color=colour, ms=3.0, markerfacecolor="none",
                            markeredgewidth=0.7, alpha=0.65, ls="none")
            p90 = _pareto(curves_df, det, "test_FA_per_day", lead_col, rec_col=rec_col, min_rec=0.90)
            p90 = p90[p90["test_FA_per_day"] <= x_max]
            if len(p90):
                xs = p90["test_FA_per_day"].to_numpy()
                ys = p90[lead_col].to_numpy()
                lw = 1.5 if det == sandia_transfer.NASIM_NAME else 1.2
                a_lead.plot(np.append(xs, x_max), np.append(ys, ys[-1]), color=colour, ls=ls,
                            lw=lw, drawstyle="steps-post")
                a_lead.plot(xs, ys, marker, color=colour, ms=3.4, ls="none")
        a_lead.set_ylim(-1.6, 3.3)
        a_lead.set_xlabel("False alarms / 12-h day (test)")
        if col_i == 0:
            a_lead.set_ylabel("Median lead before 3 °C (min)\nsolid: rec≥0.90; open: rec≥0.70")

    handles, labels = ax[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.04),
               ncols=3, fontsize=6.6, columnspacing=1.1, handlelength=2.2)
    fig.suptitle(
        f"Real-trained NASIM-GBT vs equally tuned baselines on held-out test split ({REAL_DATA_STAMP})",
        y=1.10, fontsize=8.3, fontweight="bold",
    )
    return _save(fig, out, "fig1_recall_at_matched_far_by_cause")


def fig_paired_diff_vs_cusum(paired_df, out=OUT_DIR):
    """Fig 2: Paired day-bootstrap differences (NASIM-GBT minus CUSUM, 95% CI) across budgets."""
    report.style()
    sub = paired_df[
        (paired_df["selector"] == "overall")
        & (paired_df["detector"] == sandia_transfer.NASIM_NAME)
    ].sort_values("budget_FA_per_day").reset_index(drop=True)

    budgets = sub["budget_FA_per_day"].to_numpy(dtype=float)
    y_idx = np.arange(len(budgets))
    y_labels = [f"{b:g} FA/d" + ("*" if np.isclose(b, 0.2) else "") for b in budgets]

    fig, ax = plt.subplots(1, 3, figsize=(7.8, 3.15), sharey=True,
                           gridspec_kw={"wspace": 0.16, "width_ratios": [1.15, 1.15, 0.95]})

    for a in ax:
        a.axvline(0.0, color=report.INK, lw=0.85, ls="--", zorder=1)
        prim_i = np.flatnonzero(np.isclose(budgets, 0.2))
        if len(prim_i):
            a.axhspan(prim_i[0] - 0.42, prim_i[0] + 0.42, color="#eef8f4", zorder=0)

    # Panel A: Non-irradiance (wind-lull) recall difference (FIRST & highlighted)
    d_non = 100.0 * sub["diff_recall_non_irradiance"].to_numpy()
    lo_non = 100.0 * sub["diff_recall_non_irradiance_lo"].to_numpy()
    hi_non = 100.0 * sub["diff_recall_non_irradiance_hi"].to_numpy()
    ax[0].errorbar(
        d_non, y_idx, xerr=[np.maximum(0.0, d_non - lo_non), np.maximum(0.0, hi_non - d_non)],
        fmt="o", color=report.SLOT[2], ecolor=report.SLOT[2], elinewidth=1.4,
        capsize=3.0, ms=5.0, zorder=4,
    )
    for yi, dv, hiv in zip(y_idx, d_non, hi_non):
        ax[0].text(hiv + 1.8, yi, f"{dv:+.1f} pp", va="center", ha="left",
                   fontsize=6.3, color=report.INK, fontweight="bold" if np.isclose(budgets[yi], 0.2) else "normal")
    ax[0].set_xlim(-18, 72)
    ax[0].set_yticks(y_idx, y_labels, fontsize=7.0)
    ax[0].invert_yaxis()
    ax[0].set_xlabel("Δ Recall, NASIM − CUSUM (pp)")
    ax[0].set_title("Non-irradiance / wind-lull\n(n = 103, primary cause)", fontsize=7.4, fontweight="bold")

    # Panel B: All spikes & Irradiance recall difference
    for offset, col_p, label, color, mk in (
        (-0.14, "recall", "All spikes (n = 591)", report.SLOT[0], "s"),
        (+0.14, "recall_irradiance", "Irradiance (n = 395)", report.SLOT[1], "^"),
    ):
        dv = 100.0 * sub[f"diff_{col_p}"].to_numpy()
        lov = 100.0 * sub[f"diff_{col_p}_lo"].to_numpy()
        hiv = 100.0 * sub[f"diff_{col_p}_hi"].to_numpy()
        ax[1].errorbar(
            dv, y_idx + offset, xerr=[np.maximum(0.0, dv - lov), np.maximum(0.0, hiv - dv)],
            fmt=mk, color=color, ecolor=color, elinewidth=1.2, capsize=2.5, ms=4.4,
            label=label, zorder=4,
        )
    ax[1].set_xlim(-10, 42)
    ax[1].set_xlabel("Δ Recall, NASIM − CUSUM (pp)")
    ax[1].set_title("All spikes & irradiance\n(paired 95% day-bootstrap CI)", fontsize=7.4)
    ax[1].legend(loc="lower right", fontsize=6.1, frameon=True)

    # Panel C: Paired FA/day difference (showing recall gain does NOT inflate FA)
    d_fa = sub["diff_FA_per_day"].to_numpy()
    lo_fa = sub["diff_FA_per_day_lo"].to_numpy()
    hi_fa = sub["diff_FA_per_day_hi"].to_numpy()
    ax[2].errorbar(
        d_fa, y_idx, xerr=[np.maximum(0.0, d_fa - lo_fa), np.maximum(0.0, hi_fa - d_fa)],
        fmt="D", color="#3b4c5e", ecolor="#3b4c5e", elinewidth=1.3, capsize=2.8, ms=4.5, zorder=4,
    )
    ax[2].set_xlim(-0.28, 0.14)
    ax[2].set_xlabel("Δ FA/day, NASIM − CUSUM")
    ax[2].set_title("False-alarm rate diff.\n(< 0 = fewer FAs for NASIM)", fontsize=7.4)

    fig.suptitle(
        f"Paired day-bootstrap comparison: real-trained NASIM-GBT minus CUSUM ({REAL_DATA_STAMP})",
        y=1.04, fontsize=8.2, fontweight="bold",
    )
    return _save(fig, out, "fig2_paired_diff_vs_cusum")


def fig_feature_importance(feat_imp_list, out=OUT_DIR):
    """Fig 3: Feature gain importance & split counts of the val-trained 50-tree NASIM-GBT."""
    report.style()
    df = pd.DataFrame(feat_imp_list).sort_values("gain", ascending=True).reset_index(drop=True)
    total_gain = float(df["gain"].sum()) or 1.0
    df["pct"] = 100.0 * df["gain"] / total_gain

    fig, ax = plt.subplots(1, 1, figsize=(6.2, 3.1))
    colors = [
        "#b55d4c" if f in ("cusum_d", "cusum_S") else report.SLOT[2]
        for f in df["feature"]
    ]
    y = np.arange(len(df))
    ax.barh(y, df["pct"], height=0.68, color=colors, edgecolor="white", lw=0.6)
    for yi, pct, sp in zip(y, df["pct"], df["splits"]):
        ax.text(pct + 0.7, yi, f"{pct:.1f}%  ({int(sp)} splits)", va="center", ha="left",
                fontsize=6.6, color=report.INK)
    ax.set_yticks(y, df["feature"], fontsize=7.3)
    ax.set_xlim(0, max(df["pct"].max() * 1.28, 45.0))
    ax.set_xlabel("Share of total split gain (%)")
    ax.set_title(
        f"Feature importance of real-trained 50-tree NASIM-GBT ({REAL_DATA_STAMP})",
        fontsize=8.0, fontweight="bold", pad=8,
    )
    # Legend distinguishing empirical features vs frozen Makkah thermal-residual features
    from matplotlib.patches import Patch

    ax.legend(
        handles=[
            Patch(facecolor=report.SLOT[2], edgecolor="white",
                  label="Empirical temperature / irradiance / solar features"),
            Patch(facecolor="#b55d4c", edgecolor="white",
                  label="Frozen Makkah thermal-model residuals (0.75% combined)"),
        ],
        loc="lower right", fontsize=6.4, frameon=True,
    )
    return _save(fig, out, "fig3_feature_importance")


def fig_example_day_real_train(frame, events_df, alarms_dict, date="2020-09-11", out=OUT_DIR):
    """Fig 4: Held-out test day 2020-09-11 comparing real-trained NASIM-GBT vs CUSUM & zero-shot."""
    report.style()
    m = (frame["date"] == date).to_numpy()
    d = frame.loc[m]
    t = d["t_local"]
    ev = events_df[(events_df["date_local"] == date) & (events_df["class"] == "spike") & events_df["valid"]]

    fig, ax = plt.subplots(
        4, 1, figsize=(7.5, 5.2), sharex=True,
        gridspec_kw={"height_ratios": [2.2, 1.4, 1.3, 1.8], "hspace": 0.14},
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
    ax[0].set_title(
        f"Held-out test day {date} at val ≤ 0.20 FA/day operating point ({REAL_DATA_STAMP})",
        fontsize=8.0, pad=18,
    )
    ax[0].legend(loc="lower center", bbox_to_anchor=(0.5, 1.01), ncols=4, fontsize=6.4)

    ax[1].plot(t, d["irradiance"], color=report.INK, lw=0.85)
    ax[1].set_ylabel("POA (W/m²)")

    ax[2].plot(t, d["wind"], color="#1f6f8b", lw=0.85)
    ax[2].set_ylabel("Wind 10 m (m/s)")

    det_labels = list(alarms_dict.keys())
    for k, name in enumerate(det_labels):
        col, _, marker = (
            (DET_STYLE[name][0], DET_STYLE[name][1], DET_STYLE[name][2])
            if name in DET_STYLE
            else (report.INK, "-", "o")
        )
        hits = t[alarms_dict[name][m]]
        ax[3].plot(hits, np.full(len(hits), k), marker, color=col, ms=5.0, ls="none",
                   markeredgecolor="white" if marker != "x" else col, markeredgewidth=0.5)
    y_disp = [DET_STYLE[n][3] if n in DET_STYLE else n for n in det_labels]
    ax[3].set_yticks(range(len(det_labels)), y_disp, fontsize=6.4)
    ax[3].set_ylim(-0.6, len(det_labels) - 0.4)
    ax[3].grid(axis="y", visible=False)
    ax[3].set_xlabel(f"Local standard time MST, {date} ({REAL_DATA_STAMP})")
    ax[3].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    return _save(fig, out, "fig4_example_day_real_train")


def generate_all(nc_path=sandia_ingest.DEFAULT_NC_PATH,
                 results_dir=sandia_real_train.DEFAULT_OUT,
                 out_dir=OUT_DIR):
    """Generate all four figures for docs/REAL_TRAIN_SANDIA.md stamped 'real data, Sandia 2020'."""
    results_dir = pathlib.Path(results_dir)
    art_dir = results_dir / "val_artifacts"
    frozen = json.loads((art_dir / "frozen_val_selections.json").read_text(encoding="utf-8"))
    overall_df = pd.read_csv(results_dir / "test_matched_overall.csv")
    paired_df = pd.read_csv(results_dir / "test_paired_vs_cusum.csv")
    curves_df = pd.read_csv(results_dir / "test_curves.csv")

    df = sandia_ingest.read_sandia(nc_path, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    parts = sandia_transfer.split_chronological_halves(frame["date"].unique())
    test_frame = frame[frame["date"].isin(parts["test"])].reset_index(drop=True)
    test_events = ev[ev["date_local"].isin(parts["test"])].reset_index(drop=True)

    X_test, t_f = sandia_transfer.build_features_1min(test_frame, site=df.attrs["site"])
    seg = test_frame["segment"].to_numpy()
    rise_10m = X_test[:, sandia_transfer.NAMES.index("rise_10m")]
    g_arr = test_frame["irradiance"].to_numpy(dtype=float)

    booster = lgb.Booster(model_file=str(art_dir / "nasim_gbt_real_sandia.txt"))
    p_real = sandia_real_train.predict_proba_booster(booster, X_test)
    p_zs = sandia_transfer.FrozenCModel().predict_proba(X_test)
    persist = int(frozen["nasim_selected"]["persist"])
    sel02 = frozen["selections_overall"]["0.2"]

    alarms_ex = {
        sandia_transfer.DG_DT_NAME: sandia_transfer.dg_dt_alarms_1min(
            g_arr, seg, float(sel02[sandia_transfer.DG_DT_NAME]["setting"])),
        sandia_transfer.SLOPE_NAME: sandia_transfer.short_slope_alarms_1min(
            t_f, seg, float(sel02[sandia_transfer.SLOPE_NAME]["setting"])),
        sandia_transfer.THR_TUNED: sandia_transfer.alarm_rule_1min(
            rise_10m, float(sel02[sandia_transfer.THR_TUNED]["setting"]), seg),
        sandia_transfer.CUSUM_NAME: sandia_transfer.cusum_inc_alarms_1min(
            t_f, seg, float(sel02[sandia_transfer.CUSUM_NAME]["setting"][0]),
            float(sel02[sandia_transfer.CUSUM_NAME]["setting"][1])),
        ZERO_SHOT_NAME: sandia_transfer.alarm_rule_1min(p_zs, 0.98, seg, persist=1),
        sandia_transfer.NASIM_NAME: sandia_transfer.alarm_rule_1min(
            p_real, float(sel02[sandia_transfer.NASIM_NAME]["setting"]), seg, persist=persist),
    }

    paths = [
        fig_recall_at_matched_far_by_cause(curves_df, overall_df=overall_df, x_max=1.1, out=out_dir),
        fig_paired_diff_vs_cusum(paired_df, out=out_dir),
        fig_feature_importance(frozen["nasim_feature_importance"], out=out_dir),
        fig_example_day_real_train(test_frame, test_events, alarms_ex, date="2020-09-11", out=out_dir),
    ]
    for pth in paths:
        print(f"wrote {pth}")
    return paths


if __name__ == "__main__":
    generate_all()
