"""Unit tests for Experiment C: 6-channel Physics-informed GRU (causality, zero-wind, gradients)."""
import numpy as np

from analysis import (
    dl_models,
    sandia_hybrid_v2_gru as exp_c,
    sandia_ingest,
    sandia_spikes,
    sandia_transfer,
)
from tests.test_sandia_real_train import _make_1min_val_days


def test_physics_windows_exact_cusum_d_causal_and_zero_wind():
    frame = _make_1min_val_days(n_days=3, n_per_day=240, start_date="2020-03-01")
    frame.attrs["site"] = sandia_ingest.DEFAULT_SITE

    win5, v5 = dl_models.build_causal_windows_1min(frame, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    win6, v6 = exp_c.build_causal_windows_physics_1min(frame, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    X10, _ = sandia_transfer.build_features_1min(frame, site=sandia_ingest.DEFAULT_SITE)

    assert win6.shape == (len(frame), 11, 6)
    np.testing.assert_array_equal(v6, v5)
    np.testing.assert_array_equal(win6[v6, :, :5], win5[v5])

    # Last step of channel 5 matches build_features_1min cusum_d to float32 precision
    idx_d = sandia_transfer.NAMES.index("cusum_d")
    np.testing.assert_allclose(win6[v6, -1, 5], X10[v6, idx_d], rtol=1e-5, atol=1e-5)

    # Zero-wind guarantee
    frame_w = frame.copy()
    frame_w["wind"] = 99.0
    win6_w, v6_w = exp_c.build_causal_windows_physics_1min(frame_w, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    np.testing.assert_array_equal(v6_w, v6)
    np.testing.assert_array_equal(win6_w[v6], win6[v6])

    # Strict causality: mutating future rows (> idx) must not change window at idx
    idx = 50
    frame_fut = frame.copy()
    frame_fut.loc[idx + 1:, ["T1", "T2", "T3", "T4", "T5", "irradiance"]] += 15.0
    win6_f, _ = exp_c.build_causal_windows_physics_1min(frame_fut, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    np.testing.assert_array_equal(win6_f[idx], win6[idx])


def test_gru_6ch_analytical_gradient_check():
    rng = np.random.default_rng(7)
    X = rng.normal(0.0, 1.0, size=(8, 11, 6))
    y = rng.integers(0, 2, size=(8,)).astype(np.float64)
    net = dl_models.CausalGRUNet(in_ch=6, hidden_dim=6, head_dim=5, seed=3, dtype=np.float64)
    _, grads = net.forward_loss_and_grads(X, y, pos_weight=2.0)

    eps = 1e-6
    for name, arr, _ in net.param_specs():
        g = grads[name]
        flat = arr.reshape(-1)
        g_flat = g.reshape(-1)
        for idx in range(min(4, flat.size)):
            orig = flat[idx]
            flat[idx] = orig + eps
            lp, _ = dl_models._weighted_bce_loss_and_grad(net.forward(X), y, pos_weight=2.0)
            flat[idx] = orig - eps
            lm, _ = dl_models._weighted_bce_loss_and_grad(net.forward(X), y, pos_weight=2.0)
            flat[idx] = orig
            num = (lp - lm) / (2.0 * eps)
            assert abs(num - g_flat[idx]) < 1e-6, f"grad mismatch in {name}[{idx}]: {num} vs {g_flat[idx]}"


def test_exp_c_end_to_end_synthetic(tmp_path):
    val_f = _make_1min_val_days(n_days=8, n_per_day=240, start_date="2020-03-01")
    test_f = _make_1min_val_days(n_days=4, n_per_day=240, start_date="2020-07-17")
    val_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    test_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    val_e = sandia_spikes.label_1min(val_f, site=sandia_ingest.DEFAULT_SITE)
    test_e = sandia_spikes.label_1min(test_f, site=sandia_ingest.DEFAULT_SITE)

    res = exp_c.run_gru_experiment(
        val_f, val_e, test_f, test_e,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path / "exp_c",
        docs_summary=tmp_path / "exp_c_summary.json",
        seeds=(0, 1),
        small_sizes=(5,),
        small_seeds=(100,),
        epochs=2,
        batch_size=128,
        patience=2,
        n_folds=3,
        n_boot=30,
        workers=1,
        resume=False,
        raw_5seed_cache=None,
        log=lambda *_: None,
    )
    assert len(res["summary_df"]) == 4  # 2 models x 2 eval modes
    assert len(res["small_runs"]) > 0
    assert (tmp_path / "exp_c_summary.json").exists()
