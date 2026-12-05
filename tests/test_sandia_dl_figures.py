"""Tests verifying PC-only DL benchmark figures stamp 'real data, Sandia 2020'."""
import inspect
import pathlib
import re

import pandas as pd

from analysis import sandia_dl_figures


def test_every_dl_benchmark_figure_stamps_real_data_sandia_2020(tmp_path, monkeypatch):
    captured = {}
    orig_close = sandia_dl_figures.plt.close

    def spy_close(fig):
        captured["texts"] = [t.get_text() for t in fig.texts]
        return orig_close(fig)

    monkeypatch.setattr(sandia_dl_figures.plt, "close", spy_close)

    models = [k for k, *_ in sandia_dl_figures.MODEL_STYLE]
    c_rows, r_rows, p_rows = [], [], []
    for m in models:
        for fa, rec in ((0.05, 0.70), (0.15, 0.85), (0.35, 0.94)):
            c_rows.append({
                "model": m, "setting": "x", "test_FA_per_day": fa,
                "test_recall_non_irradiance": rec, "test_recall": rec + 0.04,
            })
        for mode in ("val_calibrated", "test_matched_oracle_far"):
            r_rows.append({
                "eval_mode": mode, "budget_FA_per_day": 0.2, "model": m,
                "test_FA_per_day": 0.14,
                "test_recall_non_irradiance": 0.85, "test_recall_non_irradiance_lo": 0.78, "test_recall_non_irradiance_hi": 0.92,
                "test_recall_irradiance": 0.96, "test_recall_irradiance_lo": 0.93, "test_recall_irradiance_hi": 0.99,
                "test_recall_mixed": 0.86, "test_recall_mixed_lo": 0.79, "test_recall_mixed_hi": 0.93,
                "test_recall": 0.93, "test_recall_lo": 0.90, "test_recall_hi": 0.96,
            })
            if m != "NASIM-GBT":
                p_rows.append({
                    "eval_mode": mode, "budget_FA_per_day": 0.2, "model": m, "reference": "NASIM-GBT",
                    "diff_recall_non_irradiance": 0.02,
                    "diff_recall_non_irradiance_lo": -0.04,
                    "diff_recall_non_irradiance_hi": 0.08,
                })
    cdf = pd.DataFrame(c_rows)
    rdf = pd.DataFrame(r_rows)
    pdf = pd.DataFrame(p_rows)

    calls = [
        ("fig_dl_recall_vs_far_curves",
         lambda: sandia_dl_figures.fig_dl_recall_vs_far_curves(cdf, rdf, out=tmp_path)),
        ("fig_dl_by_cause_and_paired_ci",
         lambda: sandia_dl_figures.fig_dl_by_cause_and_paired_ci(rdf, pdf, out=tmp_path)),
    ]
    all_fig_funcs = sorted(
        name for name, _ in inspect.getmembers(sandia_dl_figures, inspect.isfunction)
        if name.startswith("fig_")
    )
    assert sorted(name for name, _ in calls) == all_fig_funcs

    for name, fn in calls:
        captured.clear()
        pth = fn()
        assert pathlib.Path(pth).exists() and pathlib.Path(pth).stat().st_size > 10_000, name
        assert any("real data, Sandia 2020" in txt for txt in captured["texts"]), (
            f"{name} missing 'real data, Sandia 2020' stamp: {captured['texts']}"
        )


def test_dl_benchmark_doc_and_embedded_figures_exist_and_are_labelled():
    doc = pathlib.Path("docs/DL_BENCHMARK_SANDIA.md")
    assert doc.exists()
    text = doc.read_text(encoding="utf-8")
    assert "secondary" in text.lower()
    assert "pc only" in text.lower() or "pc-only" in text.lower()
    imgs = re.findall(r"!\[([^\]]*)\]\((dl_benchmark_sandia/[^)]+\.png)\)", text)
    assert len(imgs) == 2
    for alt, rel in imgs:
        assert "real data, Sandia 2020" in alt, f"Alt text missing real-data label: {alt!r}"
        fig_path = doc.parent / rel
        assert fig_path.exists() and fig_path.stat().st_size > 10_000, fig_path
