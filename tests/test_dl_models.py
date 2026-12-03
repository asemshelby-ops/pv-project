"""Tests for Step C2: zero-wind causality and finite-difference gradient verification (< 1e-6)."""
import numpy as np

from analysis import dl_models, sandia_ingest
from tests.test_sandia_real_train import _make_1min_val_days


def _check_gradients(net, X, y, pos_weight=2.0, eps=1e-7, tol=1e-7, max_checks_per_param=6):
    rng = np.random.default_rng(42)
    # Small non-zero bias offset avoids sitting on exact ReLU kinks (pre == 0.0) on zero-padded steps
    for _, arr, is_w in net.param_specs():
        if not is_w:
            arr[...] = rng.normal(0.05, 0.05, size=arr.shape)
    _, grads = net.forward_loss_and_grads(X, y, pos_weight=pos_weight)
    for name, arr, _ in net.param_specs():
        g_ana = grads[name]
        assert g_ana.shape == arr.shape, name
        flat = arr.reshape(-1)
        g_flat = g_ana.reshape(-1)
        n_pick = min(len(flat), max_checks_per_param)
        idxs = rng.choice(len(flat), size=n_pick, replace=False)
        for idx in idxs:
            orig = float(flat[idx])
            flat[idx] = orig + eps
            lp, _ = net.forward_loss_and_grads(X, y, pos_weight=pos_weight)
            flat[idx] = orig - eps
            lm, _ = net.forward_loss_and_grads(X, y, pos_weight=pos_weight)
            flat[idx] = orig
            g_num = (lp - lm) / (2.0 * eps)
            rel = abs(g_num - float(g_flat[idx])) / max(1.0, abs(g_num), abs(float(g_flat[idx])))
            assert rel < tol, f"{name}[{idx}]: analytical={g_flat[idx]} vs numerical={g_num} (rel={rel})"


def test_causal_windows_are_strictly_causal_and_wind_independent():
    frame = _make_1min_val_days(n_days=2, n_per_day=240, start_date="2020-04-01")
    w0, v0 = dl_models.build_causal_windows_1min(frame, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    assert w0.shape == (len(frame), 11, 5)
    assert v0[:10].sum() == 0 and v0[10:240].all()

    # Perturbing wind everywhere must leave windows BIT-IDENTICAL
    f_wind = frame.copy()
    f_wind["wind"] = 777.0
    ww, vw = dl_models.build_causal_windows_1min(f_wind, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    np.testing.assert_array_equal(v0, vw)
    np.testing.assert_array_equal(w0[v0], ww[vw])

    # Perturbing future rows (t >= 60) must NOT change any window at t < 60
    f_fut = frame.copy()
    f_fut.loc[60:, "irradiance"] = 1500.0
    f_fut.loc[60:, "T_ambient"] = 60.0
    wf, vf = dl_models.build_causal_windows_1min(f_fut, lookback_min=10, site=sandia_ingest.DEFAULT_SITE)
    np.testing.assert_array_equal(v0[:60], vf[:60])
    np.testing.assert_array_equal(w0[:60][v0[:60]], wf[:60][vf[:60]])


def test_all_dl_architectures_pass_finite_difference_gradient_check():
    rng = np.random.default_rng(123)
    y = rng.integers(0, 2, size=8).astype(np.float64)

    # 1. MLPNet
    X_tab = rng.normal(size=(8, 10))
    mlp = dl_models.MLPNet(in_dim=10, hidden=(12, 8), seed=1, dtype=np.float64)
    _check_gradients(mlp, X_tab, y, pos_weight=2.5)

    # 2. CausalConv1DNet (standard 10-min)
    X_seq11 = rng.normal(size=(8, 11, 5))
    cnn = dl_models.CausalConv1DNet(
        in_ch=5, channels=(6, 6, 6), kernel_size=3, dilations=(1, 1, 1), head_dim=8, seed=2, dtype=np.float64
    )
    _check_gradients(cnn, X_seq11, y, pos_weight=2.5)

    # 3. Dilated CausalConv1DNet (30-min)
    X_seq31 = rng.normal(size=(6, 31, 5))
    dcnn = dl_models.CausalConv1DNet(
        in_ch=5, channels=(6, 6, 6), kernel_size=3, dilations=(1, 2, 4), head_dim=8, seed=3, dtype=np.float64
    )
    _check_gradients(dcnn, X_seq31, y[:6], pos_weight=1.0)

    # 4. CausalGRUNet
    gru = dl_models.CausalGRUNet(in_ch=5, hidden_dim=8, head_dim=6, seed=4, dtype=np.float64)
    _check_gradients(gru, X_seq11, y, pos_weight=2.5)


def test_dl_training_converges_on_separable_synthetic_data():
    rng = np.random.default_rng(9)
    n = 800
    X = rng.normal(size=(n, 11, 5)).astype(np.float32)
    # Positive signal: local temperature ramp at end of window (inside causal receptive field)
    y = (X[:, -1, 0] + X[:, -2, 0] - X[:, -4, 0] > 0.8).astype(np.float32)
    for net in (
        dl_models.CausalConv1DNet(in_ch=5, channels=(12, 12, 12), kernel_size=3, dilations=(1, 2, 2), head_dim=12, seed=0),
        dl_models.CausalGRUNet(in_ch=5, hidden_dim=12, head_dim=12, seed=0),
    ):
        info = dl_models.train_network(
            net, X[:640], y[:640], X[640:], y[640:],
            weighting="none", epochs=20, batch_size=32, lr=5e-3, patience=6, seed=0,
        )
        p = net.predict_proba(X[640:])
        acc = float(((p >= 0.5) == (y[640:] > 0.5)).mean())
        assert info["best_epoch"] >= 1
        assert acc > 0.80, f"expected convergence on separable sequence data, got acc={acc}"
