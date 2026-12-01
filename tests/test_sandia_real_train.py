"""Tests for real-data Sandia training & equal-budget val-only tuning (Step 2)."""
import json

import lightgbm as lgb
import numpy as np
import pandas as pd

import config
from analysis import sandia_ingest, sandia_real_train, sandia_spikes, sandia_transfer
from data.schema import BACK_SENSORS


def _make_1min_val_days(n_days=10, n_per_day=240, start_date="2020-03-01"):
    rng = np.random.default_rng(123)
    parts = []
    for d in range(n_days):
        date = (pd.Timestamp(start_date) + pd.Timedelta(days=d)).strftime("%Y-%m-%d")
        ts = pd.date_range(f"{date} 08:00:00", periods=n_per_day, freq="1min")
        g = np.full(n_per_day, 850.0) + rng.normal(0.0, 5.0, n_per_day)
        ta = np.full(n_per_day, 22.0) + rng.normal(0.0, 0.1, n_per_day)
        t = np.full(n_per_day, 42.0) + rng.normal(0.0, 0.08, n_per_day)
        k = np.arange(20)
        # Irradiance spike
        g[45:60] = 320.0
        t[60:80] += 5.5 * (1.0 - np.exp(-k / 6.3))
        t[80:110] += 5.5 * np.exp(-np.arange(30) / 8.0)
        # Non-irradiance (wind-lull) spike
        t[140:160] += 4.5 * (1.0 - np.exp(-k / 6.3))
        t[160:190] += 4.5 * np.exp(-np.arange(30) / 8.0)
        df = pd.DataFrame({
            "date": ts.strftime("%Y-%m-%d"),
            "time": ts.strftime("%H:%M:%S"),
            "t_local": ts,
            "T_ambient": ta,
            "irradiance": np.clip(g, 0.0, 1500.0),
            "wind": np.full(n_per_day, 2.5),
            "segment": np.full(n_per_day, d, dtype=int),
        })
        for c in BACK_SENSORS:
            df[c] = t
        parts.append(df)
    return pd.concat(parts, ignore_index=True)


def test_blocked_day_folds_are_contiguous_and_disjoint():
    days = [f"2020-02-{d:02d}" for d in range(1, 21)]
    folds = sandia_real_train.blocked_day_folds(days, n_folds=5)
    assert len(folds) == 5
    flat = [d for f in folds for d in f]
    assert flat == days  # strictly contiguous chronological order, complete partition
    assert len(set(flat)) == len(days)


def test_train_and_tune_on_val_respects_esp32_limits_and_saves_frozen_artifacts(tmp_path):
    val_frame = _make_1min_val_days(n_days=10)
    val_events = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)

    res = sandia_real_train.train_and_tune_on_val(
        val_frame, val_events, site=sandia_ingest.DEFAULT_SITE,
        out_dir=tmp_path, n_folds=5, seed=0, log=lambda *_: None,
    )
    model_path = tmp_path / "val_artifacts" / "nasim_gbt_real_sandia.txt"
    frozen_path = tmp_path / "val_artifacts" / "frozen_val_selections.json"
    assert model_path.exists() and frozen_path.exists()

    booster = lgb.Booster(model_file=str(model_path))
    dump = booster.dump_model()
    assert len(dump["tree_info"]) <= config.GBT_N_ESTIMATORS
    assert dump["feature_names"] == sandia_transfer.NAMES
    assert len(dump["feature_names"]) == 10  # exact 10 NASIM features, no new ones

    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    assert frozen["nasim_selected"]["weighting"] in sandia_real_train.GBT_WEIGHTINGS
    assert frozen["nasim_selected"]["persist"] in sandia_real_train.GBT_PERSISTS
    assert frozen["tuning_grid_sizes"][sandia_transfer.CUSUM_NAME] == 460
    assert frozen["tuning_grid_sizes"][sandia_transfer.THR_TUNED] == 71
    assert frozen["tuning_grid_sizes"][sandia_transfer.SLOPE_NAME] == 93
    assert set(frozen["selections_overall"].keys()) == {"0.05", "0.1", "0.2", "0.5", "1"}


def test_evaluate_once_on_test_uses_frozen_artifacts_and_computes_paired_cusum_cis(tmp_path):
    val_frame = _make_1min_val_days(n_days=10, start_date="2020-03-01")
    val_events = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    test_frame = _make_1min_val_days(n_days=6, start_date="2020-09-01")
    test_events = sandia_spikes.label_1min(test_frame, site=sandia_ingest.DEFAULT_SITE)

    sandia_real_train.train_and_tune_on_val(
        val_frame, val_events, site=sandia_ingest.DEFAULT_SITE,
        out_dir=tmp_path, n_folds=5, seed=0, log=lambda *_: None,
    )
    frozen_before = (tmp_path / "val_artifacts" / "frozen_val_selections.json").read_text(encoding="utf-8")
    model_before = (tmp_path / "val_artifacts" / "nasim_gbt_real_sandia.txt").read_text(encoding="utf-8")

    res = sandia_real_train.evaluate_once_on_test(
        test_frame, test_events, site=sandia_ingest.DEFAULT_SITE,
        out_dir=tmp_path, n_boot=50, seed=0, include_zero_shot=False, log=lambda *_: None,
    )
    # Frozen val artifacts must be untouched
    assert (tmp_path / "val_artifacts" / "frozen_val_selections.json").read_text(encoding="utf-8") == frozen_before
    assert (tmp_path / "val_artifacts" / "nasim_gbt_real_sandia.txt").read_text(encoding="utf-8") == model_before

    for fname in (
        "test_matched_overall.csv",
        "test_matched_non_irradiance.csv",
        "test_matched_irradiance.csv",
        "test_best_f1.csv",
        "test_paired_vs_cusum.csv",
        "test_curves.csv",
        "test_summary.json",
    ):
        assert (tmp_path / fname).exists(), f"missing {fname}"

    overall = res["overall"]
    assert "test_recall_non_irradiance" in overall.columns
    assert "test_recall_non_irradiance_lo" in overall.columns
    assert "test_recall_non_irradiance_hi" in overall.columns
    paired = res["paired_vs_cusum"]
    nasim_pair = paired[(paired["selector"] == "overall")
                        & (paired["detector"] == sandia_transfer.NASIM_NAME)]
    assert len(nasim_pair) == len(sandia_real_train.BUDGETS)
    assert (nasim_pair["reference"] == sandia_transfer.CUSUM_NAME).all()
    assert {"diff_recall_non_irradiance", "diff_recall_non_irradiance_lo",
            "diff_recall_non_irradiance_hi", "diff_FA_per_day"} <= set(paired.columns)
    assert "prereg_verdict_0_2" in res["summary"]
    assert "prereg_verdict_0_5" in res["summary"]
