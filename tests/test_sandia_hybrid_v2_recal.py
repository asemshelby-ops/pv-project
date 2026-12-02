"""Unit tests for Experiment B: locally re-calibrated physics (`u0, u1, C`) on Sandia 1-min data."""
import numpy as np

import config
from analysis import (
    sandia_hybrid_v2_recal as exp_b,
    sandia_ingest,
    sandia_spikes,
    sandia_transfer,
)
from tests.test_sandia_real_train import _make_1min_val_days


def test_recompute_thermal_residual_matches_build_features_1min_exact():
    frame = _make_1min_val_days(n_days=4, n_per_day=240, start_date="2020-03-01")
    frame.attrs["site"] = sandia_ingest.DEFAULT_SITE
    X_ref, _ = sandia_transfer.build_features_1min(
        frame, site=sandia_ingest.DEFAULT_SITE,
        model_params={"c": 11500.0, "u0": 28.0, "u1": 5.5},
    )
    d_feat, s_feat, d_all = exp_b.recompute_thermal_residual_1min(
        frame, c=11500.0, u0=28.0, u1=5.5, v_const=config.CUSUM_WIND_CONST,
    )
    idx_d = sandia_transfer.NAMES.index("cusum_d")
    idx_s = sandia_transfer.NAMES.index("cusum_S")
    np.testing.assert_allclose(d_feat, X_ref[:, idx_d], rtol=0, atol=1e-13, equal_nan=True)
    np.testing.assert_allclose(s_feat, X_ref[:, idx_s], rtol=0, atol=1e-13, equal_nan=True)
    assert np.isfinite(d_all).all()

    # Zero-wind inference guarantee: perturbing `wind` must not change recomputed residuals
    frame_pert = frame.copy()
    frame_pert["wind"] = 42.0
    d_p, s_p, _ = exp_b.recompute_thermal_residual_1min(
        frame_pert, c=11500.0, u0=28.0, u1=5.5, v_const=2.8,
    )
    d_o, s_o, _ = exp_b.recompute_thermal_residual_1min(
        frame, c=11500.0, u0=28.0, u1=5.5, v_const=2.8,
    )
    np.testing.assert_array_equal(d_p, d_o)
    np.testing.assert_array_equal(s_p, s_o)


def test_recal_experiment_end_to_end_on_synthetic_days(tmp_path):
    val_f = _make_1min_val_days(n_days=10, n_per_day=240, start_date="2020-03-01")
    test_f = _make_1min_val_days(n_days=6, n_per_day=240, start_date="2020-07-17")
    val_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    test_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    val_e = sandia_spikes.label_1min(val_f, site=sandia_ingest.DEFAULT_SITE)
    test_e = sandia_spikes.label_1min(test_f, site=sandia_ingest.DEFAULT_SITE)

    res = exp_b.run_recal_experiment(
        val_f, val_e, test_f, test_e,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        sizes=(5,),
        seeds=(100, 101),
        out_dir=tmp_path / "exp_b",
        docs_summary=tmp_path / "exp_b_summary.json",
        n_folds=3,
        n_boot=40,
        log=lambda *_: None,
    )
    assert len(res["full_val"]) == 6  # 3 recal variants x 2 eval modes
    assert (tmp_path / "exp_b" / "exp_b_learning_curve_runs.csv").exists()
    assert (tmp_path / "exp_b_summary.json").exists()
    assert (res["fits"]["fit_rmse_c"] <= res["fits"]["fit_rmse_placeholder_c"] + 1e-6).all()
