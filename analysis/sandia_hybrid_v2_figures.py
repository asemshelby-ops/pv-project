"""Single publication-grade summary figure for docs/HYBRID_V2_SANDIA.md (§13, SECONDARY).

Stamped with `REAL_DATA_STAMP = "real data, Sandia 2020"`. 300 dpi PNG output in
`docs/hybrid_v2_sandia/fig1_hybrid_v2_summary.png`.
"""
import json
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from analysis import report, sandia_figures, sandia_hybrid_v2_common as hv2  # noqa: E402

REAL_DATA_STAMP = sandia_figures.REAL_DATA_STAMP
DOCS_DIR = hv2.DOCS_OUT


def _row(rows, model, eval_mode):
    for r in rows:
        if r["model"] == model and r["eval_mode"] == eval_mode:
            return r
    raise KeyError((model, eval_mode))


def make_hybrid_v2_figure(exp_a_json, exp_b_json, exp_c_json, exp_d_json,
                          out_dir=DOCS_DIR, name="fig1_hybrid_v2_summary"):
    """Build the single 3-panel summary figure covering Experiments A, B, C, D."""
    report.style()
    fig, axes = plt.subplots(
        1, 3, figsize=(12.2, 4.2),
        gridspec_kw={"wspace": 0.34, "width_ratios": [1.18, 1.15, 1.0]},
    )
    ax_a, ax_b, ax_c = axes

    # ------------------------------------------------------------------
    # Panel A: Paired Δ Wind-Lull Recall vs NASIM-GBT v1.0 (full val -> test)
    # ------------------------------------------------------------------
    a_rows = exp_a_json["results"]
    b_rows = exp_b_json["full_val_results"]
    c_rows = exp_c_json["full_val_summary"]
    d_rows = exp_d_json["full_val_summary"]

    a1_tm = _row(a_rows, "A1: Full 10 features (v1.0)", "test_matched")
    a1_vc = _row(a_rows, "A1: Full 10 features (v1.0)", "val_calibrated")

    forest_items = [
        ("A2: No cusum_d/S\n(8 feat.)", _row(a_rows, "A2: No cusum_d/S (8 feat.)", "test_matched"),
         _row(a_rows, "A2: No cusum_d/S (8 feat.)", "val_calibrated"), False),
        ("A3: No physics\n(7 feat.)", _row(a_rows, "A3: No physics (7 feat.)", "test_matched"),
         _row(a_rows, "A3: No physics (7 feat.)", "val_calibrated"), False),
        ("B: Recal physics\n(u0, u1, C)", _row(b_rows, "B: Recal physics (u0,u1,C; v_cal)", "test_matched"),
         _row(b_rows, "B: Recal physics (u0,u1,C; v_cal)", "val_calibrated"), False),
        ("GRU (raw 5-ch)\n[5-seed ref]", _row(c_rows, "GRU (10-min raw, 5-ch ref)", "test_matched"),
         _row(c_rows, "GRU (10-min raw, 5-ch ref)", "val_calibrated"), True),
        ("C: Physics-GRU\n(6-ch, 5 seeds)", _row(c_rows, "C: Physics-informed GRU (6-ch)", "test_matched"),
         _row(c_rows, "C: Physics-informed GRU (6-ch)", "val_calibrated"), True),
        ("D: Stacking\n(GBT+GRU, 5 seeds)", _row(d_rows, "D: Stacking (NASIM + OOF GRU -> GBT)", "test_matched"),
         _row(d_rows, "D: Stacking (NASIM + OOF GRU -> GBT)", "val_calibrated"), True),
    ]

    y = np.arange(len(forest_items), dtype=float)
    ax_a.axvline(0.0, color=report.INK, lw=0.95, ls="--", zorder=1)

    for i, (_, r_tm, r_vc, is_ms) in enumerate(forest_items):
        if is_ms:
            d_tm = r_tm["diff_vs_v1_recall_non_irradiance_mean"] * 100.0
            lo_tm = r_tm["diff_vs_v1_recall_non_irradiance_day_seed_lo"] * 100.0
            hi_tm = r_tm["diff_vs_v1_recall_non_irradiance_day_seed_hi"] * 100.0
            d_vc = r_vc["diff_vs_v1_recall_non_irradiance_mean"] * 100.0
            lo_vc = r_vc["diff_vs_v1_recall_non_irradiance_day_seed_lo"] * 100.0
            hi_vc = r_vc["diff_vs_v1_recall_non_irradiance_day_seed_hi"] * 100.0
        else:
            d_tm = r_tm["diff_vs_v1_recall_non_irradiance"] * 100.0
            lo_tm = r_tm["diff_vs_v1_recall_non_irradiance_lo"] * 100.0
            hi_tm = r_tm["diff_vs_v1_recall_non_irradiance_hi"] * 100.0
            d_vc = r_vc["diff_vs_v1_recall_non_irradiance"] * 100.0
            lo_vc = r_vc["diff_vs_v1_recall_non_irradiance_lo"] * 100.0
            hi_vc = r_vc["diff_vs_v1_recall_non_irradiance_hi"] * 100.0

        ax_a.errorbar(
            d_tm, y[i] - 0.16, xerr=[[max(0.0, d_tm - lo_tm)], [max(0.0, hi_tm - d_tm)]],
            fmt="o", color="#1f618d", ecolor="#1f618d", elinewidth=1.25, capsize=2.4, ms=4.6,
            label="Test-matched ≤0.20 FA/d" if i == 0 else None, zorder=4,
        )
        ax_a.errorbar(
            d_vc, y[i] + 0.16, xerr=[[max(0.0, d_vc - lo_vc)], [max(0.0, hi_vc - d_vc)]],
            fmt="s", color="#1a5c44", mfc="white", ecolor="#1a5c44", elinewidth=1.1, capsize=2.4, ms=4.3,
            label="Val-calibrated ≤0.20 FA/d" if i == 0 else None, zorder=3,
        )

    ax_a.set_yticks(y, [item[0] for item in forest_items], fontsize=6.5)
    ax_a.invert_yaxis()
    ax_a.set_xlim(-9.5, 29.0)
    ax_a.set_xlabel("Paired Δ wind-lull recall vs NASIM-GBT v1.0 (pp, 95% CI)", fontsize=6.7)
    ax_a.set_title("A. Full-val (167 d) vs v1.0 (day+seed CI)", fontsize=7.6, fontweight="bold")
    ax_a.legend(loc="upper right", fontsize=5.6, frameon=True)
    ax_a.grid(axis="x", alpha=0.25, lw=0.5)

    # ------------------------------------------------------------------
    # Panel B: Cold-start learning curve (N = 7, 14, 30, 167 days, random-subset median)
    # ------------------------------------------------------------------
    lc_sum = exp_b_json["learning_curve_summary"]
    c_small = exp_c_json["small_n_summary"]
    d_n14 = exp_d_json["n14_summary"]

    def _lc_series(det_name, col):
        pts = sorted(
            [(r["n_days"], r[col] * 100.0) for r in lc_sum if r["detector"] == det_name],
            key=lambda z: z[0],
        )
        return [p[0] for p in pts], [p[1] for p in pts]

    # Plot random-subset median wind-lull recall at val-calibrated 0.20 FA/day
    # (and annotate N=14 decision-rule gate)
    x_pos_map = {7: 0, 14: 1, 30: 2, 167: 3}
    ax_b.axvline(x_pos_map[14], color="#b03a2e", lw=0.9, ls=":", zorder=1)
    ax_b.text(x_pos_map[14] + 0.05, 80.0, "N=14 gate", fontsize=5.7, color="#b03a2e", rotation=90, va="bottom")

    series_defs = [
        ("NASIM-GBT (frozen Makkah)", "NASIM-GBT (frozen Makkah)", report.SLOT[2], "-", "^"),
        ("B: Recal physics (u0,u1,C; v_cal)", "B: Recal physics (u0,u1,C)", "#1f618d", "--", "o"),
        ("CUSUM", "CUSUM (2 params)", report.SLOT[1], ":", "s"),
    ]
    for det_key, lbl, col, ls, mk in series_defs:
        ns, ys = _lc_series(det_key, "rand_med_test_recall_non_irradiance")
        xs = [x_pos_map[n] for n in ns if n in x_pos_map]
        yv = [yval for n, yval in zip(ns, ys) if n in x_pos_map]
        ax_b.plot(xs, yv, color=col, ls=ls, marker=mk, lw=1.55, ms=4.8, label=lbl, zorder=4)

    # Add C (6-ch GRU), Raw GRU (5-ch), and D (Stacking) at N=14, 30, 167 (val-cal random median / 5-seed mean at 167)
    for m_key, lbl, col, mk, full_row in (
        ("C: Physics-informed GRU (6-ch)", "C: Physics-GRU (6-ch)", "#6c3483", "D",
         _row(c_rows, "C: Physics-informed GRU (6-ch)", "val_calibrated")),
        ("GRU (10-min raw, 5-ch ref)", "GRU (raw 5-ch)", "#8e44ad", "P",
         _row(c_rows, "GRU (10-min raw, 5-ch ref)", "val_calibrated")),
    ):
        xs_m, ys_m = [], []
        for n_d in (14, 30):
            hits = [r for r in c_small if r["model"] == m_key and r["n_days"] == n_d]
            if hits:
                xs_m.append(x_pos_map[n_d])
                ys_m.append(hits[0]["rand_med_test_recall_non_irradiance"] * 100.0)
        xs_m.append(x_pos_map[167])
        ys_m.append(full_row["test_recall_non_irradiance_mean"] * 100.0)
        ax_b.plot(xs_m, ys_m, color=col, ls="-.", marker=mk, lw=1.35, ms=4.5, label=lbl, zorder=5)

    # D: Stacking at N=14 & N=167 (no N=30 run; show dotted bridge + markers)
    d_vc_full = _row(d_rows, "D: Stacking (NASIM + OOF GRU -> GBT)", "val_calibrated")
    if d_n14 and "rand_med_valcal_WL" in d_n14:
        ax_b.plot(
            [x_pos_map[14], x_pos_map[167]],
            [d_n14["rand_med_valcal_WL"] * 100.0, d_vc_full["test_recall_non_irradiance_mean"] * 100.0],
            color="#c0392b", ls=":", marker="X", lw=1.35, ms=5.4, label="D: Stacking (14 d & 167 d)", zorder=6,
        )

    ax_b.set_xticks([0, 1, 2, 3], ["7 d", "14 d", "30 d", "167 d\n(all val)"], fontsize=6.6)
    ax_b.set_ylim(15.0, 103.0)
    ax_b.set_xlabel("Local training days N (random-subset median; 167 d = full val)", fontsize=6.5)
    ax_b.set_ylabel("Wind-lull recall on test, val-cal ≤0.20 FA/d (%)", fontsize=6.7)
    ax_b.set_title("B. Cold-start learning curve (N = 7..167 d)", fontsize=7.6, fontweight="bold")
    ax_b.legend(loc="lower right", fontsize=5.2, frameon=True, ncol=1)
    ax_b.grid(axis="y", alpha=0.25, lw=0.5)

    # ------------------------------------------------------------------
    # Panel C: Wind-lull recall (test-matched <=0.20) vs Estimated Ops / Inference
    # ------------------------------------------------------------------
    cost_pts = [
        ("v1.0 (A1)", a1_tm["ops_per_inf_est"], a1_tm["test_recall_non_irradiance"] * 100.0,
         a1_tm["flash_kib_est"], report.SLOT[2], "^", (9, -8)),
        ("A2", _row(a_rows, "A2: No cusum_d/S (8 feat.)", "test_matched")["ops_per_inf_est"],
         _row(a_rows, "A2: No cusum_d/S (8 feat.)", "test_matched")["test_recall_non_irradiance"] * 100.0,
         _row(a_rows, "A2: No cusum_d/S (8 feat.)", "test_matched")["flash_kib_est"], "#5d6d7e", "v", (9, -8)),
        ("A3", _row(a_rows, "A3: No physics (7 feat.)", "test_matched")["ops_per_inf_est"],
         _row(a_rows, "A3: No physics (7 feat.)", "test_matched")["test_recall_non_irradiance"] * 100.0,
         _row(a_rows, "A3: No physics (7 feat.)", "test_matched")["flash_kib_est"], "#95a5a6", "s", (9, -3)),
        ("B (recal)", _row(b_rows, "B: Recal physics (u0,u1,C; v_cal)", "test_matched")["ops_per_inf_est"],
         _row(b_rows, "B: Recal physics (u0,u1,C; v_cal)", "test_matched")["test_recall_non_irradiance"] * 100.0,
         _row(b_rows, "B: Recal physics (u0,u1,C; v_cal)", "test_matched")["flash_kib_est"], "#1f618d", "o", (9, 6)),
        ("GRU 5-ch", _row(c_rows, "GRU (10-min raw, 5-ch ref)", "test_matched")["ops_per_inf_est"],
         _row(c_rows, "GRU (10-min raw, 5-ch ref)", "test_matched")["test_recall_non_irradiance_mean"] * 100.0,
         _row(c_rows, "GRU (10-min raw, 5-ch ref)", "test_matched")["flash_kib_est"], "#8e44ad", "P", (-62, 6)),
        ("C: Phys-GRU", _row(c_rows, "C: Physics-informed GRU (6-ch)", "test_matched")["ops_per_inf_est"],
         _row(c_rows, "C: Physics-informed GRU (6-ch)", "test_matched")["test_recall_non_irradiance_mean"] * 100.0,
         _row(c_rows, "C: Physics-informed GRU (6-ch)", "test_matched")["flash_kib_est"], "#6c3483", "D", (-64, -10)),
        ("D: Stack", _row(d_rows, "D: Stacking (NASIM + OOF GRU -> GBT)", "test_matched")["ops_per_inf_est"],
         _row(d_rows, "D: Stacking (NASIM + OOF GRU -> GBT)", "test_matched")["test_recall_non_irradiance_mean"] * 100.0,
         _row(d_rows, "D: Stacking (NASIM + OOF GRU -> GBT)", "test_matched")["flash_kib_est"], "#c0392b", "X", (-62, -14)),
    ]

    for lbl, ops, wl_pct, kib, col, mk, (dx, dy) in cost_pts:
        ax_c.scatter(ops, wl_pct, s=48, color=col, marker=mk, edgecolors="white", lw=0.6, zorder=5)
        ax_c.annotate(
            f"{lbl}\n({kib:.0f} KiB)", (ops, wl_pct),
            xytext=(dx, dy), textcoords="offset points",
            fontsize=5.3, color=col, fontweight="bold",
        )

    ax_c.set_xscale("log")
    ax_c.set_xlim(140, 240000)
    ax_c.set_ylim(83.0, 101.5)
    ax_c.set_xlabel("Approx. ops per inference [ESTIMATE] (log scale)", fontsize=6.6)
    ax_c.set_ylabel("Wind-lull recall, test-matched ≤0.20 FA/d (%)", fontsize=6.7)
    ax_c.set_title("C. Discrimination vs on-device cost [ESTIMATE]", fontsize=7.6, fontweight="bold")
    ax_c.grid(True, which="major", alpha=0.25, lw=0.5)

    fig.suptitle(
        f"Hybrid v2 Secondary Research on Sandia 2020 — Ablation, Local Physics Recalibration, Physics-GRU & Stacking ({REAL_DATA_STAMP})",
        y=1.02, fontsize=8.4, fontweight="bold",
    )
    fig.text(
        0.5, -0.04,
        "SECONDARY ANALYSIS (Sandia test split reused). Panel A: 95% paired whole-day CIs (two-stage day+seed CIs for 5-seed models). "
        "Panel C: ESP32 flash & ops are estimates; NASIM-GBT v1.0 remains frozen.",
        ha="center", va="top", fontsize=5.9, color=report.MUTED,
    )
    fig.text(
        0.5, -0.095, REAL_DATA_STAMP, ha="center", va="top",
        fontsize=7.5, color="#1a5c44", fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.22", facecolor="#eef8f4", edgecolor="#1a5c44", lw=0.6),
    )

    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / f"{name}.png"
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return png_path


def main(docs_dir=DOCS_DIR):
    docs_dir = pathlib.Path(docs_dir)
    exp_a = json.loads((docs_dir / "exp_a_ablation_summary.json").read_text(encoding="utf-8"))
    exp_b = json.loads((docs_dir / "exp_b_recal_summary.json").read_text(encoding="utf-8"))
    exp_c = json.loads((docs_dir / "exp_c_gru_summary.json").read_text(encoding="utf-8"))
    exp_d = json.loads((docs_dir / "exp_d_stacking_summary.json").read_text(encoding="utf-8"))
    p = make_hybrid_v2_figure(exp_a, exp_b, exp_c, exp_d, out_dir=docs_dir)
    print("wrote", p)


if __name__ == "__main__":
    main()
