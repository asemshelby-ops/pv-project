"""Tests for 1-minute Sandia spike labelling, monthly rates, and wind characterization."""
import numpy as np
import pandas as pd
import pytest

import config
from analysis import sandia_ingest, sandia_spikes
from data.schema import BACK_SENSORS
from detect.features import clear_sky_poa_simple, solar_angles


def _make_1min_day(t_mod, g, ta=20.0, wind=3.0, date="2020-06-15", start="06:00:00", seg=0):
    n = len(t_mod)
    ts = pd.date_range(f"{date} {start}", periods=n, freq="1min")
    df = pd.DataFrame({
        "date": ts.strftime("%Y-%m-%d"),
        "time": ts.strftime("%H:%M:%S"),
        "t_local": ts,
        "T_ambient": np.broadcast_to(ta, n).astype(float),
        "irradiance": np.broadcast_to(g, n).astype(float),
        "wind": np.broadcast_to(wind, n).astype(float),
        "segment": np.full(n, seg, dtype=int),
    })
    for c in BACK_SENSORS:
        df[c] = np.asarray(t_mod, dtype=float)
    return df


def test_solar_angles_site_matches_makkah_reference():
    makkah = {
        "lat": config.LAT, "lon": config.LON, "tz_hours": 3.0,
        "tilt_deg": config.TILT_DEG, "azimuth_deg": config.AZIMUTH_DEG,
    }
    for doy in (15, 80, 172, 265, 355):
        for minute in (420.0, 600.0, 720.0, 840.0, 1020.0):
            cz1, ca1 = solar_angles(doy, minute)
            cz2, ca2 = sandia_spikes.solar_angles_site(doy, minute, site=makkah)
            assert cz2 == pytest.approx(cz1, abs=1e-14)
            assert ca2 == pytest.approx(ca1, abs=1e-14)
            assert sandia_spikes.clear_sky_poa_site(cz2, ca2, makkah["tilt_deg"]) == pytest.approx(
                clear_sky_poa_simple(cz1, ca1), abs=1e-12
            )

    # Albuquerque summer solstice solar noon (~12:08 MST) must have high cos_zenith (> 0.95)
    cz_abq, _ = sandia_spikes.solar_angles_site(172, 12 * 60 + 8, site=sandia_ingest.DEFAULT_SITE)
    assert cz_abq > 0.95


def test_label_1min_distinguishes_irradiance_and_wind_lull_spikes():
    n = 720  # 06:00..17:59 MST
    t = np.full(n, 35.0)
    g = np.full(n, 850.0)
    w = np.full(n, 4.0)

    # Spike 1 at 10:00 (idx 240): cloud clearing (+500 W/m2 step -> +6 degC rise), steady wind
    g[220:240] = 300.0
    k = np.arange(30)
    t[240:270] = 35.0 + 6.0 * (1.0 - np.exp(-k / 6.3))
    t[270:360] = 35.0 + 6.0 * np.exp(-np.arange(90) / 10.0)

    # Spike 2 at 13:00 (idx 420): wind lull (4.0 -> 0.5 m/s) at steady G = 850 -> +5 degC rise
    w[420:445] = 0.5
    t[420:450] = 35.0 + 5.0 * (1.0 - np.exp(-k / 6.3))
    t[450:540] = 35.0 + 5.0 * np.exp(-np.arange(90) / 10.0)

    frame = _make_1min_day(t, g, wind=w)
    ev = sandia_spikes.label_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    sp = ev[(ev["class"] == "spike") & ev["valid"]].reset_index(drop=True)
    assert len(sp) == 2
    assert sp.loc[0, "cause"] == "irradiance"
    assert sp.loc[0, "dG"] > 400.0
    assert sp.loc[1, "cause"] == "non_irradiance"
    assert sp.loc[1, "d_wind"] < -2.0

    # Monthly rate and wind summary tables
    m_tbl = sandia_spikes.monthly_spike_rates(ev, frame)
    assert len(m_tbl) == 2  # 2020-06 and ALL
    all_row = m_tbl[m_tbl["month"] == "ALL"].iloc[0]
    assert all_row["spikes"] == 2 and all_row["irradiance"] == 1 and all_row["non_irradiance"] == 1
    assert all_row["rate_per_day"] == pytest.approx(2.0, abs=1e-3)

    w_tbl = sandia_spikes.cause_wind_summary(ev, frame)
    non_row = w_tbl[w_tbl["cause"] == "non_irradiance"].iloc[0]
    assert non_row["d_wind_med_ms"] < -2.0 and non_row["pct_wind_drop_gt05"] == 100.0


def test_label_1min_flags_low_sun_and_minor_rises():
    n = 720
    t = np.full(n, 20.0)
    g = np.full(n, 600.0)
    # Winter sunrise (Dec 21, 06:05 MST -> sun still below horizon): rise >= 3 C -> valid=False
    t[5:13] = np.linspace(20.0, 24.0, 8)
    t[13:] = 24.0
    # Midday minor rise of +2.4 C -> class == "minor"
    t[360:368] = np.linspace(24.0, 26.4, 8)
    t[368:] = 26.4
    frame = _make_1min_day(t, g, date="2020-12-21")
    ev = sandia_spikes.label_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    sp = ev[ev["class"] == "spike"]
    mi = ev[ev["class"] == "minor"]
    assert len(sp) == 1 and not bool(sp["valid"].iloc[0]) and sp["note"].iloc[0] == "sun too low"
    assert len(mi) == 1 and 2.0 <= mi["size_C"].iloc[0] < 3.0


@pytest.mark.skipif(not sandia_ingest.DEFAULT_NC_PATH.exists(),
                    reason="local Sandia NetCDF not present in data/external/sandia/")
def test_real_sandia_2020_spike_labelling_runs_cleanly():
    df = sandia_ingest.read_sandia(sandia_ingest.DEFAULT_NC_PATH, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    sp = ev[(ev["class"] == "spike") & ev["valid"]]
    assert len(sp) > 0
    assert (sp["size_C"] >= config.SPIKE_THETA_C).all()
    assert (sp["cos_zenith"] >= config.SPIKE_MIN_COS_ZENITH).all()
    m_tbl = sandia_spikes.monthly_spike_rates(ev, frame)
    # 11 valid months (Feb-Dec) + ALL
    assert len(m_tbl) == 12
    assert m_tbl[m_tbl["month"] == "ALL"]["spikes"].iloc[0] == len(sp)
    ni_tbl = sandia_spikes.non_irradiance_wind_profile(ev)
    assert len(ni_tbl) >= 2
    assert ni_tbl[ni_tbl["subgroup"] == "all_non_irradiance"]["n"].iloc[0] == int(
        (sp["cause"] == "non_irradiance").sum()
    )
