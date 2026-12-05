"""Unit test for the Hybrid v2 summary figure generator."""
from analysis import sandia_hybrid_v2_figures as figs


def test_make_hybrid_v2_figure_smoke(tmp_path):
    def _srow(model, mode, wl, diff, ops=280, kib=37.5):
        return {
            "model": model, "eval_mode": mode,
            "test_recall_non_irradiance": wl,
            "diff_vs_v1_recall_non_irradiance": diff,
            "diff_vs_v1_recall_non_irradiance_lo": diff - 0.02,
            "diff_vs_v1_recall_non_irradiance_hi": diff + 0.02,
            "ops_per_inf_est": ops, "flash_kib_est": kib,
        }

    def _mrow(model, mode, wl, diff, ops=86000, kib=30.0):
        return {
            "model": model, "eval_mode": mode,
            "test_recall_non_irradiance_mean": wl,
            "diff_vs_v1_recall_non_irradiance_mean": diff,
            "diff_vs_v1_recall_non_irradiance_day_seed_lo": diff - 0.03,
            "diff_vs_v1_recall_non_irradiance_day_seed_hi": diff + 0.03,
            "ops_per_inf_est": ops, "flash_kib_est": kib,
        }

    exp_a = {"results": [
        _srow("A1: Full 10 features (v1.0)", "test_matched", 0.90, 0.0),
        _srow("A1: Full 10 features (v1.0)", "val_calibrated", 0.78, 0.0),
        _srow("A2: No cusum_d/S (8 feat.)", "test_matched", 0.89, -0.01),
        _srow("A2: No cusum_d/S (8 feat.)", "val_calibrated", 0.78, 0.0),
        _srow("A3: No physics (7 feat.)", "test_matched", 0.86, -0.04),
        _srow("A3: No physics (7 feat.)", "val_calibrated", 0.79, 0.01),
    ]}
    exp_b = {
        "full_val_results": [
            _srow("B: Recal physics (u0,u1,C; v_cal)", "test_matched", 0.91, 0.01),
            _srow("B: Recal physics (u0,u1,C; v_cal)", "val_calibrated", 0.79, 0.01),
        ],
        "learning_curve_summary": [
            {"detector": d, "n_days": n, "rand_med_test_recall_non_irradiance": 0.6 + 0.002 * n}
            for d in ("NASIM-GBT (frozen Makkah)", "B: Recal physics (u0,u1,C; v_cal)", "CUSUM")
            for n in (7, 14, 30, 167)
        ],
    }
    exp_c = {
        "full_val_summary": [
            _mrow("GRU (10-min raw, 5-ch ref)", "test_matched", 0.97, 0.07),
            _mrow("GRU (10-min raw, 5-ch ref)", "val_calibrated", 0.95, 0.17),
            _mrow("C: Physics-informed GRU (6-ch)", "test_matched", 0.96, 0.06, ops=88000, kib=29.0),
            _mrow("C: Physics-informed GRU (6-ch)", "val_calibrated", 0.94, 0.16, ops=88000, kib=29.0),
        ],
        "small_n_summary": [
            {"model": m, "n_days": n, "rand_med_test_recall_non_irradiance": 0.75 + 0.005 * n}
            for m in ("GRU (10-min raw, 5-ch ref)", "C: Physics-informed GRU (6-ch)")
            for n in (14, 30)
        ],
    }
    exp_d = {
        "full_val_summary": [
            _mrow("D: Stacking (NASIM + OOF GRU -> GBT)", "test_matched", 0.96, 0.06, ops=86300, kib=67.0),
            _mrow("D: Stacking (NASIM + OOF GRU -> GBT)", "val_calibrated", 0.93, 0.15, ops=86300, kib=67.0),
        ],
        "n14_summary": {"rand_med_valcal_WL": 0.72},
    }

    p = figs.make_hybrid_v2_figure(exp_a, exp_b, exp_c, exp_d, out_dir=tmp_path)
    assert p.exists()
    assert p.stat().st_size > 10_000
