"""Tests for the zero-retraining Sandia 2020 1-minute transfer evaluation."""
import ctypes
import subprocess

import numpy as np
import pandas as pd
import pytest

import config
from analysis import sandia_ingest, sandia_spikes, sandia_transfer
from data.schema import BACK_SENSORS
from export import run as ex


def _make_1min_frame(n_days=4, n_per_day=240, start_date="2020-05-01"):
    parts = []
    for d in range(n_days):
        date = (pd.Timestamp(start_date) + pd.Timedelta(days=d)).strftime("%Y-%m-%d")
        ts = pd.date_range(f"{date} 08:00:00", periods=n_per_day, freq="1min")
        g = np.full(n_per_day, 800.0)
        ta = np.full(n_per_day, 25.0)
        t = np.full(n_per_day, 42.0)
        # Inject one clear irradiance spike and one wind-lull spike per day
        g[50:60] = 300.0
        k = np.arange(20)
        t[60:80] = 42.0 + 5.5 * (1.0 - np.exp(-k / 6.3))
        t[80:110] = 42.0 + 5.5 * np.exp(-np.arange(30) / 8.0)

        t[140:160] = 42.0 + 4.5 * (1.0 - np.exp(-k / 6.3))
        t[160:190] = 42.0 + 4.5 * np.exp(-np.arange(30) / 8.0)

        df = pd.DataFrame({
            "date": ts.strftime("%Y-%m-%d"),
            "time": ts.strftime("%H:%M:%S"),
            "t_local": ts,
            "T_ambient": ta,
            "irradiance": g,
            "wind": np.full(n_per_day, 2.5),
            "segment": np.full(n_per_day, d, dtype=int),
        })
        for c in BACK_SENSORS:
            df[c] = t
        parts.append(df)
    return pd.concat(parts, ignore_index=True)


def test_frozen_c_model_loads_50_trees_and_handles_nans():
    model = sandia_transfer.FrozenCModel()
    assert len(model.trees) == config.GBT_N_ESTIMATORS
    assert model.feature_names == sandia_transfer.NAMES
    X = np.array([
        [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.8, 22.0, 0.0, 0.0],
        [1.2, 2.5, 4.0, 0.5, 0.6, 1.0, 0.8, 26.0, 2.0, 30.0],
        [np.nan, 0.0, 0.0, 0.0, 0.0, 1.0, 0.8, 22.0, 0.0, 0.0],
    ])
    p = model.predict_proba(X)
    assert np.isfinite(p[0]) and 0.0 <= p[0] <= 1.0
    assert np.isfinite(p[1]) and p[1] > p[0]
    assert np.isnan(p[2])


@pytest.mark.skipif(ex.find_gcc() is None, reason="no gcc")
def test_frozen_c_model_matches_compiled_c_bit_for_bit(tmp_path):
    """Compile export/c/generated/nasim_model_nowind.c and verify FrozenCModel matches to <1e-14."""
    gcc = ex.find_gcc()
    wrapper = tmp_path / "wrap.c"
    wrapper.write_text(
        '#include "nasim.h"\n'
        'void nasim_score_nowind(real *input, real *output);\n'
        '__declspec(dllexport) double score_one(const double *in) {\n'
        '    real x[10], out[2];\n'
        '    for (int i = 0; i < 10; i++) x[i] = (real)in[i];\n'
        '    nasim_score_nowind(x, out);\n'
        '    return (double)out[1];\n'
        '}\n',
        encoding="utf-8",
    )
    dll = tmp_path / "nasim_frozen.dll"
    subprocess.run([
        gcc, "-shared", "-O2", "-std=c99",
        "-Iexport/c", "-Iexport/c/generated",
        str(wrapper), str(sandia_transfer.FROZEN_MODEL_C),
        "-o", str(dll), "-lm",
    ], check=True)

    lib = ctypes.CDLL(str(dll))
    lib.score_one.argtypes = [ctypes.POINTER(ctypes.c_double)]
    lib.score_one.restype = ctypes.c_double

    rng = np.random.default_rng(42)
    X = np.column_stack([
        rng.uniform(-1.0, 3.0, 300),    # rise_2m
        rng.uniform(-1.0, 5.0, 300),    # rise_5m
        rng.uniform(-1.0, 8.0, 300),    # rise_10m
        rng.uniform(-0.5, 2.0, 300),    # g_change_2m
        rng.uniform(0.0, 2.0, 300),     # g_range_10m
        rng.uniform(0.1, 1.3, 300),     # kc
        rng.uniform(0.1, 1.0, 300),     # cos_zenith
        rng.uniform(10.0, 45.0, 300),   # excess_per_g
        rng.uniform(-3.0, 5.0, 300),    # cusum_d
        rng.uniform(0.0, 80.0, 300),    # cusum_S
    ])
    py_p = sandia_transfer.FrozenCModel().predict_proba(X)
    c_p = np.array([lib.score_one(row.ctypes.data_as(ctypes.POINTER(ctypes.c_double))) for row in X])
    assert np.max(np.abs(py_p - c_p)) < 1e-14


def test_1min_features_and_detectors_are_strictly_causal():
    frame = _make_1min_frame(n_days=1, n_per_day=240)
    cut = 120
    future = frame.copy()
    future.loc[cut:, BACK_SENSORS] += 12.0
    future.loc[cut:, "irradiance"] += 500.0

    X1, t1 = sandia_transfer.build_features_1min(frame)
    X2, t2 = sandia_transfer.build_features_1min(future)
    # Warm-up is first 10 samples (0..9 -> NaN, 10 -> first valid)
    assert np.isnan(X1[:10]).all()
    assert np.isfinite(X1[10:]).all()
    np.testing.assert_allclose(X1[:cut], X2[:cut], equal_nan=True)
    np.testing.assert_allclose(t1[:cut], t2[:cut], equal_nan=True)

    seg = frame["segment"].to_numpy()
    model = sandia_transfer.FrozenCModel()
    p1, p2 = model.predict_proba(X1), model.predict_proba(X2)
    for a1, a2 in (
        (sandia_transfer.alarm_rule_1min(X1[:, 2], 2.5, seg),
         sandia_transfer.alarm_rule_1min(X2[:, 2], 2.5, seg)),
        (sandia_transfer.cusum_inc_alarms_1min(t1, seg, 0.12, 1.5),
         sandia_transfer.cusum_inc_alarms_1min(t2, seg, 0.12, 1.5)),
        (sandia_transfer.short_slope_alarms_1min(t1, seg, 0.5),
         sandia_transfer.short_slope_alarms_1min(t2, seg, 0.5)),
        (sandia_transfer.dg_dt_alarms_1min(frame["irradiance"].to_numpy(), seg, 100.0),
         sandia_transfer.dg_dt_alarms_1min(future["irradiance"].to_numpy(), seg, 100.0)),
        (sandia_transfer.alarm_rule_1min(p1, 0.5, seg),
         sandia_transfer.alarm_rule_1min(p2, 0.5, seg)),
    ):
        np.testing.assert_array_equal(a1[:cut], a2[:cut])


def test_cusum_1min_rate_invariance_vs_10s():
    """On a linear ramp of 0.5 degC/min over 10 min, 1-min CUSUM with kappa_1m = 6*kappa_10s
    accumulates the same excess temperature rise as 10-s CUSUM."""
    # Ramp: 10 min flat warm-up then +0.5 degC/min for 10 min
    t_1m = np.concatenate([np.full(15, 30.0), 30.0 + 0.5 * np.arange(1, 15)])
    seg = np.zeros(len(t_1m), dtype=int)
    # kappa_1m = 0.12 degC/min (= 0.02 degC/10s); excess per min = 0.38 degC -> reaches h=1.5 at idx 18,
    # then 10-min silence suppresses alarms until idx 28 (exact 10-min spacing).
    al = sandia_transfer.cusum_inc_alarms_1min(t_1m, seg, kappa_1m=0.12, h=1.5)
    idx = np.flatnonzero(al)
    assert list(idx) == [18, 28]


def test_evaluate_transfer_end_to_end_on_synthetic_1min_days():
    frame = _make_1min_frame(n_days=4, n_per_day=240)
    ev = sandia_spikes.label_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    res = sandia_transfer.evaluate_transfer(frame, ev, n_boot=20, log=lambda *_: None)
    assert set(res["matched"]["detector"]) == set(sandia_transfer.SWEPT_DETECTORS)
    assert set(res["matched_by_cause"]["detector"]) == set(sandia_transfer.SWEPT_DETECTORS)
    assert len(res["frozen_results"]) == 12  # 6 frozen points x 2 splits (test, full)
    assert len(res["feature_changes"]) >= 10


def test_fast_bootstrap_matches_metrics_bootstrap_exactly():
    from analysis import metrics

    frame = _make_1min_frame(n_days=6, n_per_day=240)
    ev = sandia_spikes.label_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    dates = sorted(frame["date"].unique())
    sc = sandia_transfer.Scorer1Min(frame, ev, dates)
    X, t_f = sandia_transfer.build_features_1min(frame)
    seg = frame["segment"].to_numpy()
    a1 = sandia_transfer.alarm_rule_1min(X[:, 2], 2.5, seg)
    a2 = sandia_transfer.short_slope_alarms_1min(t_f, seg, 0.5)
    _, tbl1, m1 = sc(a1)
    _, tbl2, m2 = sc(a2)

    keys = ("F1", "recall", "precision", "FA_per_day", "lead_median_min",
            "delay_median_min", "lead_median_min_irradiance", "recall_non_irradiance")
    ref = metrics.bootstrap(tbl1, m1, keys=keys, n=100, seed=7)
    fast = sandia_transfer.fast_bootstrap(tbl1, m1, keys=keys, n=100, seed=7)
    for k in keys:
        np.testing.assert_allclose(fast[k], ref[k], atol=1e-12, equal_nan=True)

    d_ref = metrics.bootstrap_difference((tbl1, m1), (tbl2, m2), keys=("F1", "lead_median_min", "recall"),
                                         n=100, seed=11)
    d_fast = sandia_transfer.fast_bootstrap_difference((tbl1, m1), (tbl2, m2),
                                                       keys=("F1", "lead_median_min", "recall"),
                                                       n=100, seed=11)
    for k in ("F1", "lead_median_min", "recall"):
        np.testing.assert_allclose(d_fast[k], d_ref[k], atol=1e-12, equal_nan=True)
