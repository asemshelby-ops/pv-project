"""Audit Idea #5 tests: SYNTHETIC DATA watermark on every analysis/report.py figure
and factual corrections in docs/reports/src/fig_pipeline.py (bit 0, 0.98 synthetic-tuned)."""
import inspect
import pathlib
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from analysis import report
from data.schema import ALARM_BITS, BACK_SENSORS

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _capture_texts(monkeypatch):
    """Spy on report._save to collect figure-level text strings before plt.close."""
    captured = {}
    orig_save = report._save

    def spy_save(fig, out, name, synthetic=False):
        out_name = orig_save(fig, out, name, synthetic=synthetic)
        # Note: orig_save closes fig after saving, so inspect fig.texts via wrapper below
        return out_name

    def spy_close(fig):
        captured["texts"] = [t.get_text() for t in fig.texts]
        return orig_close(fig)

    orig_close = report.plt.close
    monkeypatch.setattr(report.plt, "close", spy_close)
    monkeypatch.setattr(report, "_save", spy_save)
    return captured


def _fixture_inputs():
    t = pd.date_range("2026-11-25 06:00:00", periods=30, freq="10s")
    frame = pd.DataFrame({
        "date": "2026-11-25",
        "t_local": t,
        **{s: np.linspace(40.0, 45.0, len(t)) for s in BACK_SENSORS},
        "T_ambient": np.full(len(t), 30.0),
        "irradiance": np.full(len(t), 800.0),
    })
    events = pd.DataFrame([{
        "date_local": "2026-11-25",
        "class": "spike",
        "valid": True,
        "cause": "irradiance",
        "start": t[5],
        "end": t[20],
        "size_C": 4.2,
    }])
    alarms = {name: np.zeros(len(t), dtype=bool) for name in report.DETECTORS}
    alarms["NASIM-GBT"][10] = True
    detail = {
        name: (None, pd.DataFrame([{"detected": True, "delay_s": 120.0, "lead_s": 60.0}]))
        for name in report.DETECTORS
    }
    curves = pd.DataFrame([
        {
            "detector": name,
            "test_FA_per_day": 0.2,
            "test_recall": 0.95,
            "test_delay_median_min": 2.0,
            "tuned_F1": True,
        }
        for name in report.DETECTORS
    ])
    runs = [{
        "valid": True,
        "T_cell": np.array([35.0, 45.0, 55.0]),
        "P_star": np.array([96.0, 92.0, 88.0]),
        "P25_W": 100.0,
    }]
    g_summary = {"gamma": -0.004, "U_k2": 0.0002, "n_runs": 1, "n_days": 1}
    esp = np.array([40.1, 41.2, 42.0, 43.3])
    ref = np.array([40.0, 41.0, 42.1, 43.0])
    return frame, events, alarms, detail, curves, runs, g_summary, esp, ref


@pytest.mark.parametrize("synthetic", [True, False])
def test_every_report_figure_stamps_synthetic_data_iff_synthetic(tmp_path, monkeypatch, synthetic):
    report.style()
    frame, events, alarms, detail, curves, runs, g_summary, esp, ref = _fixture_inputs()
    calls = [
        ("fig_example_day", lambda: report.fig_example_day(
            frame, events, alarms, "2026-11-25", tmp_path, synthetic=synthetic)),
        ("fig_spike_statistics", lambda: report.fig_spike_statistics(
            events, 1, tmp_path, synthetic=synthetic)),
        ("fig_detection_delay", lambda: report.fig_detection_delay(
            detail, tmp_path, synthetic=synthetic)),
        ("fig_delay_vs_false_alarms", lambda: report.fig_delay_vs_false_alarms(
            curves, tmp_path, synthetic=synthetic)),
        ("fig_gamma", lambda: report.fig_gamma(
            runs, g_summary, tmp_path, synthetic=synthetic)),
        ("fig_validation", lambda: report.fig_validation(
            esp, ref, "T3 (°C)", tmp_path, synthetic=synthetic)),
    ]
    all_fig_funcs = sorted(
        name for name, obj in inspect.getmembers(report, inspect.isfunction)
        if name.startswith("fig_")
    )
    assert sorted(name for name, _ in calls) == all_fig_funcs

    captured = _capture_texts(monkeypatch)
    for name, fn in calls:
        captured.clear()
        pdf_name = fn()
        assert (tmp_path / pdf_name).exists(), name
        assert (tmp_path / pdf_name.replace(".pdf", ".png")).exists(), name
        has_stamp = any("SYNTHETIC DATA" in txt for txt in captured["texts"])
        assert has_stamp is synthetic, f"{name}: texts={captured['texts']}"


def test_pipeline_forwards_synthetic_flag_to_every_report_figure():
    src = (ROOT / "analysis/pipeline.py").read_text(encoding="utf-8")
    for line in src.splitlines():
        if "report.fig_" in line:
            assert "synthetic" in line, f"missing synthetic argument: {line.strip()}"


def test_fig_pipeline_has_correct_alarm_bit_and_synthetic_tuned_threshold(tmp_path):
    script = ROOT / "docs/reports/src/fig_pipeline.py"
    src = script.read_text(encoding="utf-8")
    assert ALARM_BITS["NASIM"] == 0
    assert "bit 0" in src and "bit 1" not in src
    assert "0.98" in src and "synthetic-tuned" in src.lower()

    out_png = tmp_path / "fig_pipeline.png"
    res = subprocess.run([sys.executable, str(script), str(out_png)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert out_png.exists() and out_png.stat().st_size > 10_000
