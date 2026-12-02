"""PC-only deep-learning architectures (MLP, Causal 1D-CNN, Dilated 1D-CNN, Causal GRU)
for the Sandia 2020 secondary benchmark (docs/PREREGISTRATION.md §12).

Implemented in pure vectorized NumPy/BLAS with exact analytical backpropagation,
AdamW weight decay, cosine learning-rate scheduling, and inner-fold early stopping:
  * zero extra third-party dependencies (keeps Python 3.14 / numpy 2.5 environment intact),
  * fully deterministic given `seed`,
  * verified against central finite-difference gradients to < 1e-6 in tests/test_dl_models.py,
  * strictly PC-only (nothing is exported to C or integrated into firmware).
"""
import math
import time

import numpy as np
import pandas as pd

from analysis import sandia_ingest, sandia_spikes
from data.schema import BACK_SENSORS

RAW_CHANNEL_NAMES = ("dT_win", "T_excess", "dT_1m", "G_poa", "cos_zenith")


def build_causal_windows_1min(frame, lookback_min=10, site=None):
    """Build strictly causal, zero-wind 1-minute sensor windows of shape `(N, L, 5)`.

    `L = lookback_min + 1`. Reset cleanly at every `segment` boundary so no sample
    ever crosses a gap or looks into the future. Wind is never read.
    Returns `(windows_f32, valid_mask)` where `valid_mask[i]` is True iff row `i`
    has `>= lookback_min` valid preceding 1-min steps in the same segment and all
    values in its window are finite.
    """
    site = site or frame.attrs.get("site") or sandia_ingest.DEFAULT_SITE
    n = len(frame)
    L = int(lookback_min) + 1
    win = np.full((n, L, len(RAW_CHANNEL_NAMES)), np.nan, dtype=np.float32)
    valid = np.zeros(n, dtype=bool)
    if n == 0:
        return win, valid

    t_mod = frame[BACK_SENSORS].mean(axis=1).to_numpy(dtype=np.float64)
    t_amb = frame["T_ambient"].to_numpy(dtype=np.float64)
    g_poa = frame["irradiance"].to_numpy(dtype=np.float64)
    seg = frame["segment"].to_numpy()

    ts = pd.to_datetime(frame["t_local"])
    doy = ts.dt.day_of_year.to_numpy(dtype=int)
    minute = (ts.dt.hour * 60.0 + ts.dt.minute + ts.dt.second / 60.0).to_numpy(dtype=np.float64)
    cos_z = np.empty(n, dtype=np.float64)
    for i in range(n):
        cz, _ = sandia_spikes.solar_angles_site(int(doy[i]), float(minute[i]), site=site)
        cos_z[i] = cz

    t_exc = t_mod - t_amb
    # Find contiguous segment spans
    splits = np.flatnonzero(seg[1:] != seg[:-1]) + 1
    starts = np.concatenate(([0], splits))
    ends = np.concatenate((splits, [n]))

    for s, e in zip(starts, ends):
        m = e - s
        if m < L:
            continue
        ts_seg = t_mod[s:e]
        dt1_seg = np.zeros(m, dtype=np.float64)
        dt1_seg[1:] = ts_seg[1:] - ts_seg[:-1]
        base_ch = np.stack([
            ts_seg,          # raw T_mod (will subtract window start below)
            t_exc[s:e],
            dt1_seg,
            g_poa[s:e],
            cos_z[s:e],
        ], axis=1)  # (m, 5)

        # Sliding window view: (m - L + 1, 5, L) -> transpose to (m - L + 1, L, 5)
        sw = np.lib.stride_tricks.sliding_window_view(base_ch, window_shape=L, axis=0)
        sw = np.transpose(sw, (0, 2, 1)).copy()
        # Channel 0: window-relative temperature change T_mod(tau) - T_mod(t - lookback)
        sw[:, :, 0] -= sw[:, 0:1, 0]
        fin = np.isfinite(sw).all(axis=(1, 2))
        dst_s = s + L - 1
        win[dst_s:e] = sw.astype(np.float32)
        valid[dst_s:e] = fin

    return win, valid


def fit_scaler(X, mask=None):
    """Fit zero-mean unit-std scaler strictly on training rows (supports 2D or 3D tensors)."""
    arr = X if mask is None else X[mask]
    if arr.ndim == 2:
        mean = np.mean(arr, axis=0, dtype=np.float64).astype(np.float32)
        std = np.std(arr, axis=0, dtype=np.float64).astype(np.float32)
    elif arr.ndim == 3:
        mean = np.mean(arr, axis=(0, 1), keepdims=True, dtype=np.float64).astype(np.float32)
        std = np.std(arr, axis=(0, 1), keepdims=True, dtype=np.float64).astype(np.float32)
    else:
        raise ValueError(f"unsupported ndim: {arr.ndim}")
    std = np.where(std < 1e-6, 1.0, std).astype(np.float32)
    return mean, std


def apply_scaler(X, mean, std):
    return ((X - mean) / std).astype(np.float32, copy=False)


def _sigmoid(z):
    z = np.clip(z, -40.0, 40.0)
    return 1.0 / (1.0 + np.exp(-z))


def _weighted_bce_loss_and_grad(logits, y, pos_weight=1.0):
    """Numerically stable weighted binary cross-entropy loss and `dL/dlogits`."""
    z = logits.reshape(-1)
    yt = y.reshape(-1)
    w = np.where(yt > 0.5, pos_weight, 1.0).astype(z.dtype)
    # softplus(z) - y * z = max(z, 0) - y*z + log(1 + exp(-|z|))
    loss_vec = np.maximum(z, 0.0) - yt * z + np.log1p(np.exp(-np.abs(z)))
    loss = float(np.mean(w * loss_vec))
    p = _sigmoid(z)
    dz = (w * (p - yt)) / float(len(z))
    return loss, dz.reshape(logits.shape)


class _BaseNet:
    """Base interface for NumPy neural nets supporting AdamW + gradient checking."""

    def param_specs(self):
        """Return list of `(name, array, is_weight_for_decay)`."""
        raise NotImplementedError

    def n_params(self):
        return int(sum(arr.size for _, arr, _ in self.param_specs()))

    def weight_bytes_f32(self):
        return self.n_params() * 4

    def clone_weights(self):
        return {name: arr.copy() for name, arr, _ in self.param_specs()}

    def load_weights(self, state):
        for name, arr, _ in self.param_specs():
            arr[...] = state[name]

    def forward(self, X):
        raise NotImplementedError

    def forward_loss_and_grads(self, X, y, pos_weight=1.0):
        raise NotImplementedError

    def predict_proba(self, X, batch_size=2048):
        n = len(X)
        out = np.empty(n, dtype=np.float64)
        for s in range(0, n, batch_size):
            logits = self.forward(X[s:s + batch_size]).reshape(-1)
            out[s:s + batch_size] = _sigmoid(logits.astype(np.float64))
        return out


class MLPNet(_BaseNet):
    """3-hidden-layer ReLU MLP for tabular features (`10 -> 64 -> 64 -> 32 -> 1`)."""

    def __init__(self, in_dim, hidden=(64, 64, 32), seed=0, dtype=np.float32):
        rng = np.random.default_rng(seed)
        dims = [int(in_dim)] + [int(h) for h in hidden] + [1]
        self.dtype = dtype
        self.W = []
        self.b = []
        for i in range(len(dims) - 1):
            fan_in, fan_out = dims[i], dims[i + 1]
            scale = math.sqrt(2.0 / fan_in) if i < len(dims) - 2 else math.sqrt(1.0 / fan_in)
            self.W.append((rng.normal(0.0, scale, size=(fan_in, fan_out))).astype(dtype))
            self.b.append(np.zeros(fan_out, dtype=dtype))

    def param_specs(self):
        out = []
        for i, (w, b) in enumerate(zip(self.W, self.b)):
            out.append((f"W{i}", w, True))
            out.append((f"b{i}", b, False))
        return out

    def forward(self, X):
        h = np.asarray(X, dtype=self.dtype)
        for i in range(len(self.W) - 1):
            h = np.maximum(0.0, h @ self.W[i] + self.b[i])
        return h @ self.W[-1] + self.b[-1]

    def forward_loss_and_grads(self, X, y, pos_weight=1.0):
        h = np.asarray(X, dtype=self.dtype)
        acts = [h]
        masks = []
        for i in range(len(self.W) - 1):
            pre = h @ self.W[i] + self.b[i]
            m = pre > 0.0
            h = np.where(m, pre, 0.0)
            masks.append(m)
            acts.append(h)
        logits = h @ self.W[-1] + self.b[-1]
        loss, dh = _weighted_bce_loss_and_grad(logits, np.asarray(y, dtype=self.dtype), pos_weight)

        grads = {}
        n_layers = len(self.W)
        for i in range(n_layers - 1, -1, -1):
            grads[f"W{i}"] = acts[i].T @ dh
            grads[f"b{i}"] = np.sum(dh, axis=0)
            if i > 0:
                dh = (dh @ self.W[i].T) * masks[i - 1]
        return loss, grads


class CausalConv1DNet(_BaseNet):
    """3-layer strictly causal (optionally dilated) 1D CNN with [last, max, mean] pooling."""

    def __init__(self, in_ch=5, channels=(24, 24, 24), kernel_size=3,
                 dilations=(1, 1, 1), head_dim=32, seed=0, dtype=np.float32):
        rng = np.random.default_rng(seed)
        self.dtype = dtype
        self.kernel_size = int(kernel_size)
        self.dilations = tuple(int(d) for d in dilations)
        assert len(channels) == len(self.dilations)
        ch_seq = [int(in_ch)] + [int(c) for c in channels]

        self.conv_W = []
        self.conv_b = []
        for i in range(len(channels)):
            fan_in = ch_seq[i] * self.kernel_size
            scale = math.sqrt(2.0 / fan_in)
            self.conv_W.append(rng.normal(0.0, scale, size=(ch_seq[i + 1], fan_in)).astype(dtype))
            self.conv_b.append(np.zeros(ch_seq[i + 1], dtype=dtype))

        pool_dim = 3 * ch_seq[-1]
        self.fc1_W = rng.normal(0.0, math.sqrt(2.0 / pool_dim), size=(pool_dim, int(head_dim))).astype(dtype)
        self.fc1_b = np.zeros(int(head_dim), dtype=dtype)
        self.fc2_W = rng.normal(0.0, math.sqrt(1.0 / int(head_dim)), size=(int(head_dim), 1)).astype(dtype)
        self.fc2_b = np.zeros(1, dtype=dtype)

    def param_specs(self):
        out = []
        for i, (w, b) in enumerate(zip(self.conv_W, self.conv_b)):
            out.append((f"cW{i}", w, True))
            out.append((f"cb{i}", b, False))
        out += [
            ("fc1_W", self.fc1_W, True), ("fc1_b", self.fc1_b, False),
            ("fc2_W", self.fc2_W, True), ("fc2_b", self.fc2_b, False),
        ]
        return out

    def _conv_forward(self, x, W, b, dilation):
        B, L, C_in = x.shape
        K = self.kernel_size
        pad = dilation * (K - 1)
        xp = np.zeros((B, L + pad, C_in), dtype=self.dtype)
        xp[:, pad:, :] = x
        # Build (B, L, K, C_in) causally: offset ki=0..K-1 covers [pad - (K-1-ki)*d ..]
        cols = np.empty((B, L, K, C_in), dtype=self.dtype)
        for ki in range(K):
            s = ki * dilation
            cols[:, :, ki, :] = xp[:, s:s + L, :]
        cols_2d = cols.reshape(B * L, K * C_in)
        out = (cols_2d @ W.T + b).reshape(B, L, W.shape[0])
        return out, cols_2d

    def _conv_backward(self, dout, cols_2d, W, B, L, C_in, dilation):
        K = self.kernel_size
        pad = dilation * (K - 1)
        dout_2d = dout.reshape(B * L, W.shape[0])
        dW = dout_2d.T @ cols_2d
        db = np.sum(dout_2d, axis=0)
        dcols = (dout_2d @ W).reshape(B, L, K, C_in)
        dxp = np.zeros((B, L + pad, C_in), dtype=self.dtype)
        for ki in range(K):
            s = ki * dilation
            dxp[:, s:s + L, :] += dcols[:, :, ki, :]
        return dxp[:, pad:, :], dW, db

    def forward(self, X):
        h = np.asarray(X, dtype=self.dtype)
        for w, b, dil in zip(self.conv_W, self.conv_b, self.dilations):
            pre, _ = self._conv_forward(h, w, b, dil)
            h = np.maximum(0.0, pre)
        p_last = h[:, -1, :]
        p_max = np.max(h, axis=1)
        p_mean = np.mean(h, axis=1)
        feat = np.concatenate([p_last, p_max, p_mean], axis=1)
        h1 = np.maximum(0.0, feat @ self.fc1_W + self.fc1_b)
        return h1 @ self.fc2_W + self.fc2_b

    def forward_loss_and_grads(self, X, y, pos_weight=1.0):
        h = np.asarray(X, dtype=self.dtype)
        B, L, _ = h.shape
        caches = []
        for w, b, dil in zip(self.conv_W, self.conv_b, self.dilations):
            c_in = h.shape[2]
            pre, cols_2d = self._conv_forward(h, w, b, dil)
            mask = pre > 0.0
            h = np.where(mask, pre, 0.0)
            caches.append((cols_2d, mask, c_in, dil))

        C_last = h.shape[2]
        p_last = h[:, -1, :]
        arg_max = np.argmax(h, axis=1)  # (B, C_last)
        p_max = np.take_along_axis(h, arg_max[:, None, :], axis=1)[:, 0, :]
        p_mean = np.mean(h, axis=1)
        feat = np.concatenate([p_last, p_max, p_mean], axis=1)

        pre1 = feat @ self.fc1_W + self.fc1_b
        m1 = pre1 > 0.0
        h1 = np.where(m1, pre1, 0.0)
        logits = h1 @ self.fc2_W + self.fc2_b

        loss, dlog = _weighted_bce_loss_and_grad(logits, np.asarray(y, dtype=self.dtype), pos_weight)
        grads = {
            "fc2_W": h1.T @ dlog,
            "fc2_b": np.sum(dlog, axis=0),
        }
        dh1 = (dlog @ self.fc2_W.T) * m1
        grads["fc1_W"] = feat.T @ dh1
        grads["fc1_b"] = np.sum(dh1, axis=0)
        dfeat = dh1 @ self.fc1_W.T

        d_last = dfeat[:, :C_last]
        d_max = dfeat[:, C_last:2 * C_last]
        d_mean = dfeat[:, 2 * C_last:]

        dh = np.broadcast_to(d_mean[:, None, :] / float(L), (B, L, C_last)).copy()
        dh[:, -1, :] += d_last
        # Route max-pool gradient cleanly to argmax indices
        b_idx = np.arange(B)[:, None]
        c_idx = np.arange(C_last)[None, :]
        dh[b_idx, arg_max, c_idx] += d_max

        for i in range(len(self.conv_W) - 1, -1, -1):
            cols_2d, mask, c_in, dil = caches[i]
            dpre = dh * mask
            dh, dW, db = self._conv_backward(dpre, cols_2d, self.conv_W[i], B, L, c_in, dil)
            grads[f"cW{i}"] = dW
            grads[f"cb{i}"] = db
        return loss, grads


class CausalGRUNet(_BaseNet):
    """Single-layer strictly causal GRU (`C -> H`) with [h_last, max_pool(h)] MLP head."""

    def __init__(self, in_ch=5, hidden_dim=32, head_dim=32, seed=0, dtype=np.float32):
        rng = np.random.default_rng(seed)
        self.dtype = dtype
        self.in_ch = int(in_ch)
        self.H = int(hidden_dim)
        sx = math.sqrt(1.0 / self.in_ch)
        sh = math.sqrt(1.0 / self.H)

        # Separate gate matrices for maximum clarity & exact BPTT
        self.W_xz = rng.normal(0.0, sx, size=(self.in_ch, self.H)).astype(dtype)
        self.W_hz = rng.normal(0.0, sh, size=(self.H, self.H)).astype(dtype)
        self.b_z = np.zeros(self.H, dtype=dtype)

        self.W_xr = rng.normal(0.0, sx, size=(self.in_ch, self.H)).astype(dtype)
        self.W_hr = rng.normal(0.0, sh, size=(self.H, self.H)).astype(dtype)
        self.b_r = np.zeros(self.H, dtype=dtype)

        self.W_xn = rng.normal(0.0, sx, size=(self.in_ch, self.H)).astype(dtype)
        self.W_hn = rng.normal(0.0, sh, size=(self.H, self.H)).astype(dtype)
        self.b_n = np.zeros(self.H, dtype=dtype)

        pool_dim = 2 * self.H
        self.fc1_W = rng.normal(0.0, math.sqrt(2.0 / pool_dim), size=(pool_dim, int(head_dim))).astype(dtype)
        self.fc1_b = np.zeros(int(head_dim), dtype=dtype)
        self.fc2_W = rng.normal(0.0, math.sqrt(1.0 / int(head_dim)), size=(int(head_dim), 1)).astype(dtype)
        self.fc2_b = np.zeros(1, dtype=dtype)

    def param_specs(self):
        return [
            ("W_xz", self.W_xz, True), ("W_hz", self.W_hz, True), ("b_z", self.b_z, False),
            ("W_xr", self.W_xr, True), ("W_hr", self.W_hr, True), ("b_r", self.b_r, False),
            ("W_xn", self.W_xn, True), ("W_hn", self.W_hn, True), ("b_n", self.b_n, False),
            ("fc1_W", self.fc1_W, True), ("fc1_b", self.fc1_b, False),
            ("fc2_W", self.fc2_W, True), ("fc2_b", self.fc2_b, False),
        ]

    def _run_gru(self, X):
        B, L, _ = X.shape
        H = self.H
        h_seq = np.empty((B, L, H), dtype=self.dtype)
        z_seq = np.empty((B, L, H), dtype=self.dtype)
        r_seq = np.empty((B, L, H), dtype=self.dtype)
        n_seq = np.empty((B, L, H), dtype=self.dtype)
        h_prev = np.zeros((B, H), dtype=self.dtype)

        # Precompute input projections across all time steps in 3 fast BLAS calls
        xz = X @ self.W_xz + self.b_z
        xr = X @ self.W_xr + self.b_r
        xn = X @ self.W_xn + self.b_n

        for t in range(L):
            z_t = _sigmoid(xz[:, t, :] + h_prev @ self.W_hz)
            r_t = _sigmoid(xr[:, t, :] + h_prev @ self.W_hr)
            n_t = np.tanh(xn[:, t, :] + (r_t * h_prev) @ self.W_hn)
            h_t = (1.0 - z_t) * n_t + z_t * h_prev
            z_seq[:, t, :] = z_t
            r_seq[:, t, :] = r_t
            n_seq[:, t, :] = n_t
            h_seq[:, t, :] = h_t
            h_prev = h_t
        return h_seq, z_seq, r_seq, n_seq

    def forward(self, X):
        X = np.asarray(X, dtype=self.dtype)
        h_seq, _, _, _ = self._run_gru(X)
        feat = np.concatenate([h_seq[:, -1, :], np.max(h_seq, axis=1)], axis=1)
        h1 = np.maximum(0.0, feat @ self.fc1_W + self.fc1_b)
        return h1 @ self.fc2_W + self.fc2_b

    def forward_loss_and_grads(self, X, y, pos_weight=1.0):
        X = np.asarray(X, dtype=self.dtype)
        B, L, _ = X.shape
        H = self.H
        h_seq, z_seq, r_seq, n_seq = self._run_gru(X)

        arg_max = np.argmax(h_seq, axis=1)
        p_max = np.take_along_axis(h_seq, arg_max[:, None, :], axis=1)[:, 0, :]
        feat = np.concatenate([h_seq[:, -1, :], p_max], axis=1)

        pre1 = feat @ self.fc1_W + self.fc1_b
        m1 = pre1 > 0.0
        h1 = np.where(m1, pre1, 0.0)
        logits = h1 @ self.fc2_W + self.fc2_b
        loss, dlog = _weighted_bce_loss_and_grad(logits, np.asarray(y, dtype=self.dtype), pos_weight)

        grads = {
            "fc2_W": h1.T @ dlog,
            "fc2_b": np.sum(dlog, axis=0),
        }
        dh1 = (dlog @ self.fc2_W.T) * m1
        grads["fc1_W"] = feat.T @ dh1
        grads["fc1_b"] = np.sum(dh1, axis=0)
        dfeat = dh1 @ self.fc1_W.T

        dh_seq = np.zeros((B, L, H), dtype=self.dtype)
        dh_seq[:, -1, :] += dfeat[:, :H]
        dh_seq[np.arange(B)[:, None], arg_max, np.arange(H)[None, :]] += dfeat[:, H:]

        dW_xz = np.zeros_like(self.W_xz)
        dW_hz = np.zeros_like(self.W_hz)
        db_z = np.zeros_like(self.b_z)
        dW_xr = np.zeros_like(self.W_xr)
        dW_hr = np.zeros_like(self.W_hr)
        db_r = np.zeros_like(self.b_r)
        dW_xn = np.zeros_like(self.W_xn)
        dW_hn = np.zeros_like(self.W_hn)
        db_n = np.zeros_like(self.b_n)

        dh_next = np.zeros((B, H), dtype=self.dtype)
        zeros_h = np.zeros((B, H), dtype=self.dtype)

        for t in range(L - 1, -1, -1):
            dh = dh_seq[:, t, :] + dh_next
            h_prev = h_seq[:, t - 1, :] if t > 0 else zeros_h
            z_t = z_seq[:, t, :]
            r_t = r_seq[:, t, :]
            n_t = n_seq[:, t, :]
            x_t = X[:, t, :]

            # h_t = (1 - z_t) * n_t + z_t * h_prev
            dz = dh * (h_prev - n_t)
            dn = dh * (1.0 - z_t)
            dh_prev_direct = dh * z_t

            # n_t = tanh(x_t W_xn + (r_t * h_prev) W_hn + b_n)
            dun = dn * (1.0 - n_t * n_t)
            rh = r_t * h_prev
            dW_xn += x_t.T @ dun
            dW_hn += rh.T @ dun
            db_n += np.sum(dun, axis=0)
            drh = dun @ self.W_hn.T
            dr = drh * h_prev
            dh_prev_from_n = drh * r_t

            # r_t = sigmoid(x_t W_xr + h_prev W_hr + b_r)
            dur = dr * r_t * (1.0 - r_t)
            dW_xr += x_t.T @ dur
            dW_hr += h_prev.T @ dur
            db_r += np.sum(dur, axis=0)
            dh_prev_from_r = dur @ self.W_hr.T

            # z_t = sigmoid(x_t W_xz + h_prev W_hz + b_z)
            duz = dz * z_t * (1.0 - z_t)
            dW_xz += x_t.T @ duz
            dW_hz += h_prev.T @ duz
            db_z += np.sum(duz, axis=0)
            dh_prev_from_z = duz @ self.W_hz.T

            dh_next = dh_prev_direct + dh_prev_from_n + dh_prev_from_r + dh_prev_from_z

        grads.update({
            "W_xz": dW_xz, "W_hz": dW_hz, "b_z": db_z,
            "W_xr": dW_xr, "W_hr": dW_hr, "b_r": db_r,
            "W_xn": dW_xn, "W_hn": dW_hn, "b_n": db_n,
        })
        return loss, grads


def train_network(net, X_train, y_train, X_val_es=None, y_val_es=None,
                  weighting="none", epochs=25, batch_size=512, lr=2e-3,
                  weight_decay=1e-4, patience=5, max_grad_norm=5.0, seed=0):
    """Train a `_BaseNet` with AdamW, cosine LR decay, and optional inner early stopping."""
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    n = len(X_train)
    y_f = np.asarray(y_train, dtype=np.float32)
    n_pos = int((y_f > 0.5).sum())
    ratio = (n - n_pos) / max(n_pos, 1)
    if weighting == "none":
        pos_w = 1.0
    elif weighting == "sqrt":
        pos_w = float(math.sqrt(ratio))
    else:
        raise ValueError(f"unsupported weighting: {weighting!r}")

    specs = net.param_specs()
    m_state = {name: np.zeros_like(arr) for name, arr, _ in specs}
    v_state = {name: np.zeros_like(arr) for name, arr, _ in specs}
    beta1, beta2, eps = 0.9, 0.999, 1e-8
    step = 0

    best_val_loss = float("inf")
    best_epoch = int(epochs)
    best_weights = net.clone_weights()
    wait = 0
    history = []

    for ep in range(1, int(epochs) + 1):
        # Cosine annealing from `lr` down to `0.05 * lr`
        lr_ep = lr * (0.05 + 0.95 * 0.5 * (1.0 + math.cos(math.pi * (ep - 1) / max(epochs, 1))))
        perm = rng.permutation(n)
        ep_loss = 0.0
        n_batches = 0

        for s in range(0, n, batch_size):
            idx = perm[s:s + batch_size]
            xb = X_train[idx]
            yb = y_f[idx]
            loss, grads = net.forward_loss_and_grads(xb, yb, pos_weight=pos_w)
            ep_loss += loss
            n_batches += 1

            # Global gradient norm clip
            if max_grad_norm is not None:
                gnorm = math.sqrt(sum(float(np.sum(g * g)) for g in grads.values()))
                if gnorm > max_grad_norm:
                    scale = max_grad_norm / (gnorm + 1e-12)
                    for k in grads:
                        grads[k] = grads[k] * scale

            step += 1
            b1_corr = 1.0 - beta1 ** step
            b2_corr = 1.0 - beta2 ** step
            for name, arr, decay in specs:
                g = grads[name]
                m = m_state[name]
                v = v_state[name]
                m *= beta1
                m += (1.0 - beta1) * g
                v *= beta2
                v += (1.0 - beta2) * (g * g)
                m_hat = m / b1_corr
                v_hat = v / b2_corr
                if decay and weight_decay > 0.0:
                    arr *= (1.0 - lr_ep * weight_decay)
                arr -= lr_ep * m_hat / (np.sqrt(v_hat) + eps)

        train_loss = ep_loss / max(n_batches, 1)
        val_loss = None
        if X_val_es is not None and len(X_val_es) > 0:
            v_logits = []
            for s in range(0, len(X_val_es), 2048):
                v_logits.append(net.forward(X_val_es[s:s + 2048]).reshape(-1))
            v_logits = np.concatenate(v_logits)
            val_loss, _ = _weighted_bce_loss_and_grad(
                v_logits, np.asarray(y_val_es, dtype=np.float32), pos_weight=pos_w
            )
            if val_loss < best_val_loss - 1e-5:
                best_val_loss = val_loss
                best_epoch = ep
                best_weights = net.clone_weights()
                wait = 0
            else:
                wait += 1
        history.append({"epoch": ep, "train_loss": float(train_loss), "val_loss": val_loss})
        if X_val_es is not None and wait >= patience:
            break

    if X_val_es is not None:
        net.load_weights(best_weights)
    else:
        best_epoch = int(epochs)

    return {
        "best_epoch": int(best_epoch),
        "best_val_loss": float(best_val_loss) if X_val_es is not None else float(history[-1]["train_loss"]),
        "train_seconds": float(time.perf_counter() - t0),
        "history": history,
    }
