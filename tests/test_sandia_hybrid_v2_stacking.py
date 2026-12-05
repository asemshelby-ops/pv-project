"""Unit tests for Experiment D: OOF GRU + NASIM features -> meta-GBT stacking."""
import numpy as np

from analysis import (
    sandia_hybrid_v2_stacking as exp_d,
    sandia_ingest,
    sandia_spikes,
)
from tests.test_sandia_real_train import _make_1min_val_days


def test_exp_d_stacking_end_to_end_synthetic(tmp_path):
    val_f = _make_1min_val_days(n_days=8, n_per_day=240, start_date="2020-03-01")
    test_f = _make_1min_val_days(n_days=4, n_per_day=240, start_date="2020-07-17")
    val_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    test_f.attrs["site"] = sandia_ingest.DEFAULT_SITE
    val_e = sandia_spikes.label_1min(val_f, site=sandia_ingest.DEFAULT_SITE)
    test_e = sandia_spikes.label_1min(test_f, site=sandia_ingest.DEFAULT_SITE)

    res = exp_d.run_stacking_experiment(
        val_f, val_e, test_f, test_e,
        site=sandia_ingest.DEFAULT_SITE,
        freeze_dir=None,
        out_dir=tmp_path / "exp_d",
        docs_summary=tmp_path / "exp_d_summary.json",
        exp_c_runs_dir=None,
        raw_5seed_cache=None,
        seeds=(0, 1),
        run_n14=False,
        epochs=2,
        batch_size=128,
        patience=2,
        n_folds=3,
        n_boot=30,
        workers=1,
        resume=False,
        log=lambda *_: None,
    )
    assert len(res["summary_df"]) == 2  # val_calibrated + test_matched
    assert len(res["per_seed"]) == 4    # 2 seeds x 2 eval modes
    assert res["summary"]["cost_estimate"]["is_estimate"] is True
    assert res["summary"]["cost_estimate"]["esp32_feasible"] is True
    assert (tmp_path / "exp_d_summary.json").exists()
    for s in ("0", "1"):
        imp = res["summary"]["per_seed_meta"][s]["feature_importance"]
        assert len(imp) == 11
        assert any(x["feature"] == "gru_score" for x in imp)
