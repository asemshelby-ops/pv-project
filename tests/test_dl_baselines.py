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
