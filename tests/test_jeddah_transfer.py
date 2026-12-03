"""Jeddah cross-site test (docs/PREREGISTRATION.md §13): ingest, label rule, splits, leakage."""
import numpy as np
import pandas as pd

from analysis import jeddah_ingest as ji
from analysis import jeddah_transfer as jt


def _day(date="2023-07-01", tm=None, g=800.0, start="06:00", end="17:55"):
    """One local day of usable 5-min rows."""
    t = pd.date_range(f"{date} {start}", f"{date} {end}", freq="5min")
    df = pd.DataFrame({"t_local": t, "Tm": 40.0, "Ta": 30.0, "G": g, "wind": 2.0})
    if tm is not None:
        df["Tm"] = tm(df)
    return ji.add_segments(df)


def _at(df, hhmm):
    return int(np.flatnonzero(df["time"] == f"{hhmm}:00")[0])


def _spike_day(date="2023-07-01", at="12:00", g_step=False):
    """Flat 40 degC, then +2, +2, +1 degC over three samples after `at`."""
    df = _day(date)
    i = _at(df, at)
    df.loc[i + 1:, "Tm"] += 2.0
    df.loc[i + 2:, "Tm"] += 2.0
    df.loc[i + 3:, "Tm"] += 1.0
    if g_step:
        df.loc[:i, "G"] = 200.0
    return df


# --- ingest ------------------------------------------------------------------------------

def test_parse_sheet_skips_units_row_and_reads_na(tmp_path):
    raw = pd.DataFrame([
        ["Date and time", "Ambient temperature | sensor", "Digital 2", "Irradiance", "Module temperature", "Other"],
        ["", "°C", "m/s", "W/m2", "°C", "x"],
        ["03.06.2022 00:00", 30.5, 1.2, 0, 31, 1],
        ["03.06.2022 00:05", "n/a", 1.0, 5, 32, 1],
    ])
    path = tmp_path / "J.xlsx"
    raw.to_excel(path, sheet_name=ji.SHEETS[1], header=False, index=False)
    df = ji.read_raw(1, path)
    assert list(df.columns) == ["t_local", "Tm", "Ta", "G", "wind"]
    assert len(df) == 2                                    # the units row is not a data row
    assert df["t_local"][1] == pd.Timestamp("2022-06-03 00:05")
    assert df["Tm"].tolist() == [31.0, 32.0] and np.isnan(df["Ta"][1]) and df["wind"][0] == 1.2
    assert ji.read_raw(1, path).equals(df)                 # second read comes from the CSV cache


def test_clean_drops_only_the_named_rows():
    df = _day()[["t_local", "Tm", "Ta", "G", "wind"]]
    df["Tm"] = 30.0 + np.arange(len(df)) * 0.1             # never flat
    df.loc[0, "G"], df.loc[1, "G"], df.loc[2, "Tm"], df.loc[3, "Ta"] = -1.0, 2500.0, 95.0, 60.0
    df.loc[20:31, "Tm"] = 50.0                             # 12 identical rows = 55 min: kept
    df.loc[60:72, "Tm"] = 51.0                             # 13 identical rows = 60 min: dropped
    out, counts = ji.clean(df)
    assert counts == {"G < 0": 1, "G > 2000": 1, "Tm outside -10..90": 1, "Ta outside 0..55": 1,
                      "Tm flat >= 60 min (daytime)": 13}
    assert len(out) == len(df) - 17 and (out["Tm"] == 50.0).sum() == 12


def test_segments_break_at_gaps_days_and_night():
    df = pd.concat([_day("2023-07-01"), _day("2023-07-02")], ignore_index=True)
    df = ji.add_segments(df.drop(index=[10]).drop(columns=["segment", "date", "time"]))
    assert df["segment"].nunique() == 3                    # gap in day 1, then day 2
    night = ji.add_segments(_day(start="04:00", end="19:00").drop(columns=["segment", "date", "time"]))
    assert (night.loc[night["segment"] >= 0, "time"].agg(["min", "max"]) == ["06:00:00", "17:55:00"]).all()


# --- label rule --------------------------------------------------------------------------

def test_label_onset_peak_start_and_chain():
    df = _spike_day()
    ev = jt.label(df)
    assert len(ev) == 1                                    # crossings at 12:10 and 12:15 are one event
    e = ev.iloc[0]
    assert e["t_on"] == pd.Timestamp("2023-07-01 12:10")   # first Tm(t) - Tm(t-10) >= 3
    assert e["start"] == pd.Timestamp("2023-07-01 12:00")  # latest minimum before the rise
    assert e["t_pk"] == pd.Timestamp("2023-07-01 12:15") and e["size_C"] == 5.0
    assert e["end"] == pd.Timestamp("2023-07-01 12:20")    # peak + one sample of grace
    assert e["valid"] and e["cause"] == "non_irradiance"   # constant irradiance


def test_label_needs_3_degrees_in_10_min():
    df = _day()
    df.loc[_at(df, "12:00") + 1:, "Tm"] += 2.9
    assert len(jt.label(df)) == 0
    slow = _day(tm=lambda d: 40.0 + np.arange(len(d)) * 1.4)   # 2.8 degC per 10 min all day
    assert len(jt.label(slow)) == 0


def test_label_cause_irradiance_and_low_sun_neutral():
    assert jt.label(_spike_day(g_step=True)).iloc[0]["cause"] == "irradiance"
    early = jt.label(_spike_day(at="06:00")).iloc[0]       # sun below cos(zenith) 0.20 in Jeddah
    assert not early["valid"]


def test_events_more_than_20_min_apart_stay_separate():
    df = _spike_day()
    i = _at(df, "13:00")
    df.loc[i + 1:, "Tm"] += 3.0
    assert len(jt.label(df)) == 2


# --- splits and leakage ------------------------------------------------------------------

def test_split_dates_are_disjoint_and_ordered():
    days = pd.date_range("2022-06-01", "2024-06-05").strftime("%Y-%m-%d").tolist()
    tr, va, te = (jt.days_between(days, s) for s in (jt.TRAIN, jt.VAL, jt.TEST))
    assert not (set(tr) & set(va)) and not (set(va) & set(te)) and not (set(tr) & set(te))
    assert tr[0] == "2022-06-03" and tr[-1] == "2023-02-28" and va[0] == "2023-03-01"
    assert va[-1] == "2023-05-31" and te[0] == "2023-06-01" and te[-1] == "2024-06-03"
    assert max(tr) < min(va) < max(va) < min(te)
    winter = jt.days_between(days, jt.WINTER)
    assert set(winter) <= set(te) and winter[0] == "2023-10-01" and winter[-1] == "2024-02-29"


def test_features_are_causal_and_reset_each_day():
    df = pd.concat([_spike_day("2023-07-01"), _spike_day("2023-07-02", at="10:00")], ignore_index=True)
    df = ji.add_segments(df.drop(columns=["segment", "date", "time"]))
    X = jt.features(df, u=30.0)
    cut = _at(df, "12:00")
    later = df.copy()
    later.loc[cut + 1:, ["Tm", "G", "Ta"]] += 7.0          # change the future only
    assert np.array_equal(X[:cut + 1], jt.features(later, u=30.0)[:cut + 1], equal_nan=True)
    day2 = df[df["date"] == "2023-07-02"].reset_index(drop=True)
    assert np.array_equal(X[len(df) - len(day2):], jt.features(day2, u=30.0), equal_nan=True)
    assert np.isnan(X[:2]).all() and np.isfinite(X[2]).all()   # 10-min warm-up
    k = _at(df, "12:10")
    assert X[k, 2] == 4.0 and X[k, 0] == X[k, 1] == 2.0    # rise_10m; rise_2m = rise_5m


def test_fit_u_uses_only_the_given_rows():
    df = pd.concat([_day("2023-07-01"), _day("2023-07-02")], ignore_index=True)
    df = ji.add_segments(df.drop(columns=["segment", "date", "time"]))
    df.loc[df["date"] == "2023-07-02", "Tm"] = 50.0        # U = 40 on day 2, 80 on day 1
    assert jt.fit_u(df, (df["date"] == "2023-07-01").to_numpy()) == 80.0


def test_targets_first_10_min_positive_rest_masked():
    df = _spike_day()
    y, use = jt.targets(df, jt.label(df))
    i = _at(df, "12:00")
    assert y[i] == 0 and y[i + 1] == y[i + 2] == 1 and y.sum() == 2
    assert use[i + 2] and not use[i + 3] and not use[i + 4] and use[i + 5]


def test_score_detection_false_alarm_and_neutral():
    df = pd.concat([_spike_day("2023-07-01"), _spike_day("2023-07-02", at="06:00")], ignore_index=True)
    df = ji.add_segments(df.drop(columns=["segment", "date", "time"]))
    ev = jt.label(df)
    days = ["2023-07-01", "2023-07-02"]
    al = np.zeros(len(df), dtype=bool)
    al[[_at(df, "12:00"), _at(df, "12:05"), _at(df, "15:00"), len(df) // 2 + 1]] = True
    day, m = jt.score(df, al, ev, days)
    s = jt.summarise(day, m)
    assert s["recall"] == 1.0 and s["recall_non_irradiance"] == 1.0
    assert day["fp"].tolist() == [2, 0]                    # 12:00 (rise start itself) and 15:00
    assert s["FA_per_day"] == 1.0 and s["lead_median_min"] == 10.0 and s["after_peak"] == 0.0
    late = np.zeros(len(df), dtype=bool)
    late[_at(df, "12:20")] = True                          # one sample after the peak still matches
    assert jt.summarise(*jt.score(df, late, ev, days))["after_peak"] == 1.0
    assert jt.summarise(*jt.score(df, late, ev, ["2023-07-02"]))["n_events"] == 0   # other days unseen


def test_bootstrap_paired_difference_and_pooling():
    df = pd.concat([_spike_day(d) for d in ("2023-07-01", "2023-07-02", "2023-07-03")], ignore_index=True)
    df = ji.add_segments(df.drop(columns=["segment", "date", "time"]))
    ev, days = jt.label(df), sorted(df["date"].unique())
    hit = (df["time"] == "12:10:00").to_numpy()
    miss = hit & (df["date"] == "2023-07-01").to_numpy()
    a, b = jt.score(df, hit, ev, days), jt.score(df, miss, ev, days)
    ci, diff = jt.bootstrap({"a": a, "b": b, "a2": a}, ref="a", n=200)
    assert diff["a2"]["recall"] == [0.0, 0.0, 0.0] and diff["b"]["recall"][0] < 0
    assert ci["a"]["recall"] == [1.0, 1.0]
    both = jt.summarise(*jt.pool(a, b))
    assert both["n_events"] == 6 and abs(both["recall"] - 4 / 6) < 1e-12


def test_pick_keeps_the_false_alarm_budget():
    def s(rec, fa, lull=0.5):
        return {"recall": rec, "FA_per_day": fa, "recall_non_irradiance": lull}
    assert jt.pick([(0.1, s(0.9, 0.5)), (0.2, s(0.8, 0.2)), (0.3, s(0.8, 0.2)), (0.4, s(0.7, 0.0))])[0] == 0.3
    assert jt.pick([(0.1, s(0.9, 0.5)), (0.2, s(0.8, 0.3))]) == (0.2, s(0.8, 0.3), False)


def test_learning_curve_subsets_stay_inside_train():
    tr = jt.days_between(pd.date_range("2022-06-01", "2024-06-05").strftime("%Y-%m-%d"), jt.TRAIN)
    sub = np.random.default_rng(jt.LC_SEEDS[0]).choice(tr, 30, replace=False)
    assert len(set(sub)) == 30 and max(sub) <= jt.TRAIN[1]


# --- run after the primary result (analysis/jeddah_after.py) -------------------------------

def test_per_event_rule_credits_overlapping_events():
    df = _spike_day()
    i = _at(df, "12:25")
    df.loc[i + 1:, "Tm"] += 2.0
    df.loc[i + 2:, "Tm"] += 2.0                             # second rise, starts inside the first window
    df.loc[df["time"] == "12:20:00", "Tm"] -= 4.0           # dip: the second rise starts at 12:20
    ev = jt.label(df)
    ev = pd.concat([ev, ev.assign(start=ev["start"] + pd.Timedelta("5min"))], ignore_index=True)
    al = (df["time"] == "12:10:00").to_numpy()
    days = ["2023-07-01"]
    assert jt.summarise(*jt.score(df, al, ev, days))["recall"] < 1.0          # primary scorer: earlier event only
    assert jt.summarise(*jt.score(df, al, ev, days, per_event=True))["recall"] == 1.0


def test_resample_5min_right_labelled_and_needs_4_minutes():
    from analysis.jeddah_after import resample_5min
    t = pd.date_range("2020-03-01 10:01", "2020-03-01 10:15", freq="1min")
    one = pd.DataFrame({"t_local": t, "Tm": np.arange(15.0), "Ta": 20.0, "G": 500.0, "wind": 1.0})
    one.loc[5:6, "Tm"] = np.nan                             # 10:06, 10:07 missing: bin 10:10 has 3 minutes
    out = resample_5min(one)
    assert out["t_local"].tolist() == [pd.Timestamp("2020-03-01 10:05"), pd.Timestamp("2020-03-01 10:15")]
    assert out["Tm"].tolist() == [2.0, 12.0]                # mean of minutes 10:01..10:05 and 10:11..10:15
