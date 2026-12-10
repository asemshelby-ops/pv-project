"""Audit Idea #1 tests: DS3231 enclosure temperature (T_encl) logged as CSV v6 while
analysis/ingest.py continues reading CSV v0..v5 unchanged."""
import importlib.util
import math
import pathlib

import pandas as pd
import pytest

from analysis import fake_logger, ingest
from data import synth
from data.schema import (LOGGER_CSV_VERSION, LOGGER_N_COLUMNS, LOGGER_V6_COLUMNS)
from scada import historian, ingest as scada_ingest, model as scada_model

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _logger_sim():
    spec = importlib.util.spec_from_file_location("logger_sim", ROOT / "firmware/tools/logger_sim.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sample_days():
    return synth.generate(seed=7, n_days=2, hard=False)[0]


def test_firmware_csv_v6_formats_t_encl_and_leaves_nan_empty():
    assert LOGGER_CSV_VERSION >= 6 and LOGGER_V6_COLUMNS == ["T_encl"]
    ls = _logger_sim()
    sim = ls.Sim()
    header = sim.header().split(",")
    assert len(header) == LOGGER_N_COLUMNS == 47
    assert header[-2:] == ["T_encl", "probe_flag"]

    row_empty = sim.cycle()
    assert row_empty["T_encl"] == ""

    row_val = sim.cycle(t_encl=44.25)
    assert row_val["T_encl"] == "44.25"

    lines = sim.files["/20261125.csv"]
    assert lines[0] == f"# nasim-logger-csv v{LOGGER_CSV_VERSION}"
    assert lines[1].endswith(",event_id,arm,T_encl,probe_flag")
    assert lines[2].endswith(",,,0") and lines[2].count(",") == LOGGER_N_COLUMNS - 1
    assert lines[3].endswith(",,44.25,0") and lines[3].count(",") == LOGGER_N_COLUMNS - 1


def test_firmware_logger_and_ds3231_wire_t_encl_safely():
    ino = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8")
    assert "row.t_encl = rtc.ok() ? rtc.temperatureC : NAN;" in ino

    ds_cpp = (ROOT / "firmware/libraries/PvDaq/src/pv_ds3231.cpp").read_text(encoding="utf-8")
    read_body = ds_cpp.split("bool PvDs3231::read() {")[1]
    assert read_body.index("temperatureC = NAN;") < read_body.index("wire_.beginTransmission")


@pytest.mark.parametrize("version", [0, 1, 2, 3, 4, 5])
def test_ingest_reads_csv_v0_through_v5_unchanged(sample_days, tmp_path, version):
    ref_dir = tmp_path / "v6"
    old_dir = tmp_path / f"v{version}"
    fake_logger.write_logger_files(sample_days, ref_dir, version=6)
    fake_logger.write_logger_files(sample_days, old_dir, version=version)

    df_old = ingest.read_logger(old_dir)
    df_v6 = ingest.read_logger(ref_dir)

    assert len(df_old) == len(sample_days)
    assert (df_old["csv_version"] == version).all()
    assert "T_encl" in df_old.columns and df_old["T_encl"].isna().all()
    assert (df_old["segment"] == df_v6["segment"]).all()
    core = ["date", "time", "T1", "T2", "T3", "T4", "T5", "T_ambient", "humidity",
            "irradiance", "voltage", "current", "power"]
    pd.testing.assert_frame_equal(df_old[core], df_v6[core])


def test_ingest_reads_csv_v6_t_encl_and_handles_blanks_and_mixed_v5_v6(sample_days, tmp_path):
    days_with_encl = sample_days.copy()
    days_with_encl["T_encl"] = (days_with_encl["T_ambient"] + 9.5).round(2)
    v6_dir = tmp_path / "v6"
    fake_logger.write_logger_files(days_with_encl, v6_dir, version=6)

    # Blank one T_encl cell to mimic a failed RTC read
    first_csv = sorted(v6_dir.glob("2*.csv"))[0]
    lines = first_csv.read_text(encoding="utf-8").splitlines()
    cells = lines[12].split(",")
    cells[-1] = ""
    lines[12] = ",".join(cells)
    first_csv.write_text("\n".join(lines) + "\n", encoding="utf-8")

    df = ingest.read_logger(v6_dir)
    assert (df["csv_version"] == 6).all()
    assert pd.isna(df["T_encl"].iloc[10])
    assert df["T_encl"].iloc[0] == pytest.approx(days_with_encl["T_encl"].iloc[0])

    # Mixed folder: day 1 in v5, day 2 in v6
    mixed_dir = tmp_path / "mixed"
    d1, d2 = sorted(sample_days["date"].unique())
    fake_logger.write_logger_files(sample_days[sample_days["date"] == d1], mixed_dir, version=5)
    fake_logger.write_logger_files(days_with_encl[days_with_encl["date"] == d2], mixed_dir, version=6)
    df_mix = ingest.read_logger(mixed_dir)
    assert set(df_mix["csv_version"].unique()) == {5, 6}
    assert df_mix.loc[df_mix["csv_version"] == 5, "T_encl"].isna().all()
    assert df_mix.loc[df_mix["csv_version"] == 6, "T_encl"].notna().all()


def test_scada_accepts_csv_v6_rows(tmp_path):
    assert len(scada_model.FORMAT_V6) == 46 and len(scada_model.FORMAT_V7) == 47
    assert scada_model.FORMAT_LATEST == scada_model.FORMAT_V7
    ls = _logger_sim()
    sim = ls.Sim()
    sim.cycle(t_encl=42.5)
    lines = sim.files["/20261125.csv"]
    (tmp_path / "20261125.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # FolderIngest with version + header line
    conn = historian.connect(":memory:")
    try:
        assert scada_ingest.FolderIngest(conn, tmp_path).poll()["rows"] == 1
    finally:
        conn.close()

    # Headerless RowParser (serial join mid-stream) uses model.FORMATS[46]
    kind, row, _ = scada_ingest.RowParser("serial:test").parse(lines[-1], wall=0.0)
    assert kind == "row" and row["T1"] == pytest.approx(40.0)
