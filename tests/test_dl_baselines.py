"""dl.baselines: causal edge-padded windows and the pre-registered trial sampler."""
import numpy as np

from dl import baselines as b


def test_windows_are_causal_edge_padded_and_stay_in_segment():
    feats = np.arange(7, dtype=float)[:, None]
    seg = np.array([0, 0, 0, 0, 1, 1, 1])
    ok = np.array([False, True, True, True, False, True, True])
    w = b.windows(feats, ok, seg, n=3)[:, :, 0]
    assert np.isnan(w[0]).all() and np.isnan(w[4]).all()
    np.testing.assert_array_equal(w[1], [1, 1, 1])
    np.testing.assert_array_equal(w[3], [1, 2, 3])
    np.testing.assert_array_equal(w[5], [5, 5, 5])     # never reaches back into segment 0
    np.testing.assert_array_equal(w[6], [5, 5, 6])


def test_trial_settings_default_first_then_seven_distinct_draws():
    for kind in (b.NASIM, b.GRU, b.CNN):
        t = b.trial_settings(kind)
        assert len(t) == b.N_TRIALS and t[0] == b.SPACES[kind][0]
        assert len({str(sorted(x.items())) for x in t}) == b.N_TRIALS
        assert t == b.trial_settings(kind)                # fixed sampler seed


def _scored(tp, n, fp):
    """jt.score-like (day, m) for one detector: one cause column holds every event."""
    import pandas as pd
    from analysis import jeddah_transfer as jt
    days = [f"2020-01-{i + 1:02d}" for i in range(len(tp))]
    day = pd.DataFrame({"fp": fp, "obs_h": 12.0}, index=days)
    for j, c in enumerate(jt.CAUSES):
        day[f"n_{c}"], day[f"tp_{c}"] = (n, tp) if j == 0 else (0, 0)
    m = pd.DataFrame({"detected": [False], "date_local": [days[0]], "lead_min": [0.0]})
    return day, m


def test_mean_diff_adds_observed_difference_and_keeps_bootstrap_triple():
    # D4: observed = difference on the scored days themselves (ratio of sums), next to the
    # pre-registered [bootstrap mean, lo, hi]; with very unequal days the two differ.
    s = {"A": _scored([1, 9, 0], [10, 10, 1], [0, 1, 0]), "B": _scored([5, 5, 1], [10, 10, 1], [0, 0, 0])}
    r = b.mean_diff(s, ["A"], ["B"], n=200)
    assert np.isclose(r["observed"]["recall"], 10 / 21 - 11 / 21)
    assert np.isclose(r["observed"]["FA_per_day"], 1 / 3)
    for c in ("recall", "recall_non_irradiance", "FA_per_day"):
        mean, lo, hi = r[c]
        assert lo <= mean <= hi
    assert r["recall"] == b.mean_diff(s, ["A"], ["B"], n=200)["recall"]   # draws unchanged (seed 0)
