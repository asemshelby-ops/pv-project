"""Additional simple causal baselines for thermal spike detection (Phase C / C2).

Two fast, zero-training baselines recommended for head-to-head comparison against
NASIM-GBT at matched false-alarm rates, split by cause:

  1. IrradianceStepDetector (dG/dt rule):
       alarms when in-plane irradiance rises by >= step_w_m2 over window_s
       (default 100 W/m2 over 2 min = 50 W/m2/min [ASSUMPTION]), or when
       relative=True, when (G - G_ago) / max(G_ago, g_floor) >= step_w_m2.
       Fastest possible detector for irradiance-driven / shade-cloth spikes;
       blind to wind-lull (non-irradiance) spikes by construction.

  2. ShortSlopeDetector (short-window temperature slope rule):
       alarms when the causal 3-sample-median back-sheet temperature rises by
       >= rise_c over window_s (default 0.5 degC in 2 min = 0.25 degC/min,
       2.5x the 0.1 degC/min normal heating rate [ASSUMPTION]).
       Sees all causes without waiting for a full 10-min rise to accumulate.

Both share the same 10-min warm-up (MEDIAN_N - 1 + N10 samples) and 10-min post-alarm
silence (SILENCE_N) as ThresholdDetector, CusumIncDetector and GbtDetector.
"""
import math

import numpy as np

import config
from detect.features import N2, N10, Ring, back_mean, median3

SILENCE_N = int(config.SILENCE_MIN * 60 / config.DT_S)
WARMUP_N = config.MEDIAN_N - 1 + N10  # matches FeatureExtractor / CusumIncDetector


def _window_samples(window_s):
    n = int(round(window_s / config.DT_S))
    if n < 1:
        raise ValueError(f"window_s must be >= {config.DT_S} s (got {window_s})")
    return n


class IrradianceStepDetector:
    """Causal streaming dG/dt irradiance-step baseline."""

    def __init__(self, step_w_m2=100.0, window_s=120, relative=False, g_floor=50.0,
                 silence_min=config.SILENCE_MIN):
        self.step = float(step_w_m2)
        self.window_n = _window_samples(window_s)
        self.relative = bool(relative)
        self.g_floor = float(g_floor)
        self.silence_n = int(round(silence_min * 60 / config.DT_S))
        self.reset()

    def reset(self):
        self.g_ring = Ring(max(N10, self.window_n) + 1)
        self.n = 0
        self.quiet = 0

    def update(self, s):
        g = float(s.g)
        if not math.isfinite(g):
            return False
        self.g_ring.push(g)
        self.n += 1
        if self.quiet > 0:
            self.quiet -= 1
        if self.n <= WARMUP_N or self.quiet > 0:
            return False
        g_ago = self.g_ring.ago(self.window_n)
        change = (g - g_ago) / max(g_ago, self.g_floor) if self.relative else (g - g_ago)
        if change >= self.step:
            self.quiet = self.silence_n
            return True
        return False


class ShortSlopeDetector:
    """Causal streaming short-window temperature slope baseline (e.g. 0.5 degC in 2 min)."""

    def __init__(self, rise_c=0.5, window_s=120, silence_min=config.SILENCE_MIN):
        self.rise_c = float(rise_c)
        self.window_n = _window_samples(window_s)
        self.silence_n = int(round(silence_min * 60 / config.DT_S))
        self.reset()

    def reset(self):
        self.t_raw = Ring(config.MEDIAN_N)
        self.t_med = Ring(max(N10, self.window_n) + 1)
        self.quiet = 0

    def update(self, s):
        t_mean = back_mean(s.t_back)
        if not math.isfinite(t_mean):
            return False
        self.t_raw.push(t_mean)
        if self.quiet > 0:
            self.quiet -= 1
        if not self.t_raw.full():
            return False
        t_f = median3(self.t_raw.ago(0), self.t_raw.ago(1), self.t_raw.ago(2))
        self.t_med.push(t_f)
        if self.t_med.count <= N10 or self.quiet > 0:
            return False
        if self.t_med.ago(0) - self.t_med.ago(self.window_n) >= self.rise_c:
            self.quiet = self.silence_n
            return True
        return False


def irradiance_step_alarms(g, seg, step_w_m2=100.0, window_n=N2, relative=False,
                           g_floor=50.0, silence_n=SILENCE_N):
    """Array form of IrradianceStepDetector; bit-for-bit identical on segmented frames."""
    g = np.asarray(g, dtype=float)
    seg = np.asarray(seg)
    out = np.zeros(len(g), dtype=bool)
    hist = []
    quiet = 0
    for i in range(len(g)):
        if i == 0 or seg[i] != seg[i - 1]:
            hist.clear()
            quiet = 0
        gi = g[i]
        if not math.isfinite(gi):
            continue
        hist.append(gi)
        if quiet > 0:
            quiet -= 1
        if len(hist) <= WARMUP_N or quiet > 0:
            continue
        g_ago = hist[-1 - window_n]
        change = (gi - g_ago) / max(g_ago, g_floor) if relative else (gi - g_ago)
        if change >= step_w_m2:
            out[i] = True
            quiet = silence_n
    return out


def short_slope_alarms(t_f, seg, rise_c=0.5, window_n=N2, silence_n=SILENCE_N):
    """Array form of ShortSlopeDetector on causal 3-sample-median temperature `t_f`."""
    t_f = np.asarray(t_f, dtype=float)
    seg = np.asarray(seg)
    out = np.zeros(len(t_f), dtype=bool)
    hist = []
    quiet = 0
    for i in range(len(t_f)):
        if i == 0 or seg[i] != seg[i - 1]:
            hist.clear()
            quiet = 0
        if quiet > 0:
            quiet -= 1
        ti = t_f[i]
        if not math.isfinite(ti):
            continue
        hist.append(ti)
        if len(hist) <= N10 or quiet > 0:
            continue
        if ti - hist[-1 - window_n] >= rise_c:
            out[i] = True
            quiet = silence_n
    return out
