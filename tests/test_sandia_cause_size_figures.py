"""Tests verifying every cause/size Sandia figure is stamped 'real data, Sandia 2020'."""
import inspect
import pathlib
import re

import numpy as np
import pandas as pd

from analysis import sandia_cause_size_figures


def test_every_cause_size_figure_stamps_real_data_sandia_2020(tmp_path, monkeypatch):
    captured = {}
    orig_close = sandia_cause_size_figures.plt.close

    def spy_close(fig):
        captured["texts"] = [t.get_text() for t in fig.texts]
        return orig_close(fig)

    monkeypatch.setattr(sandia_cause_size_figures.plt, "close", spy_close)

    def _mblock(ba):
        return {
            "metrics": {
                "balanced_accuracy": ba, "accuracy": ba, "macro_f1": ba - 0.03,
                "binary_non_irr_accuracy": min(0.96, ba + 0.15),
                "confusion_matrix": [[20, 0, 5], [2, 80, 10], [2, 5, 15]],
            },
            "ci": {
                "balanced_accuracy": [ba - 0.04, ba + 0.04],
                "accuracy": [ba - 0.04, ba + 0.04],
                "macro_f1": [ba - 0.07, ba + 0.01],
                "binary_non_irr_accuracy": [min(0.92, ba + 0.10), min(0.99, ba + 0.19)],
            },
        }

    cause_summary = {
        "models": {
            "Cause-GBT": _mblock(0.78),
            "Diagnostic 10-min POA rise (g_rise_10m)": _mblock(0.74),
            "dG/dt baseline (dg_2m)": _mblock(0.56),
        }
    }
    reg_rows = []
    for tgt in ("remaining_rise_C", "time_to_peak_min"):
        for cs in ("all", "non_irradiance", "irradiance", "mixed"):
            for m in ("GBT (cause-conformal 80% PI)", "Linear rise_2m (L1)", "val median baseline"):
                reg_rows.append({
                    "target": tgt, "cause_subset": cs, "model": m,
                    "MAE": 3.0 if tgt == "remaining_rise_C" else 9.0,
                    "MAE_lo": 2.5 if tgt == "remaining_rise_C" else 8.0,
                    "MAE_hi": 3.5 if tgt == "remaining_rise_C" else 10.0,
                    "pi80_coverage": 0.76, "pi80_coverage_lo": 0.70, "pi80_coverage_hi": 0.82,
                    "pi80_median_width": 5.0 if tgt == "remaining_rise_C" else 15.0,
                })
    reg_df = pd.DataFrame(reg_rows)
    pred_df = pd.DataFrame([
        {
            "cause": c, "size_pred_gbt": 2.5 + i, "remaining_rise_C": 3.0 + i,
            "time_pred_gbt": 7.0 + i, "time_to_peak_min": 8.0 + 2 * i,
        }
        for i, c in enumerate(["non_irradiance", "irradiance", "mixed"] * 5)
    ])
    parity_rep = {
        "esp32_compile_all4": {
            "flash_bytes": 606742, "flash_max_bytes": 1310720,
            "xtensa_objects": {
                "nasim_model.c.o": {"total_flash": 38137},
                "nasim_cause_model.c.o": {"total_flash": 25807},
                "nasim_size_model.c.o": {"total_flash": 10663},
                "nasim_time_model.c.o": {"total_flash": 10961},
                "nasim_cause_size_bridge.c.o": {"total_flash": 1088},
            },
        }
    }

    calls = [
        ("fig_cause_confusion_and_metrics",
         lambda: sandia_cause_size_figures.fig_cause_confusion_and_metrics(cause_summary, out=tmp_path)),
        ("fig_size_and_duration_by_cause",
         lambda: sandia_cause_size_figures.fig_size_and_duration_by_cause(reg_df, out=tmp_path)),
        ("fig_pred_vs_actual_and_esp32",
         lambda: sandia_cause_size_figures.fig_pred_vs_actual_and_esp32(pred_df, parity_rep, out=tmp_path)),
    ]
    all_fig_funcs = sorted(
        name for name, _ in inspect.getmembers(sandia_cause_size_figures, inspect.isfunction)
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


def test_cause_size_sandia_doc_and_embedded_figures_exist_and_are_labelled():
    root = pathlib.Path(__file__).resolve().parent.parent
    doc = root / "docs/CAUSE_SIZE_SANDIA.md"
    assert doc.exists()
    text = doc.read_text(encoding="utf-8")
    imgs = re.findall(r"!\[([^\]]+)\]\(([^)]+)\)", text)
    assert len(imgs) == 3
    for alt, rel in imgs:
        assert "real data, Sandia 2020" in alt, f"figure alt missing stamp: {alt}"
        fig_path = (doc.parent / rel).resolve()
        assert fig_path.exists() and fig_path.stat().st_size > 20_000, fig_path
