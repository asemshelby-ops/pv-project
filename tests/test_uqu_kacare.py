"""Unit tests for analysis/uqu_kacare.py (K.A.CARE 15-min UQU audit & climate pipeline)."""
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

import config
from analysis import uqu_kacare as uq
from control import sim


def _make_mini_kacare_csv(tmp_path, rows_data):
    """Create a minimal CSV matching K.A.CARE's 11-line banner + column layout."""
    banner = [
        "Solar Resource Report for King Abdullah City for Atomic and Renewable Energy",
        "Station name: Umm Al Qura University",
        "Province: Makkah",
        "City: Makkah",
        "Elevation: 295",
        "Type of bundle: Advanced Bundle",
        "Resolution: 15-Minute Data",
        "Selected Range: March 2015 to May 2022",
        "Prepared by: NREDC",
        "",
        "",
    ]
    cols = [
        "DateTime", "GHI", "DHI", "DNI", "AirTemprature", "StationPressure",
        "AvgWindSpeed", "AvgWindDirection", "AvgWindSpeedStdDev",
        "PeakWindSpeed", "ZenithAngle", "AzimuthAngle", "RelHumidity",
        "DewPointTemp", "Precipitation", "DownwellingInfrared", "HorizVisibility",
        "GHIUncertainty", "DHIUncertainty", "DNIUncertainty", "AirTempUncertainty",
        "AvgWindSpeedUncertainty", "RelHumidityUncertainty",
    ]
    lines = banner + [",".join(cols)]
    for r in rows_data:
        lines.append(",".join(str(r.get(c, "")) for c in cols))
    p = tmp_path / "mini_uqu.csv"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_load_raw_parses_banner_dates_and_sentinels(tmp_path):
    p = _make_mini_kacare_csv(tmp_path, [
        {"DateTime": "08-12-2016 12:00 PM", "GHI": 680.0, "DHI": 100.0, "DNI": 790.0,
         "AirTemprature": 30.0, "AvgWindSpeed": 2.0, "RelHumidity": 33.0, "GHIUncertainty": 15.0},
        {"DateTime": "08-12-2016 12:15 PM", "GHI": -9900, "DHI": 100.0, "DNI": 790.0,
         "AirTemprature": 30.2, "AvgWindSpeed": 2.1, "RelHumidity": 32.5, "GHIUncertainty": 15.0},
    ])
    df, meta = uq.load_raw(p)
    assert meta["Station name"] == "Umm Al Qura University"
    assert meta["Elevation"] == "295"
    assert list(df.index) == [pd.Timestamp("2016-12-08 12:00:00"), pd.Timestamp("2016-12-08 12:15:00")]
    assert df["GHI"].iloc[0] == 680.0
    assert np.isnan(df["GHI"].iloc[1])


def test_load_raw_rejects_duplicate_timestamps(tmp_path):
    row = {"DateTime": "08-12-2016 12:00 PM", "GHI": 680.0, "DHI": 100.0, "DNI": 790.0,
           "AirTemprature": 30.0, "AvgWindSpeed": 2.0, "RelHumidity": 33.0, "GHIUncertainty": 15.0}
    p = _make_mini_kacare_csv(tmp_path, [row, row])
    with pytest.raises(ValueError, match="duplicate"):
        uq.load_raw(p)


def test_clean_and_audit_masks_faults_and_transposes_poa(tmp_path):
    # Row 0: healthy Dec solar noon (zenith ~44.1 deg, cosZ ~0.718 -> DHI 100 + DNI 800*0.718 = 674.5)
    # Row 1: zero-fill fault block (Ta=0, RH=0) -> both met and rad masked
    # Row 2: closure fault (GHI 950 vs DHI+DNI*cosZ ~675 -> |err| > 50) -> rad masked, met kept
    # Row 3: high uncertainty fault (U95/GHI = 30% > 25%) -> rad masked, met kept
    # Row 4: night row (01:00 AM, 2020 -> post-outage wind flag True)
    p = _make_mini_kacare_csv(tmp_path, [
        {"DateTime": "08-12-2016 12:15 PM", "GHI": 675.0, "DHI": 100.0, "DNI": 800.0,
         "AirTemprature": 30.0, "AvgWindSpeed": 2.0, "PeakWindSpeed": 4.0, "RelHumidity": 33.0,
         "GHIUncertainty": 18.0, "ZenithAngle": 44.1},
        {"DateTime": "08-12-2016 12:30 PM", "GHI": 670.0, "DHI": 100.0, "DNI": 795.0,
         "AirTemprature": 0.0, "AvgWindSpeed": 0.0, "PeakWindSpeed": 0.0, "RelHumidity": 0.0,
         "GHIUncertainty": 18.0, "ZenithAngle": 44.3},
        {"DateTime": "08-12-2016 12:45 PM", "GHI": 950.0, "DHI": 100.0, "DNI": 790.0,
         "AirTemprature": 30.5, "AvgWindSpeed": 2.2, "PeakWindSpeed": 4.1, "RelHumidity": 32.0,
         "GHIUncertainty": 18.0, "ZenithAngle": 44.8},
        {"DateTime": "08-12-2016 01:00 PM", "GHI": 650.0, "DHI": 100.0, "DNI": 780.0,
         "AirTemprature": 31.0, "AvgWindSpeed": 2.5, "PeakWindSpeed": 4.5, "RelHumidity": 31.0,
         "GHIUncertainty": 200.0, "ZenithAngle": 45.8},
        {"DateTime": "01-03-2020 01:00 AM", "GHI": 0.0, "DHI": 0.0, "DNI": 0.0,
         "AirTemprature": 22.0, "AvgWindSpeed": 1.2, "PeakWindSpeed": 2.1, "RelHumidity": 45.0,
         "GHIUncertainty": 0.0},
    ])
    raw, _ = uq.load_raw(p)
    clean, audit = uq.clean_and_audit(raw)

    # Row 0: healthy, south-tilted Dec POA > horizontal GHI, Faiman Tm exact
    assert not clean["flag_zero_block"].iloc[0]
    assert not clean["flag_ghi_closure"].iloc[0]
    assert not clean["flag_ghi_high_unc"].iloc[0]
    assert clean["G_poa20"].iloc[0] > clean["GHI"].iloc[0]
    expected_tm = 30.0 + clean["G_poa20"].iloc[0] / (config.FAIMAN_U0 + config.FAIMAN_U1 * 2.0)
    assert np.isclose(clean["Tm_faiman20_est"].iloc[0], expected_tm, rtol=1e-9)

    # Row 1: zero-fill fault masks both Ta/W3m and GHI/POA
    assert clean["flag_zero_block"].iloc[1]
    assert np.isnan(clean["Ta"].iloc[1])
    assert np.isnan(clean["W3m"].iloc[1])
    assert np.isnan(clean["GHI"].iloc[1])
    assert np.isnan(clean["G_poa20"].iloc[1])

    # Row 2: closure fault masks GHI/POA but preserves Ta/W3m
    assert clean["flag_ghi_closure"].iloc[2]
    assert np.isnan(clean["G_poa20"].iloc[2])
    assert clean["Ta"].iloc[2] == 30.5

    # Row 3: high uncertainty masks GHI/POA but preserves Ta/W3m
    assert clean["flag_ghi_high_unc"].iloc[3]
    assert np.isnan(clean["G_poa20"].iloc[3])
    assert clean["Ta"].iloc[3] == 31.0

    # Row 4: night in 2020 -> post-outage wind flag True, POA=0, kt=NaN
    assert clean["flag_post_outage_wind"].iloc[4]
    assert clean["G_poa20"].iloc[4] == 0.0
    assert np.isnan(clean["kt_poa20"].iloc[4])

    assert audit["fault_counts"]["zero_block_rows"] == 1
    assert audit["fault_counts"]["ghi_closure_gt50_rows"] == 1
    assert audit["fault_counts"]["ghi_high_unc_or_gt1200_rows"] == 1


def test_override_makkah_climate_restores_on_exit_and_error():
    orig_ta = config.MAKKAH_TA_MIDDAY_C
    orig_w = config.MAKKAH_WIND10_MIDDAY_MS
    orig_sp = config.MAKKAH_SPIKE_PRONE_H
    orig_rh = sim.RH_PCT

    fake12 = tuple(float(i) for i in range(1, 13))
    with uq._override_makkah_climate(fake12, fake12, fake12, 33.5):
        assert config.MAKKAH_TA_MIDDAY_C == fake12
        assert sim.RH_PCT == 33.5
    assert config.MAKKAH_TA_MIDDAY_C == orig_ta
    assert config.MAKKAH_WIND10_MIDDAY_MS == orig_w
    assert config.MAKKAH_SPIKE_PRONE_H == orig_sp
    assert sim.RH_PCT == orig_rh

    with pytest.raises(RuntimeError):
        with uq._override_makkah_climate(fake12, fake12, fake12, 41.0):
            raise RuntimeError("boom")
    assert config.MAKKAH_TA_MIDDAY_C == orig_ta
    assert sim.RH_PCT == orig_rh


def test_generated_uqu_audit_invariants_if_present():
    audit_path = uq.OUT_DIR / "audit.json"
    if not audit_path.exists():
        pytest.skip("out/uqu_kacare/audit.json not generated yet")
    a = json.loads(audit_path.read_text(encoding="utf-8"))
    assert a["total_rows"] == 251328
    assert a["tz_check"]["ast_midpoint_zenith_mae_deg"] < 0.25
    assert a["fault_counts"]["zero_block_rows"] == 2208
    assert a["annual_totals"]["uqu_clean_spike_prone_20deg_h"] > a["annual_totals"]["pvgis_spike_prone_h"]
    assert a["anemometer_shift"]["post_2020_2022_zero_pct"] > 5 * a["anemometer_shift"]["pre_2015_2018_zero_pct"]
