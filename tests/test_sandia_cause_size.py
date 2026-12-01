"""Tests for Step 2: alarm-time causal zero-wind features & 3-class cause classifier."""
import m2cgen
import numpy as np
import pandas as pd

from analysis import sandia_cause_size, sandia_ingest, sandia_spikes
from tests.test_sandia_real_train import _make_1min_val_days


def test_alarm_features_are_strictly_causal_and_wind_independent():
    frame = _make_1min_val_days(n_days=2, n_per_day=240, start_date="2020-04-01")
    X0, _ = sandia_cause_size.build_alarm_features_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    assert X0.shape == (len(frame), 18)
    assert "wind" not in " ".join(sandia_cause_size.ALL_NAMES).lower()

    # 1. Perturbing wind everywhere must produce BIT-IDENTICAL 18 features
    frame_wind = frame.copy()
    frame_wind["wind"] = 999.0
    Xw, _ = sandia_cause_size.build_alarm_features_1min(frame_wind, site=sandia_ingest.DEFAULT_SITE)
    np.testing.assert_array_equal(X0, Xw)

    # 2. Perturbing future rows (t >= 80) must NOT change any feature at t < 80
    frame_fut = frame.copy()
    frame_fut.loc[80:, "irradiance"] = 1234.0
    frame_fut.loc[80:, "T_ambient"] = 55.0
    Xf, _ = sandia_cause_size.build_alarm_features_1min(frame_fut, site=sandia_ingest.DEFAULT_SITE)
    np.testing.assert_array_equal(X0[:80], Xf[:80])


def test_cause_classifier_train_eval_and_m2cgen_export(tmp_path):
    rng = np.random.default_rng(7)
    rows = []
    days = [f"2020-03-{d:02d}" for d in range(1, 21)]
    for i in range(150):
        c_idx = i % 3
        cname = sandia_cause_size.CAUSE_CLASSES[c_idx]
        # Distinct synthetic signal: non_irr low dg_2m/g_rise, irr high dg_2m/g_rise, mixed middle
        dg2 = (-5.0 if c_idx == 0 else (350.0 if c_idx == 1 else 110.0)) + rng.normal(0, 35.0)
        gr10 = (15.0 if c_idx == 0 else (480.0 if c_idx == 1 else 160.0)) + rng.normal(0, 40.0)
        rec = {
            "event_id": i, "row_idx": i * 10, "date_local": days[i % len(days)],
            "cause": cname, "cause_idx": c_idx,
            "remaining_rise_C": float(max(0.0, 2.0 + c_idx + rng.normal(0, 0.5))),
            "time_to_peak_min": float(max(0.0, 5.0 + 2.0 * c_idx + rng.normal(0, 1.0))),
        }
        for fname in sandia_cause_size.ALL_NAMES:
            rec[fname] = float(rng.normal(0, 1))
        rec["dg_2m"] = float(dg2)
        rec["g_rise_10m"] = float(max(0.0, gr10))
        rec["g_change_2m"] = float(dg2 / 500.0)
        rec["rise_2m"] = float(0.8 + 0.3 * c_idx + rng.normal(0, 0.1))
        rows.append(rec)

    df_all = pd.DataFrame(rows)
    val_df = df_all.iloc[:105].reset_index(drop=True)
    test_df = df_all.iloc[105:].reset_index(drop=True)
    val_days = sorted(val_df["date_local"].unique())
    test_days = sorted(test_df["date_local"].unique())

    vres = sandia_cause_size.train_cause_on_val(val_df, val_days, out_dir=tmp_path, log=lambda *_: None)
    dump = vres["model"].booster_.dump_model()
    assert len(dump["tree_info"]) <= max(sandia_cause_size.CAUSE_N_ESTIMATORS) * 3
    # Verify m2cgen exports 3-class LightGBM cleanly to C
    c_code = m2cgen.export_to_c(vres["model"], function_name="nasim_cause_score")
    assert "void nasim_cause_score(" in c_code and "softmax(" in c_code and "3 * sizeof(double)" in c_code

    frozen_before = (tmp_path / "val_artifacts" / "frozen_cause_val.json").read_text(encoding="utf-8")
    tres = sandia_cause_size.eval_cause_once_on_test(
        test_df, pd.DataFrame(), test_days, out_dir=tmp_path, n_boot=50, seed=0, log=lambda *_: None
    )
    assert (tmp_path / "val_artifacts" / "frozen_cause_val.json").read_text(encoding="utf-8") == frozen_before
    assert (tmp_path / "test_cause_results.csv").exists()
    assert (tmp_path / "test_cause_summary.json").exists()
    cm = np.array(tres["summary"]["models"]["Cause-GBT"]["metrics"]["confusion_matrix"])
    assert cm.shape == (3, 3) and cm.sum() == len(test_df)
    assert tres["summary"]["models"]["Cause-GBT"]["metrics"]["balanced_accuracy"] > 0.75
    paired_gr = tres["summary"]["paired_cause_gbt_vs_grise10m"]
    for kk in ("balanced_accuracy", "accuracy", "macro_f1", "binary_non_irr_accuracy"):
        entry = paired_gr[kk]
        assert np.isclose(entry["diff"], entry["cause_gbt"] - entry["g_rise_10m"])
        assert entry["ci_95"][0] <= entry["ci_95"][1]
    gbt_row = tres["results"][tres["results"]["model"] == "Cause-GBT"].iloc[0]
    assert np.isclose(gbt_row["diff_vs_grise10m_balanced_accuracy"], paired_gr["balanced_accuracy"]["diff"])
    assert gbt_row["diff_vs_grise10m_balanced_accuracy_lo"] <= gbt_row["diff_vs_grise10m_balanced_accuracy_hi"]


def test_size_and_duration_regressors_conformal_intervals_and_m2cgen_export(tmp_path):
    rng = np.random.default_rng(19)
    rows = []
    days = [f"2020-04-{d:02d}" for d in range(1, 21)]
    for i in range(180):
        c_idx = i % 3
        cname = sandia_cause_size.CAUSE_CLASSES[c_idx]
        r2 = float(max(0.1, 0.5 + 0.6 * c_idx + rng.normal(0, 0.25)))
        gr10 = float(max(0.0, 20.0 + 220.0 * c_idx + rng.normal(0, 40.0)))
        rem = float(max(0.0, 1.0 + 2.2 * r2 + 0.004 * gr10 + rng.normal(0, 0.5)))
        ttp = float(max(0.0, 3.0 + 3.5 * c_idx + 1.5 * r2 + rng.normal(0, 1.0)))
        rec = {
            "event_id": i, "row_idx": i * 10, "date_local": days[i % len(days)],
            "cause": cname, "cause_idx": c_idx,
            "cause_oof_pred": cname, "cause_pred_gbt": cname,
            "remaining_rise_C": rem, "time_to_peak_min": ttp,
        }
        for fname in sandia_cause_size.ALL_NAMES:
            rec[fname] = float(rng.normal(0, 1))
        rec["rise_2m"] = r2
        rec["g_rise_10m"] = gr10
        rows.append(rec)

    df_all = pd.DataFrame(rows)
    val_df = df_all.iloc[:120].reset_index(drop=True)
    test_df = df_all.iloc[120:].reset_index(drop=True)
    val_days = sorted(val_df["date_local"].unique())
    test_days = sorted(test_df["date_local"].unique())

    rv = sandia_cause_size.train_regressors_on_val(val_df, val_days, out_dir=tmp_path, log=lambda *_: None)
    for tgt, fn_name in (("remaining_rise_C", "nasim_size_score"), ("time_to_peak_min", "nasim_time_score")):
        dump = rv["models"][tgt].booster_.dump_model()
        assert len(dump["tree_info"]) <= max(sandia_cause_size.REG_N_ESTIMATORS)
        c_code = m2cgen.export_to_c(rv["models"][tgt], function_name=fn_name)
        assert f"double {fn_name}(" in c_code

    frozen_before = (tmp_path / "val_artifacts" / "frozen_reg_val.json").read_text(encoding="utf-8")
    rt = sandia_cause_size.eval_regressors_once_on_test(
        test_df, pd.DataFrame(), test_days, out_dir=tmp_path, n_boot=50, seed=0, log=lambda *_: None
    )
    assert (tmp_path / "val_artifacts" / "frozen_reg_val.json").read_text(encoding="utf-8") == frozen_before
    assert (tmp_path / "test_reg_results.csv").exists()
    assert (tmp_path / "test_reg_summary.json").exists()

    p = rt["predictions"]
    assert (p["size_pred_gbt"] >= 0.0).all() and (p["time_pred_gbt"] >= 0.0).all()
    assert (p["size_pi80_lo"] <= p["size_pi80_hi"]).all()
    assert (p["time_pi80_lo"] <= p["time_pi80_hi"]).all()
    assert set(rt["results"]["cause_subset"].unique()) == {"all", "non_irradiance", "irradiance", "mixed"}
    assert rt["summary"]["prereg_verdicts_reg"]["remaining_rise_C"]["MAE_all"] < 1.5

