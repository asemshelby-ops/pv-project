"""Audit F17 tests: analysis/ingest.py masks DS18B20 sentinels (85.0, -127.0 C) and
impossible PYR20 irradiance values (< 0 or > 2000 W/m2) as NaN across all CSV versions."""
import numpy as np
import pandas as pd
import pytest

from analysis import fake_logger, ingest
from data import synth


@pytest.fixture(scope="module")
def sample_days():
    return synth.generate(seed=11, n_days=1, hard=False)[0]


def _edit_csv(folder, row_idx, **cells):
    csv_path = sorted(folder.glob("2*.csv"))[0]
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    h = next(k for k, line in enumerate(lines) if line.startswith("date,"))
    header = lines[h].split(",")
    vals = lines[h + 1 + row_idx].split(",")
    for col, val in cells.items():
        if col in header:
            vals[header.index(col)] = str(val)
    lines[h + 1 + row_idx] = ",".join(vals)
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.parametrize("version", [0, 1, 2, 3, 4, 5, 6])
def test_masks_ds18b20_sentinels_and_impossible_pyr20_across_all_versions(sample_days, tmp_path, version):
    d = tmp_path / f"v{version}"
    fake_logger.write_logger_files(sample_days, d, version=version)

    # DS18B20 sentinels (85.0 POR, -127.0 disconnect) and valid adjacent 12-bit steps
    _edit_csv(d, 10, T1="85.0000")
    _edit_csv(d, 11, T3="-127.0000")
    _edit_csv(d, 12, T2="84.9375", T4="85.0625")
    if version >= 2:
        _edit_csv(d, 13, T6="85.0", T7="-127.0")
        _edit_csv(d, 14, T6="42.5000", T7="39.2500")

    # PYR20 impossible values (<0, >2000) and valid boundaries (0, 2000)
    _edit_csv(d, 20, irradiance="-1")
    _edit_csv(d, 21, irradiance="2001")
    _edit_csv(d, 22, irradiance="65535")
    _edit_csv(d, 23, irradiance="0")
    _edit_csv(d, 24, irradiance="2000")

    df = ingest.read_logger(d)
    assert (df["csv_version"] == version).all()

    # Masked sentinels
    assert pd.isna(df.loc[10, "T1"])
    assert pd.isna(df.loc[11, "T3"])
    # one masked probe leaves 4 good: the row stays usable, marked degraded (rule of
    # 2026-12-21, config.MIN_GOOD_PROBES; until then the row was dropped)
    assert df.loc[10, "segment"] >= 0 and df.loc[11, "segment"] >= 0
    assert df.loc[10, "probe_degraded"] == 1 and df.loc[11, "probe_degraded"] == 1
    assert df.loc[12, "probe_degraded"] == 0
    # Neighboring 12-bit readings preserved
    assert df.loc[12, "T2"] == pytest.approx(84.9375)
    assert df.loc[12, "T4"] == pytest.approx(85.0625)
    assert df.loc[12, "segment"] >= 0
    if version >= 2:
        assert pd.isna(df.loc[13, "T6"]) and pd.isna(df.loc[13, "T7"])
        assert df.loc[14, "T6"] == pytest.approx(42.5) and df.loc[14, "T7"] == pytest.approx(39.25)

    # Masked PYR20 out-of-range values
    for idx in (20, 21, 22):
        assert pd.isna(df.loc[idx, "irradiance"])
        assert df.loc[idx, "segment"] == -1
    # Valid PYR20 boundary values preserved
    assert df.loc[23, "irradiance"] == pytest.approx(0.0)
    assert df.loc[24, "irradiance"] == pytest.approx(2000.0)
    assert df.loc[23, "segment"] >= 0 and df.loc[24, "segment"] >= 0


def test_sentinel_masking_runs_before_calibration_and_splits_segment_after_five(sample_days, tmp_path):
    d = tmp_path / "calib_seg"
    fake_logger.write_logger_files(sample_days, d, version=6)
    for r in range(50, 55):     # 3 of 5 masked -> 2 good < config.MIN_GOOD_PROBES: not usable
        _edit_csv(d, r, T1="85.0000", T2="85.0000", T3="-127.0000")
    _edit_csv(d, 60, irradiance="65535")
    for r in range(70, 75):     # only T1 masked: 4 good, usable (degraded); subset change splits segment
        _edit_csv(d, r, T1="85.0000")

    df = ingest.read_logger(d, calib={"T1": 0.5})
    assert df.loc[50:54, "T1"].isna().all()
    assert (df.loc[50:54, "segment"] == -1).all()
    assert df.loc[55, "segment"] == df.loc[49, "segment"] + 1
    assert (df.loc[70:74, "probe_degraded"] == 1).all()
    assert (df.loc[70:74, "segment"] == df.loc[69, "segment"] + 1).all()
    assert df.loc[75, "segment"] == df.loc[70, "segment"] + 1
    assert pd.isna(df.loc[60, "irradiance"]) and df.loc[60, "segment"] == -1
    assert df.attrs == {"rows_without_time": 0, "rows_duplicate": 0,
                        "rows_time_rebuilt": 0, "rows_malformed": 0}
