"""Step 5: the control loop in the digital twin, on the PC (control/sim.py). SYNTHETIC.

The plant is the twin's one module; the detector, the pump protection and the controller are
the FIRMWARE's C code compiled here. Spikes are injected (wind lulls, shade-cloth tests);
faults are injected on purpose (pump over-current, low battery, a reboot mid-event). Nothing
here is a measurement: the point is that the decide step behaves as designed."""
import pandas as pd
import pytest

from control import clib, sim
from data.schema import LOGGER_CSV_VERSION

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")
ARMS = [0, 30, 50, 70, 100]


@pytest.fixture(scope="module")
def res():
    return sim.run(sim.Scenario())                   # 16 synthetic days


def _events(res):
    e = res.events
    return e[e["event_id"] != ""].assign(id=lambda d: d["event_id"].astype(int),
                                         duty=lambda d: d["duty_pct"].astype(int))


def _skips(res):
    return res.events[res.events["event_id"] == ""]


def _t(df):
    return pd.to_datetime(df["date"] + " " + df["time"])


def test_at_least_50_events_and_the_first_50_are_balanced(res):
    ev = _events(res)
    assert len(ev) >= 50
    first = ev.sort_values("id").head(50)
    assert first["duty"].value_counts().to_dict() == {a: 10 for a in ARMS}
    for b, g in first.groupby(first["block"].astype(int)):
        assert sorted(g["duty"]) == ARMS                # every block: every arm once
    assert list(first["id"]) == list(range(1, 51))      # no id skipped, the reboot included


def test_arm_0_never_runs_the_pump(res):
    ev = _events(res)
    zero = ev[ev["duty"] == 0]
    assert len(zero) >= 10
    assert all(res.pump_max.get(i, 0.0) == 0.0 for i in zero["id"])
    done = zero[zero["end"] == "done"]
    assert (done["sprayed_s"].astype(float) == 0).all() and (done["pump_Wh"].astype(float) == 0).all()
    sprayed = ev[(ev["duty"] > 0) & (ev["end"] == "done")]
    assert all(res.pump_max[i] > 0 for i in sprayed["id"])


def test_lockout_ignores_the_reheat_after_a_spray(res):
    ev, sk = _events(res), _skips(res)
    lock = sk[sk["skip"] == "lockout"]
    assert len(lock) >= 10                             # NASIM sees the re-heat ...
    starts = _t(ev).sort_values()
    for t in _t(lock):                                 # ... always just after an event
        before = starts[starts <= t]
        assert len(before) and (t - before.iloc[-1]) <= pd.Timedelta(minutes=16)
    after_spray = 0
    for t in _t(lock):
        prev = ev.loc[_t(ev) <= t].sort_values("id").iloc[-1]
        after_spray += prev["duty"] > 0
    assert after_spray >= 0.8 * len(lock)              # re-heat follows its own cooling


def test_without_the_lockout_the_reheat_would_start_new_events():
    """Counterfactual: the same days with LOCKOUT 0 - re-heat alarms become events."""
    res0 = sim.run(sim.Scenario(n_days=4, ctrl=dict(lockout_min=0)))
    res15 = sim.run(sim.Scenario(n_days=4))
    def quick(r):
        ev = _events(r).sort_values("id")
        t = _t(ev).reset_index(drop=True)
        gap = t.diff().dt.total_seconds() / 60
        return int(((gap < 16) & (ev["duty"].shift().fillna(0).reset_index(drop=True) > 0)).sum())
    assert quick(res0) >= 3 and quick(res15) == 0


def test_the_gates_stop_spraying_low_battery_and_low_irradiance(res):
    sk = _skips(res)
    bat = sk[sk["skip"] == "bat_low"]
    assert len(bat) >= 1 and (bat["bat_V"].astype(float) < 12.2).all()
    low = sk[sk["skip"] == "g_low"]
    assert (low["G"].astype(float) < 400).all()
    ev = _events(res)
    assert (ev["G"].astype(float) >= 400).all() and (ev["bat_V"].astype(float) >= 12.2).all()


def test_the_daily_caps_stop_spraying():
    r = sim.run(sim.Scenario(n_days=3, ctrl=dict(max_events_day=2)))
    ev, sk = _events(r), _skips(r)
    assert (ev.groupby("date").size() <= 2).all() and (sk["skip"] == "cap_events").sum() >= 2
    r = sim.run(sim.Scenario(n_days=3, ctrl=dict(max_spray_s_day=90)))
    ev, sk = _events(r), _skips(r)
    assert (ev.groupby("date")["sprayed_s"].apply(lambda s: s.replace("", "0").astype(float).sum())
            <= 90).all()
    assert (sk["skip"] == "cap_spray").sum() >= 2


def test_a_pump_fault_stops_the_event_and_the_rest_of_the_day(res):
    ev, sk = _events(res), _skips(res)
    fault = ev[ev["id"] == res.scenario.fault_event].iloc[0]
    assert fault["end"] == "pump_fault" and float(fault["sprayed_s"]) < 15
    same_day = sk[(sk["date"] == fault["date"]) & (_t(sk) > _t(ev[ev["id"] == fault["id"]]).iloc[0])]
    assert len(same_day) >= 1 and (same_day["skip"].isin(["pump_fault", "lockout"])).all()
    assert (same_day["skip"] == "pump_fault").any()
    later = ev[ev["date"] > fault["date"]]
    assert len(later) and (later["end"] == "done").any()   # after the morning PUMP RESET


def test_a_reboot_mid_event_keeps_the_balance(res):
    ev = _events(res)
    cut = ev[ev["end"] == "reboot"]
    assert list(cut["id"]) == [res.scenario.reboot_event] and int(cut["duty"].iloc[0]) > 0
    assert cut["sprayed_s"].iloc[0] == "" and cut["pump_Wh"].iloc[0] == ""   # not known
    assigned = ev.sort_values("id")
    n_blocks = len(assigned) // 5
    for b in range(n_blocks):                          # the cut arm counts as used: no repeat
        assert sorted(assigned[assigned["block"].astype(int) == b]["duty"]) == ARMS


def test_the_logged_seed_reproduces_every_arm(res):
    from control import design
    ev = _events(res).sort_values("id")
    want = design.sequence(res.scenario.design_seed, ARMS, len(ev))
    assert list(ev["duty"]) == [d for _, _, d in want]


def test_controlled_spikes_are_tagged(res):
    ev = _events(res)
    assert (ev["origin"] == "controlled").sum() >= 5 and (ev["origin"] == "natural").sum() >= 20


def test_the_files_load_like_real_logger_files(res, tmp_path):
    from analysis import ingest
    out = res.write(tmp_path)
    df = ingest.read_logger(out)
    assert (df["csv_version"] == LOGGER_CSV_VERSION).all() and (df["ctrl_mode"] == "auto").all()
    assert df["event_id"].notna().sum() >= 5 * len(_events(res))   # about 6 rows per event
    lines = (out / "ctrl_events.csv").read_text().splitlines()
    assert lines[0] == clib.events_header() and len(lines) == len(res.events) + 1


def test_the_printed_table_is_labelled_synthetic(res, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(sim, "OUT", tmp_path)
    monkeypatch.setattr(sim, "run", lambda sc=None: res)
    sim.main()
    out = capsys.readouterr().out
    assert out.startswith("# SYNTHETIC") and "events per arm (duty %): 0: " in out
    assert "skipped alarms by reason:" in out and "lockout" in out
    assert "event_id" in out.splitlines()[4] and (tmp_path / "ctrl_events.csv").exists()
