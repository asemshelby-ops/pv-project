"""Part 3: Energy (J) and water per spray integration unit tests.

Verifies bus_V * current_A integration in Joules, time-weighted mean pump current, litres,
spray seconds, /ctrl_events.csv formatting, and backward compatibility with v1 (20-column)
/ctrl_events.csv files in control/analyze.py. Every trace is synthetic."""
import math
import pathlib

import numpy as np
import pandas as pd
import pytest

from control import analyze, clib
from data.schema import CTRL_EVENTS_COLUMNS, CTRL_EVENTS_CSV_VERSION

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


def test_synthetic_current_and_voltage_trace_integration():
    """Feed a piecewise-varying (V, I) synthetic trace over a 60 s spray and verify exact
    integrated energy (J and Wh), time-weighted mean current (A), litres, and spray_s."""
    c = clib.Controller([50, 100], seed=1, lockout_min=0, max_l_day=10.0, pulses_per_l=5000.0)
    r, ev = c.alarm(1000, score=0.95, g=850.0, bat_v=12.6, flow_pulses=100)
    assert r == clib.STARTED and ev.pct > 0

    # Synthetic trace segments (duration_ms, V, I, pulses_delta):
    #   0..10 s: ramp/settle at 12.6 V, 0.40 A -> 50.4 J, 4.0 A*s
    #  10..40 s: steady spray at 12.4 V, 0.70 A -> 260.4 J, 21.0 A*s
    #  40..50 s: voltage droop at 12.0 V, 0.60 A -> 72.0 J, 6.0 A*s
    #  50..60 s: late spray at 12.2 V, 0.50 A -> 61.0 J, 5.0 A*s
    # Total: E = 443.8 J (0.123278 Wh), Q = 36.0 A*s over 60 s -> mean_I = 0.600 A
    segments = [
        (10_000, 12.6, 0.40, 250),
        (30_000, 12.4, 0.70, 900),
        (10_000, 12.0, 0.60, 300),
        (10_000, 12.2, 0.50, 300),
    ]
    t = 1000
    pulses = 100
    done = None
    for dur_ms, v, i_a, dp in segments:
        steps = dur_ms // 500
        for s in range(steps):
            t += 500
            pulses_now = pulses + int(round(dp * (s + 1) / steps))
            done = c.service(t, True, flow_pulses=pulses_now, pump_w=float("nan"),
                             pump_v=v, pump_i=i_a)
        pulses += dp

    assert done is not None and clib.END[done.end] == "done"
    assert done.sprayed_ms == 60_000
    assert done.flow_pulses == 1750
    assert done.pump_j == pytest.approx(443.8, abs=0.05)
    assert done.pump_wh == pytest.approx(443.8 / 3600.0, abs=1e-4)
    assert done.mean_pump_i == pytest.approx(0.600, abs=1e-3)

    line = clib.event_line(done, "2026-11-25,09:00:00", "controller", pulses_per_l=5000.0)
    f = dict(zip(CTRL_EVENTS_COLUMNS, line.split(",")))
    assert CTRL_EVENTS_CSV_VERSION == 2
    assert f["sprayed_s"] == "60.0"
    assert f["litres"] == "0.350"
    assert f["pump_J"] == "443.8"
    assert f["mean_pump_I"] == "0.600"
    assert float(f["pump_Wh"]) == pytest.approx(443.8 / 3600.0, abs=2e-4)


def test_nan_samples_in_trace_do_not_poison_energy_or_mean_current():
    c = clib.Controller([50, 100], seed=1, lockout_min=0)
    c.alarm(0, flow_pulses=0)
    # First 5 s: INA226 not ready yet (NaN) -> skipped cleanly
    assert c.service(5_000, True, flow_pulses=10, pump_w=float("nan"),
                     pump_v=float("nan"), pump_i=float("nan")) is None
    # Remaining 55 s: 12.0 V * 0.5 A = 6.0 W -> 330.0 J, mean_I = 0.500 A over the 55 s valid span
    done = c.service(60_000, True, flow_pulses=500, pump_w=float("nan"), pump_v=12.0, pump_i=0.5)
    assert done is not None
    assert done.pump_j == pytest.approx(330.0, abs=0.1)
    assert done.mean_pump_i == pytest.approx(0.500, abs=1e-3)


def test_arm_zero_and_skipped_events_format_new_columns_cleanly():
    seed = 1
    while clib.block_order(seed, 0, 2)[0] != 0:
        seed += 1
    c = clib.Controller([0, 50], seed=seed, lockout_min=0)
    c.alarm(0)
    done = c.service(60_000, False)
    f0 = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(done).split(",")))
    assert f0["pump_J"] == "0.0" and f0["mean_pump_I"] == "0.000"

    _, skipped = c.alarm(120_000, g=100.0)
    fs = dict(zip(CTRL_EVENTS_COLUMNS, clib.event_line(skipped).split(",")))
    assert fs["skip"] == "g_low" and fs["pump_J"] == "" and fs["mean_pump_I"] == ""


def test_analyze_reads_both_old_20col_and_new_22col_ctrl_events(tmp_path):
    """Backward compatibility: old v1 (20-col) ctrl_events.csv still loads in control.analyze."""
    old_cols = CTRL_EVENTS_COLUMNS[:20]
    old_dir = tmp_path / "old"
    new_dir = tmp_path / "new"
    old_dir.mkdir()
    new_dir.mkdir()

    old_row = "1,2026-11-25,09:00:00,1000,natural,1,50,0,0,1,0.9500,850,12.600,controller,60.0,1000,0.200,0.1000,done,"
    (old_dir / "ctrl_events.csv").write_text(",".join(old_cols) + "\n" + old_row + "\n")
    e_old = analyze.read_events(old_dir)
    assert len(e_old) == 1 and math.isnan(e_old["pump_J"].iloc[0]) and math.isnan(e_old["mean_pump_I"].iloc[0])

    new_row = old_row + ",360.0,0.500"
    (new_dir / "ctrl_events.csv").write_text(",".join(CTRL_EVENTS_COLUMNS) + "\n" + new_row + "\n")
    e_new = analyze.read_events(new_dir)
    assert e_new["pump_J"].iloc[0] == pytest.approx(360.0)
    assert e_new["mean_pump_I"].iloc[0] == pytest.approx(0.500)

    # per_event computes pump_J from pump_Wh * 3600 on old files and uses pump_J directly on new files
    t = pd.date_range("2026-11-25 08:55", periods=100, freq="10s", tz="UTC")
    rows = pd.DataFrame({
        "t_utc": t, "irradiance": 850.0, "power": 70.0, "event_id": np.nan,
        "load_mode": "controller", **{f"T{k}": 45.0 for k in range(1, 6)},
    })
    pe_old = analyze.per_event(rows, e_old)
    pe_new = analyze.per_event(rows, e_new)
    assert pe_old["pump_J"].iloc[0] == pytest.approx(360.0)
    assert pe_new["pump_J"].iloc[0] == pytest.approx(360.0)
