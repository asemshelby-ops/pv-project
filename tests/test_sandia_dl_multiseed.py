"""Tests for the 5-seed Sandia DL benchmark runner (`analysis/sandia_dl_multiseed.py`)."""
import numpy as np

from analysis import sandia_dl_benchmark, sandia_dl_multiseed, sandia_ingest, sandia_spikes
from tests.test_sandia_real_train import _make_1min_val_days


def test_multiseed_matches_single_seed_and_multiprocess_bit_exact(tmp_path):
    val_frame = _make_1min_val_days(n_days=6, n_per_day=240, start_date="2020-03-01")
    test_frame = _make_1min_val_days(n_days=4, n_per_day=240, start_date="2020-07-17")
    val_ev = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    test_ev = sandia_spikes.label_1min(test_frame, site=sandia_ingest.DEFAULT_SITE)

    specs = (("1D-CNN (10-min raw)", "seq10", 10),)
    ref = sandia_dl_benchmark.run_dl_benchmark(
        val_frame, val_ev, test_frame, test_ev,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path / "ref",
        model_specs=specs,
        epochs=2,
        batch_size=128,
        patience=2,
        n_folds=3,
        n_boot=25,
        seed=0,
        log=lambda *_: None,
    )
    ms1 = sandia_dl_multiseed.run_multiseed_benchmark(
        val_frame, val_ev, test_frame, test_ev,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path / "ms1",
        model_specs=specs,
        seeds=(0, 1),
        epochs=2,
        batch_size=128,
        patience=2,
        n_folds=3,
        n_boot=25,
        boot_seed=0,
        workers=1,
        log=lambda *_: None,
    )
    ms2 = sandia_dl_multiseed.run_multiseed_benchmark(
        val_frame, val_ev, test_frame, test_ev,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path / "ms2",
        model_specs=specs,
        seeds=(0, 1),
        epochs=2,
        batch_size=128,
        patience=2,
        n_folds=3,
        n_boot=25,
        boot_seed=0,
        workers=2,
        log=lambda *_: None,
    )

    # Seed 0 in multiseed must match `sandia_dl_benchmark.run_dl_benchmark` identically
    for mode in ("val_calibrated", "test_matched_oracle_far"):
        r_ref = ref["results"][
            (ref["results"]["eval_mode"] == mode)
            & (ref["results"]["budget_FA_per_day"] == 0.2)
            & (ref["results"]["model"] == "1D-CNN (10-min raw)")
        ].iloc[0]
        r_ms0 = ms1["per_seed"][
            (ms1["per_seed"]["eval_mode"] == mode)
            & (ms1["per_seed"]["budget_FA_per_day"] == 0.2)
            & (ms1["per_seed"]["model"] == "1D-CNN (10-min raw)")
            & (ms1["per_seed"]["seed"] == 0)
        ].iloc[0]
        assert np.isclose(r_ref["test_recall_non_irradiance"], r_ms0["test_recall_non_irradiance"], atol=1e-12)
        assert np.isclose(r_ref["test_FA_per_day"], r_ms0["test_FA_per_day"], atol=1e-12)

        p_ref = ref["paired"][
            (ref["paired"]["eval_mode"] == mode)
            & (ref["paired"]["budget_FA_per_day"] == 0.2)
            & (ref["paired"]["model"] == "1D-CNN (10-min raw)")
            & (ref["paired"]["reference"] == "NASIM-GBT")
        ].iloc[0]
        p_ms0 = ms1["paired_per_seed"][
            (ms1["paired_per_seed"]["eval_mode"] == mode)
            & (ms1["paired_per_seed"]["budget_FA_per_day"] == 0.2)
            & (ms1["paired_per_seed"]["model"] == "1D-CNN (10-min raw)")
            & (ms1["paired_per_seed"]["reference"] == "NASIM-GBT")
            & (ms1["paired_per_seed"]["seed"] == 0)
        ].iloc[0]
        assert np.isclose(p_ref["diff_recall_non_irradiance"], p_ms0["diff_recall_non_irradiance"], atol=1e-12)
        assert np.isclose(p_ref["diff_recall_non_irradiance_lo"], p_ms0["diff_recall_non_irradiance_lo"], atol=1e-12)
        assert np.isclose(p_ref["diff_recall_non_irradiance_hi"], p_ms0["diff_recall_non_irradiance_hi"], atol=1e-12)

    # workers=2 must match workers=1 bit-for-bit
    p1 = np.load(tmp_path / "ms1" / "runs" / "1d_cnn_10_min_raw_seed0_p_test.npy")
    p2 = np.load(tmp_path / "ms2" / "runs" / "1d_cnn_10_min_raw_seed0_p_test.npy")
    assert np.array_equal(p1, p2, equal_nan=True)
    assert np.allclose(
        ms1["paired_summary"]["diff_recall_non_irradiance_day_ci_lo"],
        ms2["paired_summary"]["diff_recall_non_irradiance_day_ci_lo"],
        equal_nan=True,
    )
