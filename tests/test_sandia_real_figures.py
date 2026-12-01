"""Tests verifying every real-train Sandia figure is stamped 'real data, Sandia 2020'."""
import inspect
import pathlib
import re

import numpy as np
import pandas as pd

from analysis import sandia_real_figures, sandia_transfer
from data.schema import BACK_SENSORS


def test_every_real_train_figure_stamps_real_data_sandia_2020(tmp_path, monkeypatch):
    captured = {}
    orig_close = sandia_real_figures.plt.close

    def spy_close(fig):
        captured["texts"] = [t.get_text() for t in fig.texts]
        return orig_close(fig)

    monkeypatch.setattr(sandia_real_figures.plt, "close", spy_close)

    curves = pd.DataFrame([
        {
            "detector": det, "test_FA_per_day": 0.15,
            "test_recall": 0.92, "test_lead_median_min": 1.0,
            "test_recall_irradiance": 0.96, "test_lead_median_min_irradiance": 1.0,
            "test_recall_non_irradiance": 0.82, "test_lead_median_min_non_irradiance": 0.5,
        }
        for det in sandia_real_figures.DET_ORDER
    ])
    overall = pd.DataFrame([
        {
            "budget_FA_per_day": 0.2, "detector": sandia_transfer.NASIM_NAME,
            "test_FA_per_day": 0.06, "test_recall_non_irradiance": 0.78,
            "test_recall_irradiance": 0.97, "test_recall": 0.92,
        },
        {
            "budget_FA_per_day": 0.2, "detector": sandia_transfer.CUSUM_NAME,
            "test_FA_per_day": 0.07, "test_recall_non_irradiance": 0.64,
            "test_recall_irradiance": 0.92, "test_recall": 0.84,
        },
    ])
    paired = pd.DataFrame([
        {
            "selector": "overall", "budget_FA_per_day": b,
            "detector": sandia_transfer.NASIM_NAME, "reference": sandia_transfer.CUSUM_NAME,
            "diff_recall_non_irradiance": 0.14, "diff_recall_non_irradiance_lo": 0.05,
            "diff_recall_non_irradiance_hi": 0.23,
            "diff_recall_irradiance": 0.05, "diff_recall_irradiance_lo": 0.02,
            "diff_recall_irradiance_hi": 0.08,
            "diff_recall": 0.07, "diff_recall_lo": 0.04, "diff_recall_hi": 0.10,
            "diff_FA_per_day": -0.01, "diff_FA_per_day_lo": -0.07, "diff_FA_per_day_hi": 0.04,
        }
        for b in (0.05, 0.1, 0.2, 0.5, 1.0)
    ])
    feat_imp = [
        {"feature": f, "gain": float(1000 * (10 - i)), "splits": 10 + i}
        for i, f in enumerate(sandia_transfer.NAMES)
    ]

    ts = pd.date_range("2020-09-11 06:00:00", periods=60, freq="1min")
    frame = pd.DataFrame({
        "date": "2020-09-11", "t_local": ts,
        **{s: np.linspace(25.0, 42.0, 60) for s in BACK_SENSORS},
        "T_ambient": np.full(60, 20.0),
        "irradiance": np.full(60, 880.0),
        "wind": np.full(60, 2.0),
    })
    events_df = pd.DataFrame([
        {"date_local": "2020-09-11", "class": "spike", "valid": True, "cause": "irradiance",
         "start": str(ts[10]), "end": str(ts[22])},
        {"date_local": "2020-09-11", "class": "spike", "valid": True, "cause": "non_irradiance",
         "start": str(ts[30]), "end": str(ts[45])},
    ])
    alarms = {det: np.zeros(60, dtype=bool) for det in sandia_real_figures.DET_ORDER}
    alarms[sandia_transfer.NASIM_NAME][35] = True

    calls = [
        ("fig_recall_at_matched_far_by_cause",
         lambda: sandia_real_figures.fig_recall_at_matched_far_by_cause(curves, overall_df=overall, out=tmp_path)),
        ("fig_paired_diff_vs_cusum",
         lambda: sandia_real_figures.fig_paired_diff_vs_cusum(paired, out=tmp_path)),
        ("fig_feature_importance",
         lambda: sandia_real_figures.fig_feature_importance(feat_imp, out=tmp_path)),
        ("fig_example_day_real_train",
         lambda: sandia_real_figures.fig_example_day_real_train(frame, events_df, alarms, "2020-09-11", out=tmp_path)),
    ]
    all_fig_funcs = sorted(
        name for name, _ in inspect.getmembers(sandia_real_figures, inspect.isfunction)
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


def test_real_train_sandia_doc_and_embedded_figures_exist_and_are_labelled():
    root = pathlib.Path(__file__).resolve().parent.parent
    doc = root / "docs/REAL_TRAIN_SANDIA.md"
    assert doc.exists()
    text = doc.read_text(encoding="utf-8")
    imgs = re.findall(r"!\[([^\]]+)\]\(([^)]+)\)", text)
    assert len(imgs) == 4
    for alt, rel in imgs:
        assert "real data, Sandia 2020" in alt, f"figure alt missing stamp: {alt}"
        fig_path = (doc.parent / rel).resolve()
        assert fig_path.exists() and fig_path.stat().st_size > 20_000, fig_path
