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
