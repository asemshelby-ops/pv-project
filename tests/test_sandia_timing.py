"""Tests for Step B3: alarm timing definitions, post-peak clamping, and paired summaries."""
import numpy as np
import pandas as pd

from analysis import sandia_ingest, sandia_spikes, sandia_timing
from tests.test_sandia_real_train import _make_1min_val_days


def test_alarm_timing_definitions_and_post_peak_clamping(tmp_path):
    frame = _make_1min_val_days(n_days=4, n_per_day=240, start_date="2020-07-17")
    ev = sandia_spikes.label_1min(frame, site=sandia_ingest.DEFAULT_SITE)
    sp = ev[(ev["class"] == "spike") & ev["valid"]].reset_index(drop=True)
    assert len(sp) >= 4

    ts = pd.to_datetime(frame["t_local"]).dt.strftime(sandia_spikes.FMT).to_numpy()
    ts_map = {str(t): i for i, t in enumerate(ts)}

    # NASIM fires 1 min BEFORE 3C crossing on every spike; CUSUM fires 1 min AFTER peak on spike 0,
    # and AT 3C crossing on the rest.
    nasim_al = np.zeros(len(frame), dtype=bool)
    cusum_al = np.zeros(len(frame), dtype=bool)
    for k in range(len(sp)):
        i_on = ts_map[str(sp.at[k, "start"])]
        i_3c = ts_map[str(sp.at[k, "t_theta"])]
        i_pk = ts_map[str(sp.at[k, "end"])]
        nasim_al[max(i_on, i_3c - 1)] = True
        if k == 0 and i_pk + 1 < len(frame):
            cusum_al[i_pk + 1] = True  # inside 2-min post-peak grace window
        else:
            cusum_al[i_3c] = True

    res = sandia_timing.run_timing_analysis(
        frame, ev, nasim_al, cusum_al, out_dir=tmp_path, n_boot=50, seed=0
    )
    assert (tmp_path / "test_alarm_timing_events.csv").exists()
    assert (tmp_path / "test_alarm_timing_summary.csv").exists()
    assert (tmp_path / "test_alarm_timing_paired.csv").exists()
    assert (tmp_path / "test_alarm_timing_summary.json").exists()

    ev_n = res["events"][res["events"]["detector"] == "NASIM-GBT"].reset_index(drop=True)
    ev_c = res["events"][res["events"]["detector"] == "CUSUM"].reset_index(drop=True)

    # All spikes detected; NASIM fires before 3C crossing (cross3c_to_alarm_min < 0)
    assert ev_n["detected"].all() and ev_c["detected"].all()
    assert (ev_n["cross3c_to_alarm_min"] <= 0.0).all()
    assert (ev_n["onset_to_alarm_min"] >= 0.0).all()
    assert ((ev_n["frac_rise_remaining"] >= 0.0) & (ev_n["frac_rise_remaining"] <= 1.0)).all()

    # Post-peak grace alarm on CUSUM spike 0 must have alarm_to_peak_min == -1.0 and frac_rise_remaining == 0.0
    assert bool(ev_c.loc[0, "post_peak_alarm"]) is True
    assert np.isclose(ev_c.loc[0, "alarm_to_peak_min"], -1.0)
    assert np.isclose(ev_c.loc[0, "frac_rise_remaining"], 0.0)
    assert np.isclose(ev_c.loc[0, "remaining_rise_C"], 0.0)

    # Summary & paired tables have all 4 cause groups
    assert set(res["summary"]["cause"].unique()) == {"non_irradiance", "irradiance", "mixed", "all"}
    assert set(res["paired"]["cause"].unique()) == {"non_irradiance", "irradiance", "mixed", "all"}
