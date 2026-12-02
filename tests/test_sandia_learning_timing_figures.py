"""Tests verifying learning-curve & timing figures carry 'real data, Sandia 2020' stamps."""
import inspect
import pathlib
import re

import pandas as pd

from analysis import sandia_learning_timing_figures


def test_every_learning_timing_figure_stamps_real_data_sandia_2020(tmp_path, monkeypatch):
    captured = {}
    orig_close = sandia_learning_timing_figures.plt.close

    def spy_close(fig):
        captured["texts"] = [t.get_text() for t in fig.texts]
        return orig_close(fig)

    monkeypatch.setattr(sandia_learning_timing_figures.plt, "close", spy_close)

    lc_rows = []
    for exp, dets, ns in (
        ("cold_start", ["NASIM-GBT", "CUSUM"], [7, 14, 30, 60, 167]),
        ("pretrain_feb_apr_finetune",
         ["NASIM-GBT (fine-tuned)", "NASIM-GBT (threshold-recal only)", "CUSUM (later days)"],
         [0, 7, 14, 30, 60, 77]),
    ):
        for d in dets:
            for n in ns:
                r = {"experiment": exp, "detector": d, "n_days": n, "n_random": 5}
                for col, base in (
                    ("test_recall_non_irradiance", 0.72),
                    ("test_recall", 0.88),
                    ("test_FA_per_day", 0.12),
                ):
                    r[f"prefix_{col}"] = base
                    r[f"rand_med_{col}"] = base
                    r[f"rand_min_{col}"] = max(0.0, base - 0.05)
                    r[f"rand_max_{col}"] = min(1.0, base + 0.05)
                lc_rows.append(r)
    lc_df = pd.DataFrame(lc_rows)

    tm_rows = []
    for d in ("NASIM-GBT", "CUSUM"):
        for c in ("non_irradiance", "irradiance", "mixed", "all"):
            tm_rows.append({
                "detector": d, "cause": c,
                "onset_to_alarm_min_median": 6.0, "onset_to_alarm_min_q25": 4.0, "onset_to_alarm_min_q75": 9.0,
                "cross3c_to_alarm_min_median": -1.0, "cross3c_to_alarm_min_q25": -1.5, "cross3c_to_alarm_min_q75": 0.5,
                "alarm_to_peak_min_median": 8.0, "alarm_to_peak_min_q25": 4.0, "alarm_to_peak_min_q75": 15.0,
                "frac_rise_remaining_median": 0.50, "frac_rise_remaining_q25": 0.30, "frac_rise_remaining_q75": 0.70,
            })
    tm_df = pd.DataFrame(tm_rows)

    calls = [
        ("fig_learning_curve_cold_start",
         lambda: sandia_learning_timing_figures.fig_learning_curve_cold_start(lc_df, out=tmp_path)),
        ("fig_learning_curve_finetune",
         lambda: sandia_learning_timing_figures.fig_learning_curve_finetune(lc_df, out=tmp_path)),
        ("fig_alarm_timing_by_cause",
         lambda: sandia_learning_timing_figures.fig_alarm_timing_by_cause(tm_df, out=tmp_path)),
    ]
    all_fig_funcs = sorted(
        name for name, _ in inspect.getmembers(sandia_learning_timing_figures, inspect.isfunction)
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


def test_learning_curve_doc_and_embedded_figures_exist_and_are_labelled():
    doc = pathlib.Path("docs/LEARNING_CURVE_AND_TIMING.md")
    assert doc.exists()
    text = doc.read_text(encoding="utf-8")
    assert "secondary" in text.lower()
    imgs = re.findall(r"!\[([^\]]*)\]\((learning_curve_sandia/[^)]+\.png)\)", text)
    assert len(imgs) == 3
    for alt, rel in imgs:
        assert "real data, Sandia 2020" in alt, f"Alt text missing real-data label: {alt!r}"
        fig_path = doc.parent / rel
        assert fig_path.exists() and fig_path.stat().st_size > 10_000, fig_path
