"""Tests verifying every Sandia 2020 figure is stamped 'real data, Sandia 2020'."""
import inspect
import pathlib

import numpy as np
import pandas as pd

from analysis import sandia_figures, sandia_transfer
from data.schema import BACK_SENSORS


def test_every_sandia_figure_stamps_real_data_sandia_2020(tmp_path, monkeypatch):
    captured = {}
    orig_close = sandia_figures.plt.close

    def spy_close(fig):
        captured["texts"] = [t.get_text() for t in fig.texts]
        return orig_close(fig)

    monkeypatch.setattr(sandia_figures.plt, "close", spy_close)

    monthly = pd.DataFrame([
        {"month": "2020-02", "irr_per_day": 3.0, "non_irr_per_day": 1.0, "mixed_per_day": 0.5},
        {"month": "ALL", "irr_per_day": 3.0, "non_irr_per_day": 1.0, "mixed_per_day": 0.5},
    ])
    ts = pd.date_range("2020-09-11 06:00:00", periods=60, freq="1min")
    frame = pd.DataFrame({
        "date": "2020-09-11",
        "t_local": ts,
        **{s: np.linspace(30.0, 42.0, 60) for s in BACK_SENSORS},
        "T_ambient": np.full(60, 22.0),
        "irradiance": np.full(60, 850.0),
        "wind": np.full(60, 2.0),
    })
    events_df = pd.DataFrame([
        {"date_local": "2020-09-11", "class": "spike", "valid": True, "cause": "irradiance",
         "start": str(ts[10]), "end": str(ts[22]), "d_wind": -0.1},
        {"date_local": "2020-09-11", "class": "spike", "valid": True, "cause": "non_irradiance",
         "start": str(ts[30]), "end": str(ts[42]), "d_wind": -0.8},
        {"date_local": "2020-09-11", "class": "spike", "valid": True, "cause": "mixed",
         "start": str(ts[45]), "end": str(ts[55]), "d_wind": -0.3},
    ])
    alarms = {det: np.zeros(60, dtype=bool) for det in sandia_figures.DET_ORDER}
    alarms[sandia_transfer.CUSUM_NAME][15] = True

    curves = pd.DataFrame([
        {
            "detector": det, "test_FA_per_day": 0.25,
            "test_recall": 0.92, "test_lead_median_min": 1.0,
            "test_recall_irradiance": 0.95, "test_lead_median_min_irradiance": 1.0,
            "test_recall_non_irradiance": 0.85, "test_lead_median_min_non_irradiance": 1.0,
        }
        for det in sandia_figures.DET_ORDER
    ])
    shift = pd.DataFrame([
        {"feature": f, "synth_p10": 0.0, "synth_p50": 0.5, "synth_p90": 1.0,
         "sandia_all_p10": 0.1, "sandia_all_p50": 0.6, "sandia_all_p90": 1.2,
         "sandia_spike_p50": 0.9}
        for f in sandia_transfer.NAMES
    ])

    calls = [
        ("fig_monthly_spikes_and_wind",
         lambda: sandia_figures.fig_monthly_spikes_and_wind(monthly, events_df, out=tmp_path)),
        ("fig_example_day",
         lambda: sandia_figures.fig_example_day(frame, events_df, alarms, "2020-09-11", out=tmp_path)),
        ("fig_matched_far_by_cause",
         lambda: sandia_figures.fig_matched_far_by_cause(curves, out=tmp_path)),
        ("fig_feature_shift",
         lambda: sandia_figures.fig_feature_shift(shift, out=tmp_path)),
    ]
    all_fig_funcs = sorted(
        name for name, _ in inspect.getmembers(sandia_figures, inspect.isfunction)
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


def test_transfer_sandia_doc_and_embedded_figures_exist_and_are_labelled():
    import re

    root = pathlib.Path(__file__).resolve().parent.parent
    doc = root / "docs/TRANSFER_SANDIA.md"
    assert doc.exists()
    text = doc.read_text(encoding="utf-8")
    imgs = re.findall(r"!\[([^\]]+)\]\(([^)]+)\)", text)
    assert len(imgs) == 4
    for alt, rel in imgs:
        assert "real data, Sandia 2020" in alt, f"figure alt missing stamp: {alt}"
        fig_path = (doc.parent / rel).resolve()
        assert fig_path.exists() and fig_path.stat().st_size > 20_000, fig_path
