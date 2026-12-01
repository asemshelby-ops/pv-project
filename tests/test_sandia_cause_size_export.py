"""Tests for Step 4: combined 4-model C export, PC-vs-C double/float parity & isolation."""
import hashlib
import pathlib

import numpy as np
import pytest

from analysis import (
    detection,
    sandia_cause_size,
    sandia_cause_size_export,
    sandia_ingest,
    sandia_real_train,
    sandia_spikes,
    sandia_transfer,
)
from detect import gbt
from export import run as export_run
from tests.test_sandia_real_train import _make_1min_val_days


def test_combined_four_model_c_export_and_exact_double_parity(tmp_path):
    makkah_c = pathlib.Path("export/c/generated/nasim_model_nowind.c")
    logger_ino = pathlib.Path("firmware/logger/logger.ino")
    h_makkah = hashlib.sha256(makkah_c.read_bytes()).hexdigest() if makkah_c.exists() else None
    h_ino = hashlib.sha256(logger_ino.read_bytes()).hexdigest() if logger_ino.exists() else None

    val_frame = _make_1min_val_days(n_days=8, start_date="2020-03-01")
    val_events = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    test_frame = _make_1min_val_days(n_days=4, start_date="2020-09-01")
    test_events = sandia_spikes.label_1min(test_frame, site=sandia_ingest.DEFAULT_SITE)

    X_val18, _ = sandia_cause_size.build_alarm_features_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    y_det, use_det = gbt.sample_targets(val_frame, detection.training_events(val_events, None))
    det_clf = sandia_real_train.train_gbt_esp32(X_val18[:, :10], y_det, use_det, seed=0, weighting="none")

    p_val = sandia_real_train.predict_proba_booster(det_clf.booster_, X_val18[:, :10])
    val_al = sandia_transfer.alarm_rule_1min(p_val, 0.3, val_frame["segment"].to_numpy(), persist=1)
    al_df, _, _ = sandia_cause_size.extract_alarm_events(val_frame, val_events, val_al, X_val18)
    assert len(al_df) >= 6

    # Ensure all 3 classes appear in tiny synthetic fixture for multiclass fit
    y_c = np.array([i % 3 for i in range(len(al_df))], dtype=int)
    X_al18 = al_df[sandia_cause_size.ALL_NAMES].to_numpy(dtype=np.float64)
    cause_clf = sandia_cause_size.train_cause_gbt_esp32(X_al18, y_c, n_estimators=15, seed=0)
    size_reg = sandia_cause_size.train_reg_gbt_esp32(
        X_al18, al_df["remaining_rise_C"].to_numpy(), n_estimators=15, seed=0
    )
    time_reg = sandia_cause_size.train_reg_gbt_esp32(
        X_al18, al_df["time_to_peak_min"].to_numpy(), n_estimators=15, seed=0
    )
    frozen_reg = {
        "targets": {
            "remaining_rise_C": {
                "gbt_conformal_80": {
                    "global": [-1.0, 2.0],
                    "by_pred_cause": {"non_irradiance": [-0.8, 1.5], "irradiance": [-1.2, 2.5], "mixed": [-1.0, 3.0]},
                }
            },
            "time_to_peak_min": {
                "gbt_conformal_80": {
                    "global": [-3.0, 5.0],
                    "by_pred_cause": {"non_irradiance": [-2.0, 4.0], "irradiance": [-3.5, 6.0], "mixed": [-4.0, 8.0]},
                }
            },
        }
    }

    report = sandia_cause_size_export.run_combined_export_and_parity(
        det_clf, cause_clf, size_reg, time_reg, frozen_reg,
        test_frame, test_events, p_thr=0.3, persist=1,
        site=sandia_ingest.DEFAULT_SITE, export_dir=tmp_path / "export_c",
        run_esp32_compile=False, log=lambda *_: None,
    )

    if h_makkah is not None:
        assert hashlib.sha256(makkah_c.read_bytes()).hexdigest() == h_makkah
    if h_ino is not None:
        assert hashlib.sha256(logger_ino.read_bytes()).hexdigest() == h_ino

    if export_run.find_gcc() is None:
        pytest.skip("gcc not installed")

    dbl = report["parity"]["double"]
    assert dbl["detector_alarm_mismatches"] == 0
    assert dbl["alarm_indices_identical"] is True
    assert dbl["detector_alarms_python"] > 0
    assert dbl["detector_max_abs_dp"] < 1e-12
    assert dbl["worst_feature_diff"] < 1e-11
    assert dbl["cause_max_abs_dp"] < 1e-12
    assert dbl["cause_class_flips"] == 0
    assert dbl["size_max_abs_diff_C"] < 1e-12
    assert dbl["size_pi80_lo_max_diff_C"] < 1e-12
    assert dbl["size_pi80_hi_max_diff_C"] < 1e-12
    assert dbl["time_max_abs_diff_min"] < 1e-12
    assert dbl["time_pi80_lo_max_diff_min"] < 1e-12
    assert dbl["time_pi80_hi_max_diff_min"] < 1e-12
    assert "float" in report["parity"]


def test_firmware_build_excludes_time_gbt_and_its_pi_constants(tmp_path):
    frozen_reg = {
        "targets": {
            "remaining_rise_C": {
                "gbt_conformal_80": {
                    "global": [-1.0, 2.0],
                    "by_pred_cause": {"non_irradiance": [-0.8, 1.5], "irradiance": [-1.2, 2.5], "mixed": [-1.0, 3.0]},
                }
            },
            "time_to_peak_min": {
                "gbt_conformal_80": {
                    "global": [-3.0, 5.0],
                    "by_pred_cause": {"non_irradiance": [-2.0, 4.0], "irradiance": [-3.5, 6.0], "mixed": [-4.0, 8.0]},
                }
            },
        }
    }
    inc_dir = tmp_path / "esp32_inc"
    inc_dir.mkdir()
    conf_txt = sandia_cause_size_export.conformal_header_source(frozen_reg)
    (inc_dir / "nasim_cause_size_conformal.h").write_text(conf_txt, encoding="utf-8")
    (inc_dir / "nasim_cause_model.c").write_text("/* cause */\n", encoding="utf-8")
    (inc_dir / "nasim_size_model.c").write_text("/* size */\n", encoding="utf-8")

    # Conformal firmware header must hold Size-GBT constants ONLY (zero Time-GBT constants/decls)
    assert "NASIM_SIZE_PI80_LO" in conf_txt and "NASIM_SIZE_PI80_HI" in conf_txt
    assert "NASIM_TIME_PI80" not in conf_txt
    assert "nasim_time_score" not in conf_txt

    sketch = sandia_cause_size_export._prepare_isolated_logger_sketch(inc_dir, tmp_path / "sketch")
    assert (sketch / "nasim_cause_model.c").exists()
    assert (sketch / "nasim_size_model.c").exists()
    assert not (sketch / "nasim_time_model.c").exists()
    bridge = (sketch / "nasim_cause_size_bridge.c").read_text(encoding="utf-8")
    ino = (sketch / "logger.ino").read_text(encoding="utf-8")
    assert "nasim_time_score" not in bridge and "NASIM_TIME_PI80" not in bridge
    assert "ttp" not in bridge and "cs_ttp" not in ino

