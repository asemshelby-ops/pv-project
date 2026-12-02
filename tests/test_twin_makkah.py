"""Makkah climate mode of control/sim.py and its report (control/makkah.py). SIMULATION only.

The generic mode must stay as it was (its full 16-day output hash was checked unchanged when
the mode was added, 417fabe4...); the Makkah mode must follow the PVGIS tables in config.py."""
import numpy as np
import pandas as pd
import pytest

import config
from control import clib, makkah, sim

JUL, DEC = "2027-07-01", "2026-12-01"


def _day(date, makkah_on, seed=3):
    return sim._weather(np.random.default_rng(seed), date, sim.Scenario(makkah=makkah_on))


def _mid(times, x):
    h = times.hour + times.minute / 60
    return x[(h >= 11) & (h < 15)].mean()


def test_the_mode_is_off_by_default():
    assert config.MAKKAH_CLIMATE is False and sim.Scenario().makkah is False
    assert sim.Scenario().start == sim.START_LOCAL


def test_generic_weather_is_unchanged():
    times, g, ta, wind, marks, truth = _day(DEC, False)
    assert float(ta.sum()) == pytest.approx(133778.87659136532, rel=1e-12)
    assert float(wind.sum()) == pytest.approx(7851.021592362067, rel=1e-12)
    assert float(g.sum()) == pytest.approx(2143616.1338218087, rel=1e-12)
    assert marks == [2801] and len(truth) == 7
    assert sim.water_c(sim.Scenario(), DEC) == sim.T_WATER_C


def test_july_follows_the_tables_and_has_no_lulls():
    # Jul: 0 spike-prone hours -> no lulls, so the midday means are the tables' means
    tas, ws = [], []
    for seed in range(8):
        times, g, ta, wind, marks, truth = _day(JUL, True, seed)
        assert not any(k.startswith("natural") for _, _, k in truth)
        tas.append(_mid(times, ta))
        ws.append(_mid(times, wind))
    assert np.mean(tas) == pytest.approx(config.MAKKAH_TA_MIDDAY_C[6], abs=0.3)
    assert np.mean(ws) == pytest.approx(config.MAKKAH_WIND10_MIDDAY_MS[6], abs=0.15)
    assert sim.water_c(sim.Scenario(makkah=True), JUL) == config.MAKKAH_TA_MIDDAY_C[6]


def test_lull_rate_is_proportional_to_spike_prone_hours():
    assert sim.makkah_lulls_per_day(pd.Timestamp(DEC)) == pytest.approx(23 / 31)
    assert sim.makkah_lulls_per_day(pd.Timestamp("2027-03-01")) == pytest.approx(6 / 31)
    assert sim.makkah_lulls_per_day(pd.Timestamp(JUL)) == 0
    n = sum(sum(k.startswith("natural") for _, _, k in _day(DEC, True, s)[5]) for s in range(60))
    assert n / 60 == pytest.approx(23 / 31, abs=0.25)


def test_december_lulls_reach_the_limit_where_the_sun_is_strong():
    for seed in range(30):
        times, g, ta, wind, marks, truth = _day(DEC, True, seed)
        for _, t, kind in truth:
            if kind.startswith("natural"):
                k = times.get_loc(t)
                assert g[k] >= config.MAKKAH_LULL_MIN_G_WM2
                assert wind[k + 60:k + 90].mean() == pytest.approx(config.MAKKAH_LULL_WIND_MS,
                                                                    abs=0.3)
                return
    pytest.fail("no December lull in 30 seeded days")


def _rows(alarms_at, date="2026-12-01"):
    t = pd.date_range(f"{date} 09:00", periods=360, freq="10s")
    a = np.zeros(len(t), int)
    for hhmm in alarms_at:
        a[t.get_loc(pd.Timestamp(f"{date} {hhmm}"))] = 1
    return pd.DataFrame(dict(date=t.strftime("%Y-%m-%d"), time=t.strftime("%H:%M:%S"), alarm=a))


def test_detection_matches_counts_false_alarms_and_skips_reheat():
    rows = _rows(["09:12", "09:35", "09:50"])
    truth = pd.DataFrame(dict(date=["2026-12-01"],
                              t_local=[pd.Timestamp("2026-12-01 09:00", tz=config.TZ)],
                              kind=["natural (wind lull)"]))
    # one sprayed event at 09:12 local (06:12 UTC): 09:35 is FA (> 16 min after), the alarm at
    # 09:50 too; an event at 09:33 (outside the spike window) makes 09:35 re-heat
    ev = pd.DataFrame(dict(event_id=["1"], date=["2026-12-01"], time=["06:12:00"],
                           duty_pct=["50"]))
    hit, fa, fa_ev, reheat = makkah.detection(rows, truth, ev)
    assert list(hit) == [True] and len(fa) == 2 and fa_ev == 0 and reheat == 0
    ev2 = pd.concat([ev, ev.assign(event_id="2", time="06:33:00")])
    hit, fa, fa_ev, reheat = makkah.detection(rows, truth, ev2)
    assert len(fa) == 1 and reheat == 1 and fa_ev == 1


def test_yearly_extrapolation_uses_the_hours_and_the_nearest_month():
    assert makkah.nearest_simulated(0, ["Dec", "Mar", "Jul"]) == "Dec"      # Jan 26.2 -> 28.0
    assert makkah.nearest_simulated(5, ["Dec", "Mar", "Jul"]) == "Jul"      # Jun 40.3 -> 38.7
    s = dict(recall_natural=1.0, fa_per_day=0.0, fa_events_per_day=0.0, natural_hit=1,
             natural=1, net_Wh=0.1, net_lo_Wh=0.05, net_hi_Wh=0.15, pump_Wh=0.07)
    y = makkah.yearly({"Dec": s, "Mar": s, "Jul": dict(s, recall_natural=np.nan, natural=0,
                                                       natural_hit=0)})
    assert y["spikes"] == sum(config.MAKKAH_SPIKE_PRONE_H) == 108
    assert y["detected"] == pytest.approx(108)                  # Jul falls back to pooled
    assert y["net"] == pytest.approx(10.8) and y["net_lo"] == pytest.approx(5.4)


@pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")
def test_a_short_july_run_works_end_to_end():
    r = sim.run(sim.Scenario(n_days=2, makkah=True, start=JUL))
    assert set(r.truth["kind"]) == {"controlled (shade cloth off)"}
    assert r.rows["date"].iloc[0] == JUL and len(r.rows) == 2 * 4320
