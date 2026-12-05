"""Tests for Step C3: Sandia PC-only DL benchmark end-to-end runner & zero firmware touch."""
import numpy as np

from analysis import sandia_dl_benchmark, sandia_ingest, sandia_spikes
from tests.test_sandia_real_train import _make_1min_val_days


def test_dl_benchmark_end_to_end_on_synthetic_days(tmp_path):
    val_frame = _make_1min_val_days(n_days=6, n_per_day=240, start_date="2020-03-01")
    test_frame = _make_1min_val_days(n_days=4, n_per_day=240, start_date="2020-07-17")
    val_ev = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    test_ev = sandia_spikes.label_1min(test_frame, site=sandia_ingest.DEFAULT_SITE)

    subset_specs = (
        ("MLP (10 NASIM features)", "tab10", 10),
        ("1D-CNN (10-min raw)", "seq10", 10),
    )
    res = sandia_dl_benchmark.run_dl_benchmark(
        val_frame, val_ev, test_frame, test_ev,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path,
        model_specs=subset_specs,
        epochs=3,
        batch_size=128,
        patience=2,
        n_folds=3,
        n_boot=30,
        seed=0,
        log=lambda *_: None,
    )
    assert (tmp_path / "test_dl_results.csv").exists()
    assert (tmp_path / "test_dl_paired.csv").exists()
    assert (tmp_path / "test_dl_curves.csv").exists()
    assert (tmp_path / "dl_benchmark_summary.json").exists()

    df = res["results"]
    assert set(df["eval_mode"].unique()) == {"val_calibrated", "test_matched_oracle_far"}
    assert set(df["model"].unique()) == {"NASIM-GBT", "CUSUM", "MLP (10 NASIM features)", "1D-CNN (10-min raw)"}
    assert np.isfinite(df["test_FA_per_day"]).all()
    assert set(res["paired"]["reference"].unique()) == {"NASIM-GBT", "CUSUM"}
    for mkey, _, _ in subset_specs:
        assert res["summary"]["complexity"][mkey]["esp32_deployable"] is False
