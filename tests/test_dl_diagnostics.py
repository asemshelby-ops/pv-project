"""dl.diagnostics: day-block draws (row 0 = point estimate) and the matched-FA pick."""
import numpy as np
import pandas as pd

from dl import diagnostics as dg


def _tables():
    days = ["2023-03-01", "2023-03-02"]
    ev = pd.DataFrame({"date_local": [days[0], days[0], days[1]],
                       "cause": ["non_irradiance", "irradiance", "non_irradiance"],
                       "detected": [True, False, True], "delay_min": [10.0, np.nan, 20.0],
                       "lead_min": [5.0, np.nan, 15.0]})
    day = pd.DataFrame({"fp": [1, 0], "obs_h": [12.0, 12.0]}, index=pd.Index(days, name="date"))
    return days, ev, day


def test_draws_row0_is_the_point_estimate_and_resamples_whole_days():
    days, ev, day = _tables()
    d = dg.draws({"m": (ev, day)}, days, n=200)["m"]
    assert d.loc[0, "recall"] == dg.point(ev, day)["recall"] == 2 / 3
    assert d.loc[0, "recall_non_irradiance"] == 1.0 and d.loc[0, "FA_per_day"] == 0.5
    assert d.loc[0, "delay_min"] == 15.0
    assert set(np.round(d["recall"].iloc[1:], 6)) <= {0.5, round(2 / 3, 6), 1.0}   # only whole-day mixes


def test_best_at_takes_highest_recall_under_the_cap():
    res = [(0.3, {"recall": 0.9, "recall_non_irradiance": 0.8, "FA_per_day": 0.3}),
           (0.5, {"recall": 0.8, "recall_non_irradiance": 0.7, "FA_per_day": 0.1}),
           (0.7, {"recall": 0.6, "recall_non_irradiance": 0.9, "FA_per_day": 0.0})]
    assert dg.best_at(res, 0.10)[0] == 0.5
    assert dg.best_at(res, -1.0)[1]["recall"] == 0.0


def test_rise_w_at_1min_equals_the_rise_10m_feature_and_stops_at_segments():
    from analysis import sandia_ingest, sandia_transfer
    from data.schema import BACK_SENSORS
    t = pd.date_range("2020-06-20 10:00", periods=90, freq="1min")
    tm = 40 + np.r_[np.zeros(40), np.linspace(0, 4, 10), np.full(40, 4.0)]
    frame = pd.DataFrame({"t_local": t, "T_ambient": 30.0, "irradiance": 900.0,
                          "segment": np.r_[np.zeros(60, int), np.ones(30, int)]})
    for k, c in enumerate(BACK_SENSORS):
        frame[c] = tm + 0.1 * k
    d = {"res": "1 min", "frame": frame, "seg": frame["segment"].to_numpy()}
    X, _ = sandia_transfer.build_features_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    r = dg.rise_w(d, 10)
    ok = np.isfinite(X[:, dg.RISE_1M])
    np.testing.assert_allclose(r[ok], X[ok, dg.RISE_1M])
    assert np.isnan(r[60:70]).all()                       # no difference across the segment start


def test_rule_trial_settings_follow_the_same_sampler():
    t = dg.b.trial_settings(dg.THR)
    assert t[0] == {"window": 10, "theta": 3.0} and len({str(sorted(x.items())) for x in t}) == 8
