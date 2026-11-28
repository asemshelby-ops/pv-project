"""Tests for audit fixes in analysis/events.py, analysis/ingest.py, and control/analyze.py
(C3 spray censoring, C4 prev_arm covariate, C5 carry-over flag, C6 pre-alarm exclusion,
ANCOVA model, inverted gamma bounds, negative-control matching)."""
import numpy as np
import pandas as pd
import pytest

import config
from analysis import events, fake_logger, ingest
from control import analyze


def test_negative_control_marker_matches_rise_after_press():
    """events.label must match negative_control spikes occurring AFTER the marker press
    (within [t - 2 min, t + 10 min]), not only in the 2 min before it."""
    n = 600
    ts = pd.date_range("2026-12-01 09:00:00", periods=n, freq="10s")
    t_mod = np.full(n, 40.0)
    k = np.arange(n - 200)
    t_mod[200:] += 5.0 * (1 - np.exp(-k * config.DT_S / 380.0))
    frame = pd.DataFrame({
        "t_local": ts, "date": ts.strftime("%Y-%m-%d"), "time": ts.strftime("%H:%M:%S"),
        "T1": t_mod, "T2": t_mod, "T3": t_mod, "T4": t_mod, "T5": t_mod,
        "T_ambient": 30.0, "irradiance": 800.0, "segment": 0,
    })
    # Marker pressed 2 minutes BEFORE the onset at index 200 (09:33:20)
    marker_t = ts[200] - pd.Timedelta(minutes=2)
    tests = pd.DataFrame([{"on": marker_t, "off": marker_t, "origin": "negative_control"}])
    ev = events.label(frame, tests=tests)
    sp = ev[ev["class"] == "spike"]
    assert len(sp) == 1
    assert sp.iloc[0]["origin"] == "negative_control"


def test_spray_windows_exclude_active_spray_and_lockout_for_c3():
    """C3: periods where the control loop sprayed (arm > 0) plus lockout must be extractable
    as excluded windows so detection validation uses only no-spray / 0% periods."""
    ts = pd.date_range("2026-12-01 09:00:00", periods=300, freq="10s")
    df = pd.DataFrame({
        "t_local": ts,
        "ctrl_mode": ["auto"] * 300,
        "event_id": pd.array([pd.NA] * 300, dtype="Int64"),
        "arm": pd.array([pd.NA] * 300, dtype="Int64"),
    })
    # Event 1 (arm 0 = no spray): indices 20..26 -> must NOT be excluded when arm_zero_ok=True
    df.loc[20:26, "event_id"] = 1
    df.loc[20:26, "arm"] = 0
    # Event 2 (arm 2 = spray): indices 100..106 -> MUST be excluded through lockout
    df.loc[100:106, "event_id"] = 2
    df.loc[100:106, "arm"] = 2

    ex = ingest.spray_windows(df, lockout_min=15.0)
    assert len(ex) == 1
    assert ex.iloc[0]["reason"] == "spray"
    assert ex.iloc[0]["start"] == ts[100]
    assert ex.iloc[0]["end"] == ts[106] + pd.Timedelta(minutes=15)


def test_negative_cooling_gamma_bounds_are_not_inverted():
    """When cooling < 0 (e.g. arm 0 heating slightly more than the mean), gain_lo_J <= gain_J <= gain_hi_J."""
    t = pd.date_range("2026-12-01 06:00", periods=1000, freq="10s", tz="UTC")
    base = pd.DataFrame({"t_utc": t, "irradiance": 1000.0, "power": 80.0, "event_id": np.nan,
                         "load_mode": "controller", "bat_V": 12.8, "charge_limited": 0})
    for c in ("T1", "T2", "T3", "T4", "T5"):
        base[c] = 50.0
    # Three arm-0 events where event 1 warms by +2 C more than events 2 & 3 -> cooling < 0
    base.loc[21:80, ["T1", "T2", "T3", "T4", "T5"]] = 52.0
    ev_rows = []
    for i, (k0, duty) in enumerate([(20, 0), (220, 0), (420, 0), (620, 50)], start=1):
        if duty:
            base.loc[k0 + 1:k0 + 60, ["T1", "T2", "T3", "T4", "T5"]] = 47.0
        ev_rows.append(dict(event_id=str(i), date=str(t[k0].date()), time=t[k0].strftime("%H:%M:%S"),
                            duty_pct=duty, load_mode="controller", pump_Wh=0.0 if not duty else 0.05,
                            end="done", skip="", score=0.9, G=1000, bat_V=12.8, sprayed_s=60,
                            litres=np.nan))
    ev_df = pd.DataFrame(ev_rows)
    ev_df["t0"] = pd.to_datetime(ev_df["date"] + " " + ev_df["time"], utc=True)
    out = analyze.per_event(base, ev_df)
    for _, row in out.dropna(subset=["gain_J"]).iterrows():
        assert row["gain_lo_J"] <= row["gain_J"] <= row["gain_hi_J"]
    e1 = out.set_index("event_id").loc[1]
    assert e1["gain_J"] < 0 and e1["gain_lo_J"] < e1["gain_J"] < e1["gain_hi_J"]


def test_pre_alarm_charge_limited_ignores_post_alarm_voltage_c6():
    """C6: exclusion may ONLY use values measured strictly BEFORE the alarm (t < t0),
    never battery voltage changed by the pump during/after spraying."""
    t = pd.date_range("2026-12-01 06:00", periods=1000, freq="10s", tz="UTC")
    base = pd.DataFrame({"t_utc": t, "irradiance": 900.0, "power": 75.0, "event_id": np.nan,
                         "load_mode": "controller", "bat_V": 12.8, "charge_limited": 0})
    for c in ("T1", "T2", "T3", "T4", "T5"):
        base[c] = 48.0
    # Event 1 at k0=40: high bat_V (>= 13.7 V) BEFORE alarm, drops to 12.5 V DURING spray
    base.loc[35:39, "bat_V"] = 13.85
    base.loc[35:39, "charge_limited"] = 1
    base.loc[40:60, "bat_V"] = 12.50
    base.loc[40:60, "charge_limited"] = 0
    # Event 2 at k0=240: normal bat_V (12.8 V) BEFORE alarm, climbs to 13.9 V AFTER alarm
    base.loc[245:260, "bat_V"] = 13.90
    base.loc[245:260, "charge_limited"] = 1

    ev_rows = []
    for i, (k0, duty) in enumerate([(40, 50), (240, 0), (440, 0), (640, 0)], start=1):
        ev_rows.append(dict(event_id=str(i), date=str(t[k0].date()), time=t[k0].strftime("%H:%M:%S"),
                            duty_pct=duty, load_mode="controller", pump_Wh=0.0,
                            end="done", skip="", score=0.9, G=900, bat_V=12.8, sprayed_s=60,
                            litres=np.nan))
    ev_df = pd.DataFrame(ev_rows)
    ev_df["t0"] = pd.to_datetime(ev_df["date"] + " " + ev_df["time"], utc=True)
    out = analyze.per_event(base, ev_df).set_index("event_id")
    assert bool(out.loc[1, "pre_charge_limited"]) is True
    assert bool(out.loc[2, "pre_charge_limited"]) is False
    assert pd.isna(out.loc[1, "prev_duty_pct"])
    assert out.loc[2, "prev_duty_pct"] == 50.0


def test_ancova_recovers_arm_effects_adjusting_for_covariates_and_exclusions():
    """ANCOVA model drop_C ~ C(duty_pct, ref=0) + t_pre + G + tod_h + prev_duty_pct
    recovers known treatment effects and excludes pre_charge_limited events."""
    rng = np.random.default_rng(7)
    n = 60
    arms = np.tile([0, 50, 100], n // 3)
    rng.shuffle(arms)
    t_pre = rng.normal(48.0, 4.0, n)
    g_pre = rng.normal(850.0, 100.0, n)
    tod_h = rng.uniform(9.0, 15.0, n)
    prev_duty = np.concatenate([[0.0], arms[:-1]])
    true_eff = {0: 0.0, 50: 3.5, 100: 5.0}
    drop = (
        -2.0
        + np.array([true_eff[a] for a in arms])
        + 0.25 * (t_pre - 48.0)
        - 0.003 * (g_pre - 850.0)
        + 0.15 * (tod_h - 12.0)
        - 0.01 * prev_duty
        + rng.normal(0.0, 0.25, n)
    )
    ev = pd.DataFrame({
        "event_id": np.arange(1, n + 1),
        "usable": True,
        "load_mode": "controller",
        "duty_pct": arms.astype(float),
        "drop_C": drop,
        "t_pre": t_pre,
        "G": g_pre,
        "tod_h": tod_h,
        "prev_duty_pct": prev_duty.astype(float),
        "pre_charge_limited": False,
        "carryover_flagged": False,
    })
    # Add two corrupted pre_charge_limited rows that should be excluded by default
    ev.loc[0, "pre_charge_limited"] = True
    ev.loc[0, "drop_C"] = -50.0

    res = analyze.ancova(ev, exclude_pre_charge_limited=True)
    assert res["n_excluded_pre_charge_limited"] == 1
    assert res["n_used"] == n - 1
    tbl = res["arms"].set_index("duty_pct")
    assert tbl.loc[50.0, "effect_C"] == pytest.approx(3.5, abs=0.25)
    assert tbl.loc[100.0, "effect_C"] == pytest.approx(5.0, abs=0.25)
    assert tbl.loc[50.0, "ci_lo_C"] < tbl.loc[50.0, "effect_C"] < tbl.loc[50.0, "ci_hi_C"]
    assert tbl.loc[100.0, "p_value"] < 1e-6
    assert res["r2"] > 0.95
