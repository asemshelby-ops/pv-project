"""dl.score_all: split, TEST lock, label override, verdict logic, 1-min frame."""
import json

import numpy as np
import pandas as pd
import pytest

from data.schema import BACK_SENSORS
from dl import score_all as sa


def _days(n_complete=10, short_day="2023-01-20"):
    t = [pd.date_range(f"2023-01-{d:02d} 06:00", periods=720, freq="1min") for d in range(1, n_complete + 1)]
    t.append(pd.date_range(f"{short_day} 06:00", periods=100, freq="1min"))       # incomplete day
    t = pd.DatetimeIndex(np.concatenate(t))
    df = pd.DataFrame({"t_local": t, "Tm": 40.0, "Ta": 30.0, "G": 800.0, "wind": np.nan, "P": np.nan})
    df.attrs = {"dt_s": 60.0}
    return df


def test_default_split_is_d3_50_15_15_20_of_complete_days_in_time_order():
    f = sa.default_split(_days(20, short_day="2023-01-25"))
    assert [len(f[k]) for k in ("fit", "tune", "val", "test")] == [10, 3, 3, 4]
    assert f["fit"][-1] < f["tune"][0] <= f["tune"][-1] < f["val"][0] <= f["val"][-1] < f["test"][0]
    assert "2023-01-25" not in sum(f.values(), [])                                 # incomplete day left out
    assert sa.scored_folds(f, unlock=False) == ["tune", "val"]                     # TEST locked by default


def test_split_file_takes_ranges_and_refuses_overlap(tmp_path):
    days = [f"2023-01-{d:02d}" for d in range(1, 11)]
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"fit": ["2023-01-01", "2023-01-05"], "tune": ["2023-01-06", "2023-01-07"],
                             "val": ["2023-01-08", "2023-01-08"], "test": ["2023-01-09", "2023-01-10"]}))
    f = sa.split_from_file(p, days)
    assert len(f["fit"]) == 5 and f["val"] == ["2023-01-08"] and len(f["test"]) == 2
    p.write_text(json.dumps({"fit": ["2023-01-01", "2023-01-06"], "tune": ["2023-01-06", "2023-01-07"]}))
    with pytest.raises(SystemExit, match="overlap"):
        sa.split_from_file(p, days)


def test_test_fold_is_locked_by_default():
    folds = {"fit": ["a"], "tune": ["b"], "val": ["c"], "test": ["d"]}
    assert sa.scored_folds(folds, unlock=False) == ["tune", "val"]
    assert sa.scored_folds(folds, unlock=True) == ["tune", "val", "test"]


def test_unlock_needs_clean_tree_is_recorded_once_and_force_is_flagged(tmp_path):
    dirty = lambda *a: " M file.py" if a[0] == "status" else "abc123"
    clean = lambda *a: "" if a[0] == "status" else "abc123"
    with pytest.raises(SystemExit, match="not clean"):
        sa.unlock_test(tmp_path, tmp_path / "run1", False, git=dirty)
    rec = sa.unlock_test(tmp_path, tmp_path / "run1", False, git=clean)
    assert rec["commit"] == "abc123" and not rec["forced_rerun"]
    assert json.loads((tmp_path / "TEST_EVALUATED.json").read_text())["commit"] == "abc123"
    with pytest.raises(SystemExit, match="already scored once"):
        sa.unlock_test(tmp_path, tmp_path / "run2", False, git=clean)
    assert sa.unlock_test(tmp_path, tmp_path / "run2", True, git=clean)["forced_rerun"]


def test_label_override_reads_starts_with_default_end_and_offsets(tmp_path):
    p = tmp_path / "labels.csv"
    p.write_text("start\n2023-07-01T09:00:00Z\n2023-07-01T12:30:00+03:00\n")
    ev = sa.external_events(p, 3.0)
    assert list(ev["start"]) == [pd.Timestamp("2023-07-01 12:00"), pd.Timestamp("2023-07-01 12:30")]
    assert (ev["end"] - ev["start"] == sa.END_DEFAULT).all() and ev["valid"].all()
    assert set(ev["class"]) == {"spike"} and set(ev["cause"]) == {"external"}
    p.write_text("start,end\n2023-07-01 12:00,2023-07-01 11:00\n")
    with pytest.raises(SystemExit, match="after"):
        sa.external_events(p, 3.0)
    p.write_text("t\n2023-07-01 12:00\n")
    with pytest.raises(SystemExit, match="start"):
        sa.external_events(p, 3.0)


def test_verdict_needs_ci_above_zero_and_fa_within_budget():
    assert sa.verdict("GRU", "NASIM", [0.1, 0.02, 0.2], 0.1) == "GRU beats NASIM"
    assert "no difference" in sa.verdict("GRU", "NASIM", [0.1, 0.02, 0.2], 0.3)     # FA over budget
    assert "no difference" in sa.verdict("GRU", "NASIM", [0.05, -0.01, 0.1], 0.1)
    assert sa.verdict("GRU", "NASIM", [-0.1, -0.2, -0.02], 0.1) == "NASIM beats GRU"
    assert "not deployable" in sa.verdict("GRU", "NASIM", [0.1, 0.02, 0.2], 0.1, size_kb=80.0)


def test_frame_1min_mean_is_tm_and_segments_break_at_gaps_and_days():
    t = pd.DatetimeIndex(list(pd.date_range("2023-01-01 10:00", periods=5, freq="1min"))
                         + list(pd.date_range("2023-01-01 10:10", periods=3, freq="1min"))
                         + list(pd.date_range("2023-01-02 10:00", periods=2, freq="1min")))
    df = pd.DataFrame({"t_local": t, "Tm": np.arange(10.0) + 40, "Ta": 30.0, "G": 800.0, "wind": 1.0})
    f = sa.frame_1min(df)
    np.testing.assert_array_equal(f[BACK_SENSORS].mean(axis=1), df["Tm"])
    assert list(f["segment"]) == [0] * 5 + [1] * 3 + [2] * 2
