"""Figures of the Jeddah cross-site test (docs/PREREGISTRATION.md §13), plain matplotlib.

  python -m analysis.jeddah_figures      # after `python -m analysis.jeddah_transfer test`

Figure 2b and the Sandia panel of figure 4 need `python -m analysis.jeddah_after` (run after
the primary result).
"""
import json
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from analysis import jeddah_ingest
from analysis.jeddah_transfer import DOCS, OUT, TEST, days_between

FIG = pathlib.Path("docs/figures/jeddah")
KEY = "recall_non_irradiance"


def fig1_spike():
    """The largest wind-lull spike of the villa 1 TEST year, one hour either side."""
    frame, _ = jeddah_ingest.detector_frame(1)
    ev = pd.read_csv(OUT / "events_villa1.csv", parse_dates=["start", "t_on", "t_pk"])
    ev = ev[ev["valid"] & (ev["cause"] == "non_irradiance")
            & ev["date_local"].isin(days_between(frame["date"], TEST))]
    e = ev.loc[ev["size_C"].idxmax()]
    w = frame[(frame["t_local"] >= e["start"] - pd.Timedelta("1h"))
              & (frame["t_local"] <= e["t_pk"] + pd.Timedelta("1h"))]
    fig, axes = plt.subplots(4, 1, sharex=True, figsize=(8, 8))
    for ax, col, lab in zip(axes, ["Tm", "Ta", "G", "wind"],
                            ["Module temperature (°C)", "Ambient temperature (°C)",
                             "Irradiance (W/m²)", '"Digital 2", assumed wind (m/s)']):
        ax.plot(w["t_local"], w[col], marker="o", markersize=3)
        ax.axvline(e["t_on"], linestyle="--", color="k")
        ax.axvline(e["t_pk"], linestyle=":", color="k")
        ax.set_ylabel(lab)
    axes[0].set_title(f"Jeddah villa 1, {e['date_local']}: rise of {e['size_C']:.1f} °C "
                      "(dashed = onset, dotted = peak)")
    axes[-1].set_xlabel("Local time (UTC+3)")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(FIG / "fig1_jeddah_spike.png", dpi=150)
    plt.close(fig)


def fig2_matrix(res):
    cells = ["TEST / pooled", "TEST / villa1", "TEST / villa2", "Oct-Feb / pooled"]
    labels = ["B → Jeddah TEST\n(villa 1 + 2)", "B → villa 1", "B → villa 2", "B → Oct–Feb\n(villa 1 + 2)"]
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for k, det in enumerate(["NASIM-GBT", "CUSUM"]):
        y = np.array([res["cells"][c]["stats"][det][KEY] for c in cells])
        ci = np.array([res["cells"][c]["ci"][det][KEY] for c in cells])
        ax.bar(np.arange(len(cells)) + (k - 0.5) * 0.38, 100 * y, 0.38, label=det,
               yerr=100 * np.abs(ci.T - y), capsize=4)
    ax.set_xticks(np.arange(len(cells)), labels)
    ax.set_ylabel("Wind-lull recall on Jeddah TEST (%)")
    ax.set_ylim(0, 100)
    ax.set_title("Row B (trained on Jeddah TRAIN). Rows A and C and the Sandia column: pending")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG / "fig2_matrix_wind_lull_recall.png", dpi=150)
    plt.close(fig)


def fig3_learning_curve(res):
    lc = pd.DataFrame(res["learning_curve"])
    lc = lc[lc["where"] == "pooled"]
    stats = res["cells"]["TEST / pooled"]["stats"]
    gru = [v for k, v in stats.items() if k.startswith("GRU")]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for ax, key, lab in zip(axes, [KEY, "FA_per_day"], ["Wind-lull recall (%)", "False alarms per day"]):
        scale = 100 if key == KEY else 1
        ax.plot(lc["train_days"], scale * lc[key], "o", alpha=0.5, label="NASIM-GBT, one day-subset")
        med = lc.groupby("train_days")[key].median()
        ax.plot(med.index, scale * med.to_numpy(), "-", label="NASIM-GBT, median")
        ax.axhline(scale * stats["CUSUM"][key], linestyle="--", color="C1", label="CUSUM (tuned on VAL)")
        ax.axhline(scale * np.mean([g[key] for g in gru]), linestyle=":", color="C2",
                   label="GRU, mean of 3 seeds (all TRAIN)")
        ax.set_xscale("log")
        ax.minorticks_off()
        ax.set_xticks(sorted(lc["train_days"].unique()), [str(d) for d in sorted(lc["train_days"].unique())])
        ax.set_xlabel("Training days from Jeddah villa 1 TRAIN")
        ax.set_ylabel(lab + ", Jeddah TEST (villa 1 + 2)")
    axes[1].axhline(0.2, color="k", linewidth=0.8)
    axes[0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(FIG / "fig3_learning_curve.png", dpi=150)
    plt.close(fig)


def fig2b_matrix_after(after):
    """All cells of the design matrix (rows A, C and the Sandia column: run after the primary result)."""
    cells = after["scorer_of_primary_result"]
    rows = ["A (Sandia)", "B (Jeddah TRAIN)", "C (Sandia + Jeddah TRAIN)"]
    bars = [(c, r) for c in ("Jeddah TEST / pooled", "Sandia TEST") for r in rows]
    fig, ax = plt.subplots(figsize=(10, 4.5))
    for k, det in enumerate(["NASIM-GBT", "CUSUM"]):
        names = [(c, r if det == "NASIM-GBT" else "CUSUM") for c, r in bars]
        y = np.array([cells[c]["stats"][n][KEY] for c, n in names])
        ci = np.array([cells[c]["ci"][n][KEY] for c, n in names])
        ax.bar(np.arange(len(bars)) + (k - 0.5) * 0.38, 100 * y, 0.38, label=det,
               yerr=100 * np.abs(ci.T - y), capsize=4)
    ax.set_xticks(np.arange(len(bars)), [f"{r[0]} → {c.split()[0]}" for c, r in bars])
    ax.set_ylabel("Wind-lull recall on TEST (%)")
    ax.set_ylim(0, 105)
    ax.set_title("Design matrix. B → Jeddah is the primary cell; all others were run after it")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG / "fig2b_matrix_after_primary.png", dpi=150)
    plt.close(fig)


def fig4_months():
    mon = pd.read_csv(DOCS / "spikes_per_month.csv").fillna(0)
    sandia = pd.read_csv(DOCS / "sandia_spikes_per_month.csv").fillna(0)
    causes = ["non_irradiance", "irradiance", "mixed"]
    fig, axes = plt.subplots(3, 1, figsize=(10, 9))
    panels = [(mon[mon["villa"] == 1], "Jeddah villa 1"), (mon[mon["villa"] == 2], "Jeddah villa 2"),
              (sandia, "Sandia 2020 (5-min)")]
    for ax, (m, name) in zip(axes, panels):
        bottom = np.zeros(len(m))
        for c in causes:
            rate = (m[c] / m["days"]).to_numpy()
            ax.bar(m["month"], rate, bottom=bottom, label="wind-lull (non-irradiance)" if c == causes[0] else c)
            bottom += rate
        ax.set_ylabel(f"{name}: spikes per day")
        ax.tick_params(axis="x", rotation=90)
    axes[0].set_title("Valid spikes per usable day, by month (Sandia panel added after the primary result)")
    axes[0].legend()
    fig.tight_layout()
    fig.savefig(FIG / "fig4_spikes_per_month.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    FIG.mkdir(parents=True, exist_ok=True)
    results = json.loads((DOCS / "results.json").read_text())
    fig1_spike()
    fig2_matrix(results)
    fig3_learning_curve(results)
    fig4_months()
    fig2b_matrix_after(json.loads((DOCS / "after_primary.json").read_text()))
