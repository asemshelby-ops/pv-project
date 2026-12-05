"""Unit tests for Experiment A (physics ablation of NASIM-GBT) and shared hybrid-v2 helpers."""
import numpy as np
import pandas as pd

from analysis import (
    sandia_hybrid_v2_ablation as exp_a,
    sandia_hybrid_v2_common as hv2,
    sandia_ingest,
    sandia_spikes,
)
from tests.test_sandia_real_train import _make_1min_val_days


def test_ablation_feature_sets_and_cost_estimates(tmp_path):
    val_f = _make_1min_val_days(n_days=8, n_per_day=240, start_date="2020-03-01")
    test_f = _make_1min_val_days(n_days=6, n_per_day=240, start_date="2020-07-17")
    val_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    test_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    val_e = sandia_spikes.label_1min(val_f, site=sandia_ingest.DEFAULT_SITE)
    test_e = sandia_spikes.label_1min(test_f, site=sandia_ingest.DEFAULT_SITE)

    res = exp_a.run_ablation_experiment(
        val_f, val_e, test_f, test_e,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path / "exp_a",
        docs_summary=tmp_path / "exp_a_summary.json",
        n_folds=3,
        n_boot=50,
        run_n14=False,
        log=lambda *_: None,
    )
    df = res["results"]
    assert len(df) == 6  # 3 ablation variants x 2 eval modes
    assert set(df["eval_mode"]) == {"val_calibrated", "test_matched"}
    assert set(df["n_features"]) == {10, 8, 7}
    assert all(df["esp32_feasible_est"])
    for col in ("alarm_to_peak_med_min", "frac_rise_rem_med", "diff_vs_v1_recall_non_irradiance"):
        assert col in df.columns
    assert (tmp_path / "exp_a" / "exp_a_ablation_results.csv").exists()
    assert (tmp_path / "exp_a_summary.json").exists()


def test_cost_estimators_return_sensible_estimates():
    g5 = hv2.estimate_gru_cost(in_ch=5, hidden_dim=32, head_dim=32, lookback=11)
    g6 = hv2.estimate_gru_cost(in_ch=6, hidden_dim=32, head_dim=32, lookback=11, has_thermal_model=True)
    assert g5["params"] == 5761
    assert g6["params"] == 5857
    assert g6["is_estimate"] is True
    assert g6["label"] == "[ESTIMATE]"
    assert g6["esp32_feasible"] is True
    assert g6["flash_kib"] > g5["flash_kib"]
    assert g6["ops_per_inference"] > g5["ops_per_inference"]
