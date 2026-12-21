"""Bad back-sheet probes: the detectors use the mean of the good ones while at least
config.MIN_GOOD_PROBES (3) of T1..T5 are good, and stop below that. Such rows are marked
probe_degraded and counted in the daily report. Decision Asim, 2026-12-21.

A probe is bad on a row when it has no value (failed read, or a DS18B20 85 / -127 degC
sentinel masked by the readers) or the logger's probe cross-check flags it (probe_flag).
All data here is synthetic (data.synth via analysis.fake_logger).
"""
import numpy as np
import pytest

import config
from analysis import daily_report as dr
from analysis import fake_logger, ingest
from data import synth
from data.schema import BACK_SENSORS, PROBE_FLAG_BITS
from scada import historian
from scada.ingest import FolderIngest


def bit(name):
    return 1 << PROBE_FLAG_BITS[name]


# rows (in the day window) -> what goes wrong there
ONE_FLAGGED = slice(100, 120)      # T3_DEV: 4 good -> degraded
TWO_FLAGGED = slice(200, 220)      # T2_STUCK + T4_DEV: 3 good -> degraded
THREE_BAD = slice(300, 320)        # T1, T5 flagged + T2 empty: 2 good -> stopped
SENTINEL = slice(400, 420)         # T3 = 85.0, no flag: 4 good -> degraded


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    days, _ = synth.generate(seed=5, n_days=1, hard=False)
    days = days.reset_index(drop=True)
    day = days.index[(days["time"] >= config.DAY_START) & (days["time"] < config.DAY_END)]
    assert len(day) > 500
    pos = lambda s: day[s]                                   # noqa: E731
    days["probe_flag"] = 0
    days.loc[pos(ONE_FLAGGED), "probe_flag"] = bit("T3_DEV")
    days.loc[pos(TWO_FLAGGED), "probe_flag"] = bit("T2_STUCK") | bit("T4_DEV")
    days.loc[pos(THREE_BAD), "probe_flag"] = bit("T1_DEV") | bit("T5_STUCK")
    days.loc[pos(THREE_BAD), "T2"] = np.nan
    days.loc[pos(SENTINEL), "T3"] = 85.0
    out = tmp_path_factory.mktemp("degraded")
    fake_logger.write_logger_files(days, out, version=7)
    return out, days, day


@pytest.fixture(scope="module")
def df(folder):
    return ingest.read_logger(folder[0])


def _window(df):
    return df[(df["time"] >= config.DAY_START) & (df["time"] < config.DAY_END)] \
        .reset_index(drop=True)


def test_rows_with_three_or_four_good_probes_stay_usable_and_are_marked_degraded(df):
    w = _window(df)
    assert config.MIN_GOOD_PROBES == 3
    for rows, n_good in ((ONE_FLAGGED, 4), (TWO_FLAGGED, 3), (SENTINEL, 4)):
        assert (w["n_good_probes"].iloc[rows] == n_good).all()
        assert (w["segment"].iloc[rows] >= 0).all()
        assert (w["probe_degraded"].iloc[rows] == 1).all()
    assert int(w["probe_degraded"].sum()) == 60
    assert (w["n_good_probes"].drop(w.index[ONE_FLAGGED.start:SENTINEL.stop]).isin([5])).all()


def test_rows_with_fewer_than_three_good_probes_are_not_used_and_restart_the_detectors(df):
    w = _window(df)
    rows = w.iloc[THREE_BAD]
    assert (rows["n_good_probes"] == 2).all() and (rows["segment"] == -1).all()
    assert (rows["probe_degraded"] == 0).all()
    before = w["segment"].iloc[THREE_BAD.start - 1]
    after = w["segment"].iloc[THREE_BAD.stop]
    assert after == before + 1        # 20 rows > config.DET_RESET_AFTER_FAILS: a new run


def test_real_detectors_produce_zero_nan_features_with_one_bad_probe(df, tmp_path):
    """Run the real detectors (detect/features.py, detect/cusum.py, detect/baselines.py) on
    a full synthetic day with one bad probe (T3 flagged T3_DEV and biased +12 C): every
    emitted feature and internal state is finite (0 NaN) and matches the 4-good-probe mean."""
    from detect import stream
    from detect.baselines import (IrradianceStepDetector, ShortSlopeDetector,
                                  irradiance_step_alarms, short_slope_alarms)
    from detect.cusum import CusumDetector
    from detect.features import FeatureExtractor, N10, feature_names

    # Check masking contract on the multi-fault fixture too (raw keeps flagged values; <3 excluded)
    w = _window(df)
    frame_multi = ingest.detector_frame(df)
    f_idx = frame_multi.set_index("t_utc")
    for rows, bad in ((ONE_FLAGGED, ["T3"]), (TWO_FLAGGED, ["T2", "T4"]), (SENTINEL, ["T3"])):
        raw = w.iloc[rows].set_index("t_utc")
        good = [s for s in BACK_SENSORS if s not in bad]
        seen = f_idx.loc[raw.index]
        assert seen[bad].isna().all().all()
        assert seen[good].equals(raw[good])
    assert w["T3"].iloc[ONE_FLAGGED].notna().all()
    assert not f_idx.index.isin(w["t_utc"].iloc[THREE_BAD]).any()

    # Full day with one bad probe (T3 biased +12 C and flagged T3_DEV) vs clean 4-probe mean ref
    days, _ = synth.generate(seed=8, n_days=1, hard=False)
    days = days.reset_index(drop=True)
    good_cols = ["T1", "T2", "T4", "T5"]

    bad_day = days.copy()
    bad_day["T3"] = bad_day["T3"] + 12.0
    bad_day["probe_flag"] = bit("T3_DEV")
    ref_day = days.copy()
    ref_day["T3"] = ref_day[good_cols].mean(axis=1)
    ref_day["probe_flag"] = 0

    bad_dir, ref_dir = tmp_path / "bad_t3", tmp_path / "ref_t3"
    fake_logger.write_logger_files(bad_day, bad_dir, version=7)
    fake_logger.write_logger_files(ref_day, ref_dir, version=7)
    frame_bad = ingest.detector_frame(ingest.read_logger(bad_dir))
    frame_ref = ingest.detector_frame(ingest.read_logger(ref_dir))
    assert len(frame_bad) == len(frame_ref) > 4000
    assert frame_bad["T3"].isna().all()
    assert frame_bad["segment"].nunique() == 1

    # 1. detect/features.py: FeatureExtractor (hybrid) -> 0 NaN across every emitted feature
    names = feature_names(use_wind=False, hybrid=True) + ["t"]
    fx_bad = FeatureExtractor(use_wind=False, hybrid=True)
    fx_ref = FeatureExtractor(use_wind=False, hybrid=True)
    feats_bad, feats_ref, t_f = [], [], []
    for (nb, sb), (nr, sr) in zip(stream.samples(frame_bad), stream.samples(frame_ref)):
        if nb:
            fx_bad.reset()
        if nr:
            fx_ref.reset()
        fb, fr = fx_bad.update(sb), fx_ref.update(sr)
        if fb is not None:
            feats_bad.append([fb[k] for k in names])
            feats_ref.append([fr[k] for k in names])
            t_f.append(fb["t"])
        else:
            assert fr is None
            t_f.append(np.nan)
    X_bad, X_ref = np.asarray(feats_bad, dtype=float), np.asarray(feats_ref, dtype=float)
    assert len(X_bad) == len(frame_bad) - (config.MEDIAN_N - 1 + N10)
    assert int(np.isnan(X_bad).sum()) == 0
    assert np.isfinite(X_bad).all()
    np.testing.assert_allclose(X_bad, X_ref, rtol=1e-9, atol=1e-9)

    # 2. detect/cusum.py: CusumDetector -> 0 NaN internal state, identical alarms to reference
    cus_bad, cus_ref = CusumDetector(use_wind=False), CusumDetector(use_wind=False)
    alm_bad, alm_ref = [], []
    for (nb, sb), (nr, sr) in zip(stream.samples(frame_bad), stream.samples(frame_ref)):
        if nb:
            cus_bad.reset()
        if nr:
            cus_ref.reset()
        alm_bad.append(cus_bad.update(sb))
        alm_ref.append(cus_ref.update(sr))
        if cus_bad.core.model is not None:
            assert np.isfinite([cus_bad.core.model, cus_bad.core.r_base,
                                cus_bad.core.d, cus_bad.core.S]).all()
    assert alm_bad == alm_ref and sum(alm_bad) > 0

    # 3. detect/baselines.py: ShortSlopeDetector & IrradianceStepDetector (+ array forms)
    slope_bad = stream.run(ShortSlopeDetector(rise_c=0.5), frame_bad)
    slope_ref = stream.run(ShortSlopeDetector(rise_c=0.5), frame_ref)
    np.testing.assert_array_equal(slope_bad, slope_ref)
    assert slope_bad.sum() > 0
    irr_bad = stream.run(IrradianceStepDetector(step_w_m2=100.0), frame_bad)
    irr_ref = stream.run(IrradianceStepDetector(step_w_m2=100.0), frame_ref)
    np.testing.assert_array_equal(irr_bad, irr_ref)
    assert irr_bad.sum() > 0
    seg = frame_bad["segment"].to_numpy()
    np.testing.assert_array_equal(
        irradiance_step_alarms(frame_bad["irradiance"].to_numpy(), seg, step_w_m2=100.0), irr_bad)
    # Array short_slope_alarms on causal 3-sample median matches ShortSlopeDetector
    t_med = (frame_bad[BACK_SENSORS].mean(axis=1)
             .groupby(frame_bad["segment"]).transform(lambda s: s.rolling(3).median()).to_numpy())
    assert int(np.isnan(t_med[2:]).sum()) == 0
    np.testing.assert_array_equal(short_slope_alarms(t_med, seg, rise_c=0.5), slope_bad)


def test_the_daily_report_counts_degraded_and_stopped_rows(folder, df, tmp_path):
    days, _ = folder[1], folder[2]
    date = str(_window(df)["date"].iloc[0])
    summary, day, ev, g_clear = dr.build_summary(df, date, source="test",
                                                 test_note="synthetic")
    assert summary["detector"]["degraded_rows"] == 60
    assert summary["detector"]["probe_stopped_rows"] == 20
    check = {c["name"]: c for c in summary["checks"]}["Module back T1-T5"]
    assert check["status"] in (dr.CHECK, dr.BAD)
    assert "detectors on 3-4 probes: 60 rows" in check["note"]
    assert "stopped (< 3 good): 20 rows" in check["note"]
    text = dr.telegram_text(summary)
    assert "Detectors: 60 degraded rows (3-4 good probes), 20 stopped (< 3)" in text
    pdf, png = dr.render(summary, day, ev, g_clear, tmp_path)
    assert pdf.stat().st_size > 10_000 and png.exists()


def test_a_day_with_five_good_probes_reports_no_degraded_rows(tmp_path):
    days, _ = synth.generate(seed=6, n_days=1, hard=False)
    fake_logger.write_logger_files(days, tmp_path, version=7)
    df = ingest.read_logger(tmp_path)
    summary = dr.build_summary(df, str(_window(df)["date"].iloc[0]), test_note="synthetic")[0]
    assert summary["detector"]["degraded_rows"] == summary["detector"]["probe_stopped_rows"] == 0
    assert "Detectors:" not in dr.telegram_text(summary)
    assert "probes:" not in {c["name"]: c for c in summary["checks"]}["Module back T1-T5"]["note"]


def test_the_historian_gives_the_same_degraded_and_stopped_rows(folder, df, tmp_path):
    db = tmp_path / "h.sqlite"
    conn = historian.connect(db)
    FolderIngest(conn, folder[0]).poll(wall=1e9)
    conn.close()
    h, _ = dr.load_historian(db)
    a, b = _window(df), _window(h)
    assert len(a) == len(b)
    assert (a["probe_degraded"].to_numpy() == b["probe_degraded"].to_numpy()).all()
    assert (a["segment"].to_numpy() == b["segment"].to_numpy()).all()
    date = str(a["date"].iloc[0])
    assert dr.build_summary(h, date)[0]["detector"] == dr.build_summary(df, date)[0]["detector"]


def test_good_probe_set_transition_restarts_detectors_and_prevents_false_alarm(tmp_path):
    """When a biased probe is flagged (or unflagged), the subset mean steps abruptly;
    restarting the segment at any good-probe set change prevents a false alarm on PC
    and matches the board's DET_RESET transition rule."""
    import pandas as pd
    from detect import stream
    from detect.cusum_inc import CusumIncDetector
    from detect.threshold import ThresholdDetector

    # Flat steady day (zero real spikes): T1,T2,T4,T5 = 45 C, T3 biased at 30 C until flagged,
    # then T3 biased at 60 C when unflagged -> +3 C mean step at BOTH transitions if not reset!
    n = 300
    ts = pd.date_range("2026-12-22 08:00:00", periods=n, freq="10s")
    days = pd.DataFrame({
        "date": ts.strftime("%Y-%m-%d"),
        "time": ts.strftime("%H:%M:%S"),
        "T1": 45.0, "T2": 45.0, "T3": 30.0, "T4": 45.0, "T5": 45.0,
        "T_ambient": 30.0, "humidity": 35.0, "irradiance": 800.0,
        "voltage": 18.0, "current": 4.5, "power": 81.0, "wind": np.nan,
        "probe_flag": 0,
    })
    # Transition 1 at row 100: T3 flagged (5 -> 4 good probes, mean jumps 42 -> 45 C)
    days.loc[100:199, "probe_flag"] = bit("T3_DEV")
    # Transition 2 at row 200: T3 returns hot at 60 C (4 -> 5 good probes, mean jumps 45 -> 48 C)
    days.loc[200:, "T3"] = 60.0

    fake_logger.write_logger_files(days, tmp_path, version=7)
    df = ingest.read_logger(tmp_path)
    frame = ingest.detector_frame(df)

    # Segments must split at BOTH transitions (row 100 and row 200) -> 3 segments total
    assert frame["segment"].nunique() == 3
    assert df["segment"].iloc[100] == df["segment"].iloc[99] + 1
    assert df["segment"].iloc[200] == df["segment"].iloc[199] + 1

    # Neither threshold nor CUSUM may false-alarm on the steady temperature with probe steps
    thr_alarms = stream.run(ThresholdDetector(rise_c=2.5, gate=None), frame)
    cus_alarms = stream.run(CusumIncDetector(kappa=0.02, h=1.0), frame)
    assert not thr_alarms.any()
    assert not cus_alarms.any()

    # Also verify detector_frame() itself splits if probe_flag changes inside a single segment
    df_direct = df.copy()
    df_direct["segment"] = 0
    direct_frame = ingest.detector_frame(df_direct)
    assert direct_frame["segment"].nunique() == 3

    # Board firmware logger.ino must also reset detectors on good-probe set change with ST_DET_RESET
    import pathlib
    ino = (pathlib.Path(__file__).resolve().parents[1] / "firmware/logger/logger.ino").read_text()
    assert "det_good_mask" in ino or "probe_det_gate_step" in ino

