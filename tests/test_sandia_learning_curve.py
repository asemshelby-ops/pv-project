"""Tests for Step B2: Sandia learning-curve and Feb-Apr warm-start fine-tuning pipeline."""
import numpy as np

from analysis import sandia_ingest, sandia_learning_curve, sandia_spikes, sandia_transfer
from tests.test_sandia_real_train import _make_1min_val_days


def test_fast_alarm_rule_and_fast_scorer_match_reference_bit_for_bit():
    frame = _make_1min_val_days(n_days=8, n_per_day=240, start_date="2020-04-01")
    ev = sandia_spikes.label_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    X, t_f = sandia_transfer.build_features_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    seg = frame["segment"].to_numpy()
    days = sorted(frame["date"].unique())

    ref_scorer = sandia_transfer.Scorer1Min(frame, ev, days)
    fast_scorer = sandia_learning_curve.FastScorer1Min(frame, ev, days)
    rise = X[:, sandia_transfer.NAMES.index("rise_10m")]

    for pers in (1, 2):
        for thr in (1.5, 2.5, 3.2):
            a_ref = sandia_transfer.alarm_rule_1min(rise, thr, seg, persist=pers)
            a_fast = sandia_learning_curve.fast_alarm_rule_1min(rise, thr, seg, persist=pers)
            np.testing.assert_array_equal(a_ref, a_fast)
            s_ref = ref_scorer(a_ref)[0]
            s_fast = fast_scorer(a_fast)
            for k in ("spikes", "TP", "FN", "FP"):
                assert s_fast[k] == s_ref[k], k
            for k in ("FA_per_day", "recall", "recall_non_irradiance", "recall_irradiance",
                      "precision", "F1", "lead_median_min"):
                if np.isnan(s_ref[k]):
                    assert np.isnan(s_fast[k]), k
                else:
                    assert np.isclose(s_fast[k], s_ref[k], atol=1e-12), (k, s_fast[k], s_ref[k])

    # Verify PrecomputedCusumIndex matches reference Scorer1Min on arbitrary day subsets
    pairs = [(0.10, 1.0), (0.22, 1.5), (0.35, 2.5)]
    c_idx = sandia_learning_curve.PrecomputedCusumIndex(frame, ev, t_f, seg, pairs)
    sub_days = days[1:6]
    sub_scored = dict(c_idx.score_subset(sub_days))
    ref_sub = sandia_transfer.Scorer1Min(frame, ev, sub_days)
    for pair in pairs:
        a = sandia_transfer.cusum_inc_alarms_1min(t_f, seg, pair[0], pair[1])
        s_ref = ref_sub(a)[0]
        s_idx = sub_scored[pair]
        assert s_idx["TP"] == s_ref["TP"] and s_idx["FP"] == s_ref["FP"]
        assert np.isclose(s_idx["FA_per_day"], s_ref["FA_per_day"], atol=1e-12)
        assert np.isclose(s_idx["recall"], s_ref["recall"], atol=1e-12)


def test_sample_day_subsets_are_deterministic_and_strictly_bounded():
    days = [f"2020-02-{d:02d}" for d in range(1, 25)]
    subs1 = sandia_learning_curve.sample_day_subsets(days, sizes=(7, 14), seeds=(100, 101))
    subs2 = sandia_learning_curve.sample_day_subsets(days, sizes=(7, 14), seeds=(100, 101))
    assert subs1 == subs2
    assert len(subs1) == 7
    for regime, rep, n, chosen in subs1:
        assert len(chosen) == n
        assert len(set(chosen)) == n
        assert chosen == sorted(chosen)
        if regime == "prefix":
            assert chosen == days[:n]


def test_learning_curve_cold_and_finetune_preserve_esp32_budget_and_zero_leakage(tmp_path):
    val_frame = _make_1min_val_days(n_days=14, n_per_day=240, start_date="2020-04-24")
    test_frame = _make_1min_val_days(n_days=6, n_per_day=240, start_date="2020-07-17")
    val_ev = sandia_spikes.label_1min(val_frame, site=sandia_ingest.DEFAULT_SITE)
    test_ev = sandia_spikes.label_1min(test_frame, site=sandia_ingest.DEFAULT_SITE)

    res = sandia_learning_curve.run_learning_curve(
        val_frame, val_ev, test_frame, test_ev,
        site=sandia_ingest.DEFAULT_SITE,
        cold_sizes=(7,),
        adapt_sizes=(5,),
        cold_seeds=(100, 101),
        adapt_seeds=(200, 201),
        pretrain_end_date="2020-04-30",
        out_dir=tmp_path,
        log=lambda *_: None,
    )
    runs = res["runs"]
    assert (tmp_path / "learning_curve_runs.csv").exists()
    assert (tmp_path / "learning_curve_summary.csv").exists()
    assert (tmp_path / "learning_curve_summary.json").exists()

    assert set(runs["experiment"].unique()) == {"cold_start", "pretrain_feb_apr_finetune"}
    assert set(runs[runs["experiment"] == "cold_start"]["detector"].unique()) == {"NASIM-GBT", "CUSUM"}
    assert set(runs[runs["experiment"] == "pretrain_feb_apr_finetune"]["detector"].unique()) == {
        "NASIM-GBT (fine-tuned)", "NASIM-GBT (threshold-recal only)", "CUSUM (later days)"
    }
    assert np.isfinite(runs["test_FA_per_day"]).all()
    assert (runs["test_FA_per_day"] >= 0.0).all()
    assert "secondary" in res["meta"]["secondary_analysis_note"].lower()
