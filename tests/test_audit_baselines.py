"""Tests for the audit-added baselines (dG/dt irradiance step and short-window slope)
and per-cause matched false-alarm rate lead-time curves (Phase C / C2)."""
import numpy as np
import pandas as pd
import pytest

import config
from analysis import detection, events, fake_logger, ingest, metrics
from data import synth
from data.schema import BACK_SENSORS, COLUMNS
from detect import gbt, stream
from detect.baselines import (IrradianceStepDetector, ShortSlopeDetector,
                              irradiance_step_alarms, short_slope_alarms)
from detect.features import N2, N10


def _make_day(t_mod, g, ta=30.0, date="2026-12-01", start="08:00:00"):
    n = len(t_mod)
    ts = pd.date_range(f"{date} {start}", periods=n, freq="10s")
    df = pd.DataFrame({"date": ts.strftime("%Y-%m-%d"), "time": ts.strftime("%H:%M:%S")})
    for c in BACK_SENSORS:
        df[c] = t_mod
    df["T_ambient"] = ta
    df["humidity"] = 40.0
    df["irradiance"] = g
    df["voltage"], df["current"], df["power"] = 18.0, 5.0, 90.0
    df["wind"] = np.nan
    return df[COLUMNS]


def test_irradiance_step_detector_fires_on_dg_dt_and_respects_silence():
    n = 400
    g = np.full(n, 400.0)
    g[150:] = 750.0  # +350 W/m2 step (shade cloth / cloud clearing)
    day = _make_day(np.full(n, 45.0), g)
    al = stream.run(IrradianceStepDetector(step_w_m2=100.0), day)
    idx = np.flatnonzero(al)
    assert len(idx) == 1 and idx[0] == 150
    # Steady irradiance never fires
    assert stream.run(IrradianceStepDetector(step_w_m2=100.0),
                      _make_day(np.full(n, 45.0), np.full(n, 800.0))).sum() == 0
    # Two steps 4 min apart: second is suppressed by 10-min silence
    g2 = np.full(n, 300.0)
    g2[150:174] = 600.0
    g2[174:] = 900.0
    idx2 = np.flatnonzero(stream.run(IrradianceStepDetector(step_w_m2=100.0),
                                     _make_day(np.full(n, 45.0), g2)))
    assert len(idx2) == 1 and idx2[0] == 150


def test_short_slope_detector_fires_on_fast_ramp_and_ignores_normal_heating():
    n = 400
    # Normal heating 0.1 degC/min -> 0.2 degC over 2 min: must NOT fire at 0.5 degC/2 min
    t_slow = 35.0 + 0.1 * (np.arange(n) * config.DT_S / 60.0)
    assert stream.run(ShortSlopeDetector(rise_c=0.5),
                      _make_day(t_slow, np.full(n, 800.0))).sum() == 0
    # Fast ramp: +1.5 degC over 3 min (0.5 degC/min -> 1.0 degC over 2 min)
    t_fast = np.full(n, 40.0)
    t_fast[150:168] = 40.0 + 1.5 * np.arange(18) / 18.0
    t_fast[168:] = 41.5
    idx = np.flatnonzero(stream.run(ShortSlopeDetector(rise_c=0.5),
                                    _make_day(t_fast, np.full(n, 800.0))))
    assert len(idx) == 1 and 150 <= idx[0] <= 168
    # Single-sample glitch must be rejected by 3-sample median filter
    t_glitch = np.full(n, 40.0)
    t_glitch[150] = 46.0
    assert stream.run(ShortSlopeDetector(rise_c=0.5),
                      _make_day(t_glitch, np.full(n, 800.0))).sum() == 0


def test_new_baselines_have_no_look_ahead_and_match_array_helpers(tmp_path):
    days, _ = synth.generate(seed=4, n_days=3, hard=True)
    fake_logger.write_logger_files(days, tmp_path)
    frame = ingest.detector_frame(ingest.read_logger(tmp_path))
    seg = frame["segment"].to_numpy()
    g = frame["irradiance"].to_numpy(dtype=float)
    t_f = detection.filtered_temperature(frame)

    np.testing.assert_array_equal(
        irradiance_step_alarms(g, seg, step_w_m2=120.0),
        stream.run(IrradianceStepDetector(step_w_m2=120.0), frame),
    )
    np.testing.assert_array_equal(
        short_slope_alarms(t_f, seg, rise_c=0.5),
        stream.run(ShortSlopeDetector(rise_c=0.5), frame),
    )

    # Zero look-ahead check
    day = days[days["date"] == days["date"].iloc[0]].reset_index(drop=True)
    cut = len(day) // 2
    future = day.copy()
    future.loc[cut:, BACK_SENSORS] += 10.0
    future.loc[cut:, "irradiance"] += 400.0
    for make in (lambda: IrradianceStepDetector(100.0), lambda: ShortSlopeDetector(0.5)):
        a1 = stream.run(make(), day)
        a2 = stream.run(make(), future)
        np.testing.assert_array_equal(a1[:cut], a2[:cut])


def test_detection_run_includes_new_baselines_and_per_cause_matched_far(tmp_path):
    days, drivers = synth.generate(seed=5, n_days=10, hard=True)
    fake_logger.write_logger_files(days, tmp_path)
    frame = ingest.detector_frame(ingest.read_logger(tmp_path))
    ev = events.attach_truth(events.label(frame), drivers)

    det = detection.run(frame, ev, seed=5, n_boot=20, log=lambda *a: None)
    assert detection.DG_DT in det["alarms"]
    assert detection.SLOPE in det["alarms"]
    assert "irradiance_step_dg_dt_wm2" in det["tuned"]
    assert "short_slope_2m_C" in det["tuned"]
    assert min(detection.H_GRID) < 0.5  # CUSUM grid extended below old 0.5 boundary

    # Curves carry per-cause lead time and recall
    curves = det["curves"]
    for c in metrics.CAUSES:
        assert f"test_lead_median_min_{c}" in curves.columns
        assert f"test_recall_{c}" in curves.columns

    # Matched false-alarm table split by cause
    mbc = det["matched_by_cause"]
    assert set(mbc["cause"]) == set(metrics.CAUSES)
    assert set(mbc["detector"]) == set(detection.SWEPT)
    assert len(mbc) == len(config.MATCH_FA_PER_DAY) * len(metrics.CAUSES) * len(detection.SWEPT)
    for col in ("test_lead_median_min", "test_lead_median_min_lo", "test_lead_median_min_hi",
                "test_delay_median_min", "test_recall"):
        assert col in mbc.columns

    # Lead-time vs FA Pareto envelope per cause
    env = detection.lead_vs_fa_curves_by_cause(curves)
    assert set(env.columns) >= {"cause", "detector", "FA_per_day", "lead_median_min", "recall"}
    # On irradiance spikes, dG/dt should produce a valid curve point
    assert len(env[(env["cause"] == "irradiance") & (env["detector"] == detection.DG_DT)]) >= 1
