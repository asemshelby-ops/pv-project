"""Step 6: per-event and per-arm analysis of the control loop (control/analyze.py), run on
the twin simulation's files. SYNTHETIC: the numbers say the analysis works, not what the rig
will show."""
import numpy as np
import pandas as pd
import pytest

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


def test_net_energy_is_gain_minus_pump_by_the_load_mode_method(done):
    ev = done[2]
    u = ev.dropna(subset=["net_J"])
    assert np.allclose(u["net_J"], u["gain_J"] - u["pump_J"])
    assert (u["net_method"].str.startswith("measured power (R")).all()   # the sim: LOAD R
    sprayed = u[u["duty_pct"] > 0]
    assert sprayed["gain_lo_J"].mean() > 0                         # by gamma, cooling pays some
    # at the fixed resistor the measured gain is far smaller than the gamma (MPP) gain: the
    # operating point is on the current-source side, where power hardly depends on T
    assert abs(sprayed["gain_J"].mean()) < 0.5 * sprayed["gain_lo_J"].mean()


def test_the_resistor_exponent_is_fitted_from_the_files(done):
    from analysis import ingest
    rows = ingest.read_logger(done[0])
    b = analyze.irradiance_exponent(rows)
    assert 1.5 < b < 2.5            # P ~ I^2 R with I ~ G on the current-source side


def test_controller_mode_uses_gamma_and_its_range():
    """The same events read as LOAD C: the gain comes from gamma x P_ref x cooling."""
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
