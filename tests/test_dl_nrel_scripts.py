"""Unit tests for NREL System 4 fetch/convert and exploratory drift scripts."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from dl import exploratory_ensemble_drift as eed
from dl import nrel_sys4_fetch as nsf


def test_day_url_format():
    url = nsf.day_url(dt.date(2015, 1, 5))
    assert url == (
        "https://oedi-data-lake.s3.amazonaws.com/pvdaq/parquet/pvdata/"
        "system_id=4/year=2015/month=1/day=5/system_4__date_2015_01_05.snappy.000.parquet"
    )


def test_convert_long_frame_masks_sentinels_and_pivots_all_metrics():
    ts = [pd.Timestamp("2016-09-06 12:37:00"), pd.Timestamp("2016-09-06 12:39:00")]
    raw = pd.DataFrame({
        "measured_on": [ts[0]] * 7 + [ts[1]] * 6,
        "metric_id": [313, 314, 320, 321, 322, 323, 999, 313, 314, 320, 321, 322, 323],
        "value": [
            -7999.0, 10.5, 25.0, -7999.0, 50.0, 51.0, 123.0,   # -7999 masked; unknown 999 dropped
            -1078.625, 11.0, 26.0, 52.0, 53.0, 54.0,            # partial-minute -7999 average masked
        ],
    })
    wide = nsf.convert_long_frame(raw)
    assert list(wide.columns) == nsf.OUT_COLS
    assert len(wide) == 2
    assert pd.isna(wide.loc[0, "poa_irradiance"])
    assert pd.isna(wide.loc[0, "module_temp_1"])
    assert wide.loc[0, "module_temp_2"] == pytest.approx(50.0)
    assert wide.loc[0, "module_temp_3"] == pytest.approx(51.0)
    assert pd.isna(wide.loc[1, "poa_irradiance"])
    assert wide.loc[1, "ambient_temp"] == pytest.approx(26.0)


def test_convert_long_frame_empty_returns_schema():
    empty = pd.DataFrame(columns=["measured_on", "metric_id", "value"])
    wide = nsf.convert_long_frame(empty)
    assert list(wide.columns) == nsf.OUT_COLS
    assert wide.empty


def test_pick_with_cap_respects_budget_and_tie_breakers():
    scored = [
        (0.90, {"recall": 0.85, "recall_non_irradiance": 0.70, "FA_per_day": 0.25}),
        (0.92, {"recall": 0.75, "recall_non_irradiance": 0.60, "FA_per_day": 0.14}),
        (0.94, {"recall": 0.75, "recall_non_irradiance": 0.65, "FA_per_day": 0.14}),
        (0.96, {"recall": 0.75, "recall_non_irradiance": 0.65, "FA_per_day": 0.14}),
    ]
    thr, st, met = eed.pick_with_cap(scored, cap=0.15)
    assert met is True
    assert thr == pytest.approx(0.96)  # tie -> higher lull recall -> stricter threshold
    assert st["recall"] == pytest.approx(0.75)

    # When no threshold meets the cap, falls back to lowest FA/day (then highest recall, stricter)
    thr_fb, _, met_fb = eed.pick_with_cap(scored, cap=0.05)
    assert met_fb is False
    assert thr_fb == pytest.approx(0.96)


def test_rolling_alarms_is_strictly_causal(monkeypatch):
    # Verify each weekly chunk only inspects strictly past days (tune + val[:i])
    seen_windows: list[tuple[list[str], list[str]]] = []
    tune = [f"2016-01-{d:02d}" for d in range(1, 11)]
    val = [f"2016-02-{d:02d}" for d in range(1, 16)]
    dates = np.array(tune + val)
    d = {
        "days": {"tune": tune, "report": val},
        "frame": pd.DataFrame({"date": dates}),
    }
    grid = np.array([0.5, 0.9])
    monkeypatch.setattr(eed, "P_GRID_DENSE", grid)
    pre = {0.5: np.ones(len(dates), dtype=bool), 0.9: np.zeros(len(dates), dtype=bool)}

    def fake_evaluate(_d, alarms, win):
        seen_windows.append((list(win), []))
        is_loose = bool(alarms.all())
        # Make loose fail cap once any Feb day enters the trailing window
        fa = 0.30 if (is_loose and any(x.startswith("2016-02") for x in win)) else 0.10
        rec = 0.80 if is_loose else 0.60
        n_det = round(rec * 10)
        ev = pd.DataFrame({"detected": [True] * n_det + [False] * (10 - n_det),
                           "cause": ["non_irradiance"] * 10})
        day = pd.DataFrame({"fp": [fa * len(win)], "obs_h": [12.0 * len(win)]})
        return ev, day

    monkeypatch.setattr(eed.dg, "evaluate", fake_evaluate)
    alarms, thrs = eed.rolling_alarms(d, np.zeros(len(dates)), window_days=5, cap=0.15, step_days=7, precomputed=pre)

    # 15 val days -> 3 chunks (7, 7, 1); chunk 0 sees only Jan days (thr=0.5), chunks 1 & 2 see Feb days (thr=0.9)
    assert thrs == [0.5, 0.9, 0.9]
    assert alarms[10:17].all()
    assert not alarms[17:].any()
    # Every evaluated window must contain ONLY days strictly before its target chunk
    chunk_starts = [val[0], val[7], val[14]]
    for idx, (win, _) in enumerate(seen_windows):
        chunk_start = chunk_starts[idx // len(grid)]
        assert max(win) < chunk_start
        assert len(win) == 5
