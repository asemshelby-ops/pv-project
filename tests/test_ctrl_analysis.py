"""Step 6: per-event and per-arm analysis of the control loop (control/analyze.py), run on
the twin simulation's files. SYNTHETIC: the numbers say the analysis works, not what the rig
will show."""
import numpy as np
import pandas as pd
import pytest

from analysis import ingest
from control import analyze, clib, sim

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = sim.run(sim.Scenario(n_days=12)).write(tmp_path_factory.mktemp("sim"))
    out = tmp_path_factory.mktemp("analysis")
    ev, arms, text = analyze.run(folder, out)
    return folder, out, ev, arms, text


def test_every_event_is_analysed_in_its_assigned_arm(done):
    folder, _, ev, _, _ = done
    events = analyze.read_events(folder)
    started = events[events["event_id"] != ""]
    assert sorted(ev["event_id"]) == sorted(started["event_id"].astype(int))
    assert ev["usable"].all()
    assert set(ev["end"]) >= {"done", "pump_fault", "reboot"}         # intention to treat


def test_events_whose_numbers_start_again_are_not_mixed_up(done):
    """The logger counts from 1 again when its saved state is lost."""
    rows, events = ingest.read_logger(done[0]), analyze.read_events(done[0])
    again = events.assign(event_id=events["event_id"].mask(events["event_id"] != "", "7"))
    pd.testing.assert_frame_equal(analyze.per_event(rows, again).drop(columns="event_id"), done[2].drop(columns="event_id"))


def test_spraying_cools_against_arm_0_and_more_water_cools_more(done):
    arms = done[3]
    d = arms.set_index("duty_pct")
    assert d.loc[0, "drop_C"] < 0                                     # the spike goes on
    assert abs(d.loc[0, "effect_C"]) < 1e-9                          # arm 0 is the reference
    assert all(d.loc[x, "effect_C"] > 1.0 for x in (30, 50, 70, 100))
    assert d.loc[100, "drop_C"] > d.loc[30, "drop_C"]


def test_pump_energy_and_litres_rise_with_the_duty(done):
    d = done[3].set_index("duty_pct")
    assert d.loc[0, "pump_J"] == 0 and d.loc[0, "litres"] == 0
    assert list(d["pump_J"]) == sorted(d["pump_J"]) and list(d["litres"]) == sorted(d["litres"])


def test_net_energy_is_the_gamma_gain_minus_the_pump(done):
    """MAIN 2026-11-22: the power gain is gamma-based everywhere (logged power cannot show it)."""
    ev = done[2]
    u = ev.dropna(subset=["net_J"])
    assert np.allclose(u["net_J"], u["gain_J"] - u["pump_J"])
    assert (u["net_method"] == "gamma -0.40 %/degC").all()
    assert (u["load_mode"] == "controller").all()                  # daily mode, the only one
    sprayed = u[u["duty_pct"] > 0]
    assert sprayed["gain_J"].mean() > 0                             # cooling gives power back
    assert sprayed["gain_lo_J"].mean() < sprayed["gain_J"].mean() < sprayed["gain_hi_J"].mean()
    zero = u[u["duty_pct"] == 0]          # its own reference: near 0 (each event weights the
    assert abs(zero["gain_J"].mean()) < 0.1 * sprayed["gain_J"].mean()   # shared course by its G)


def test_controller_mode_uses_gamma_and_its_range():
    """A hand-made case: the gain is gamma x P_ref x cooling, its range from GAMMA_LIT_RANGE."""
    t = pd.date_range("2026-12-01 06:00", periods=800, freq="10s", tz="UTC")
    base = pd.DataFrame({"t_utc": t, "irradiance": 1000.0, "power": 80.0, "event_id": np.nan,
                         "load_mode": "controller"})
    for c in ("T1", "T2", "T3", "T4", "T5"):
        base[c] = 50.0
    ev_rows = []
    for i, (k0, duty) in enumerate([(20, 0), (200, 0), (380, 0), (560, 50)], start=1):  # 30 min apart
        if duty:
            base.loc[k0 + 1:k0 + 60, ["T1", "T2", "T3", "T4", "T5"]] = 47.0   # 3 degC cooler
        ev_rows.append(dict(event_id=str(i), date=str(t[k0].date()), time=t[k0].strftime("%H:%M:%S"),
                            duty_pct=duty, load_mode="controller", pump_Wh=0.0 if not duty else 0.05,
                            end="done", skip="", score=0.9, G=1000, bat_V=12.8, sprayed_s=60,
                            litres=np.nan))
    events = pd.DataFrame(ev_rows)
    events["t0"] = pd.to_datetime(events["date"] + " " + events["time"], utc=True)
    out = analyze.per_event(base, events)
    e = out.set_index("event_id").loc[4]
    # 3 degC cooler than the arm-0 course for 60 rows: 3 x 0.004 x 100 W x 10 s x 60 = 720 J
    assert np.isclose(e["gain_J"], 720.0)
    assert e["net_method"].startswith("gamma") and e["gain_J"] > 0
    assert e["gain_lo_J"] < e["gain_J"] < e["gain_hi_J"]
    assert abs(e["gain_J"] / e["gain_hi_J"] - 0.40 / 0.50) < 1e-9
    assert np.isclose(e["net_J"], e["gain_J"] - 0.05 * 3600)


def test_files_and_labels(done):
    _, out, _, _, text = done
    for f in ("per_event.csv", "per_arm.csv", "per_arm.png", "per_arm.md"):
        assert (out / f).exists()
    assert text.startswith("# Control-loop analysis - SYNTHETIC")
    assert "SIMULATION (control/sim.py), not a measurement" in text
    arms = pd.read_csv(out / "per_arm.csv")
    assert list(arms["duty_pct"]) == [0, 30, 50, 70, 100]
