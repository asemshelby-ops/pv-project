"""Tests for Step 4: real-data Sandia NASIM-GBT C export, ESP32 size bounds, and PC-vs-C parity."""
import hashlib
import pathlib

import pytest

import config
from analysis import detection, sandia_ingest, sandia_real_export, sandia_real_train, sandia_spikes, sandia_transfer
from detect import gbt
from export import run as export_run
from tests.test_sandia_real_train import _make_1min_val_days


def test_real_sandia_c_export_and_double_parity(tmp_path):
    # Ensure committed Makkah export is untouched before and after
    makkah_c = pathlib.Path("export/c/generated/nasim_model_nowind.c")
    makkah_hash = hashlib.sha256(makkah_c.read_bytes()).hexdigest() if makkah_c.exists() else None

    val_frame = _make_1min_val_days(n_days=8, start_date="2020-03-01")
    val_events = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    test_frame = _make_1min_val_days(n_days=4, start_date="2020-09-01")
    test_events = sandia_spikes.label_1min(test_frame, site=sandia_ingest.DEFAULT_SITE)

    X_val, _ = sandia_transfer.build_features_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    y_val, use_val = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    clf = sandia_real_train.train_gbt_esp32(X_val, y_val, use_val, seed=0, weighting="none")

    report = sandia_real_export.run_export_and_parity(
        clf, test_frame, test_events,
        p_thresholds={"0.2": 0.5}, persist=2,
        site=sandia_ingest.DEFAULT_SITE,
        export_dir=tmp_path / "export_c",
        run_esp32_compile=False,
        log=lambda *_: None,
    )

    assert report["within_esp32_tree_limits"] is True
    assert report["structure"]["trees"] <= config.GBT_N_ESTIMATORS
    assert report["structure"]["leaves"] <= config.GBT_N_ESTIMATORS * config.GBT_NUM_LEAVES
    assert report["structure"]["parsed_c_trees"] == report["structure"]["trees"]
    assert (tmp_path / "export_c" / "esp32_inc" / "nasim_model_nowind.c").exists()
    assert (tmp_path / "export_c" / "esp32_parity_report.json").exists()

    if makkah_hash is not None:
        assert hashlib.sha256(makkah_c.read_bytes()).hexdigest() == makkah_hash

    if export_run.find_gcc() is None:
        pytest.skip("gcc not installed")

    assert report["parsed_c_vs_booster_max_dp"] < 1e-12
    dbl = report["parity"]["0.2"]["double"]
    assert dbl["warm_up_pattern_equal"] is True
    assert dbl["max_abs_dp"] < 1e-12
    assert dbl["alarm_mismatches"] == 0
    assert max(dbl["max_abs_feature_diff"].values()) < 1e-11
    assert dbl["event_F1_python"] == pytest.approx(dbl["event_F1_c"])
    assert "float" in report["parity"]["0.2"]
    assert report["x86_object_bytes"]["sandia_real_double"] > 0
    assert report["x86_object_bytes"]["sandia_real_float"] > 0
