"""The ESP32's on-board detectors follow the PC's bad-probe rule (decision Asim 2026-12-21).

A back-sheet probe is bad on a row when it is empty, reads 85 / -127 degC (DS18B20
sentinels), or is flagged in the row's probe_flag. The detectors use the mean of the good
T1..T5 when at least MIN_GOOD_PROBES (3) are good, else the row gets no detector output.

Board side: firmware/libraries/PvDaq/src/pv_probe_logic.c (probe_detector_inputs and
probe_det_gate_step) and the detectors of export/c/nasim.c (back_mean skips NaN),
compiled on the PC and called directly through ctypes. logger.ino sample() delegates its
detector gate to probe_det_gate_step().
PC side: analysis/ingest.py read_logger -> detector_frame -> detect/stream.py samples.
All data is SYNTHETIC (analysis/campaign_dryrun.py, written by the firmware's own C logger).
"""
import ctypes
import math
import pathlib
import re
import subprocess
import tempfile

import numpy as np
import pandas as pd
import pytest

import config
from analysis import campaign_dryrun as dry
from analysis import ingest
from control import clib
from data.schema import BACK_SENSORS, PROBE_FLAG_BITS, PROBE_FLAG_LATE_S
from detect import stream
from detect.cusum_inc import CusumIncDetector
from detect.features import FeatureExtractor, back_mean, feature_names
from detect.threshold import ThresholdDetector

ROOT = pathlib.Path(__file__).resolve().parents[1]
C_DIR = ROOT / "export/c"
PV_CONFIG = ROOT / "firmware/libraries/PvDaq/src/pv_config.h"
LOGGER_INO = ROOT / "firmware/logger/logger.ino"
needs_gcc = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


def _define(path, name):
    m = re.search(rf"#define\s+{name}\s+(\S+)", pathlib.Path(path).read_text())
    return float(m.group(1))


def _ino_const(name):
    m = re.search(rf"\b{name}\s*=\s*([0-9 *]+);", LOGGER_INO.read_text())
    return eval(m.group(1))                                     # noqa: S307  "6 * 60"


TUNED = C_DIR / "generated/nasim_tuned.h"
MIN_GOOD_BOARD = int(re.search(r"constexpr int MIN_GOOD_PROBES = (\d+);",
                               PV_CONFIG.read_text()).group(1))


# --- the constant and the C helper -----------------------------------------------------------

def test_the_board_constant_equals_the_pc_constant():
    assert MIN_GOOD_BOARD == config.MIN_GOOD_PROBES == 3
    text = LOGGER_INO.read_text()
    assert "probe_det_gate_init(&det_gate, &gate_cfg)" in text
    assert "MIN_GOOD_PROBES" in text and "probe_det_gate_step(" in text
    assert "if (n < MIN_GOOD_PROBES) return NAN;" in text    # rowPanelMeanT, same rule


def bit(name):
    return 1 << PROBE_FLAG_BITS[name]


@needs_gcc
def test_the_reports_look_back_as_far_as_the_boards_mark_is_late():
    """A probe goes bad at any moment (0 = the board starts with it bad): its bit comes at most
    PROBE_FLAG_LATE_S later, and the reports leave out no more than one check too many."""
    text = PV_CONFIG.read_text()
    c = {n: float(re.search(rf"constexpr \w+ {n} = ([0-9.]+)f?;", text).group(1))
         for n in ("PROBE_CHECK_S", "PROBE_FAULT_MIN", "PROBE_DEV_MAX_C", "PROBE_LSB_C", "PROBE_MEDIAN_MOVE_C")}
    cfg = clib.ProbeCfg(enabled=1, check_s=int(c["PROBE_CHECK_S"]),
                        fault_checks=int(c["PROBE_FAULT_MIN"] * 60 / c["PROBE_CHECK_S"]),
                        dev_max_c=c["PROBE_DEV_MAX_C"], lsb_c=c["PROBE_LSB_C"],
                        median_move_c=c["PROBE_MEDIAN_MOVE_C"])
    so, late = clib.lib(), []
    for kind in ("DEV", "STUCK"):
        for start in range(0, 620, 20):
            p = clib.ProbeCheck()
            so.probe_init(ctypes.byref(p), ctypes.byref(cfg))
            for t in range(0, 7200, 10):
                module = 40 + t / 600
                t3 = module if t < start else module + 20 if kind == "DEV" else 40 + start / 600
                so.probe_update(ctypes.byref(p), t, (ctypes.c_float * 5)(module, module, t3, module, module))
                if p.flags & bit(f"T3_{kind}"):
                    late.append(t - start)
                    break
    assert len(late) == 62
    assert PROBE_FLAG_LATE_S - c["PROBE_CHECK_S"] < max(late) <= PROBE_FLAG_LATE_S


def c_inputs(so, t, flags):
    out = (ctypes.c_double * 5)()
    n = so.probe_detector_inputs((ctypes.c_float * 5)(*t), flags, out)
    return n, list(out)


@needs_gcc
@pytest.mark.parametrize("t, flags, n, bad", [
    ([40.0, 40.5, 41.0, 40.25, 39.875], 0, 5, []),
    ([40.0, 40.5, 85.0, 40.25, 39.875], 0, 4, [2]),
    ([40.0, -127.0, 41.0, 40.25, 39.875], 0, 4, [1]),
    ([40.0, 40.5, math.nan, 40.25, 39.875], 0, 4, [2]),
    ([40.0, 40.5, 41.0, 40.25, 39.875], bit("T2_DEV") | bit("T4_STUCK"), 3, [1, 3]),
    ([85.0, 40.5, 41.0, math.nan, 39.875], bit("T5_DEV"), 2, [0, 3, 4]),
    ([84.9375, 85.0625, -126.9375, 40.0, 40.0], 0, 5, []),   # next 12-bit steps are real
])
def test_probe_detector_inputs_marks_bad_probes_as_nan(t, flags, n, bad):
    so = clib.lib()
    got_n, out = c_inputs(so, t, flags)
    assert got_n == n
    for k in range(5):
        assert math.isnan(out[k]) == (k in bad)
        if k not in bad:
            assert out[k] == np.float32(t[k])


@needs_gcc
def test_the_board_and_the_pc_call_the_same_probes_good_on_random_rows():
    so, rng = clib.lib(), np.random.default_rng(7)
    rows = []
    for _ in range(2000):
        t = np.round(rng.normal(45, 5, 5) * 16) / 16
        t[rng.random(5) < 0.1] = 85.0
        t[rng.random(5) < 0.05] = -127.0
        t[rng.random(5) < 0.1] = np.nan
        rows.append([*t, int(rng.integers(0, 1 << 10)) if rng.random() < 0.3 else 0])
    df = pd.DataFrame(rows, columns=[*BACK_SENSORS, "probe_flag"])
    raw = df.copy()
    ingest._mask_sensor_sentinels(df)                      # what read_logger does first
    good_pc = ingest.good_probes(df).to_numpy()
    for i, r in raw.iterrows():
        n, out = c_inputs(so, r[BACK_SENSORS].to_numpy(dtype=float), int(r["probe_flag"]))
        assert n == good_pc[i].sum()
        assert (~np.isnan(out) == good_pc[i]).all()


def test_back_mean_is_the_plain_mean_with_five_values_and_skips_nan():
    rng = np.random.default_rng(3)
    for _ in range(500):
        t = tuple(float(x) for x in rng.normal(45, 8, 5))
        assert back_mean(t) == sum(t) / len(t)            # bit for bit: old results unchanged
    assert back_mean((40.0, math.nan, 42.0, math.nan, 44.0)) == 42.0
    assert math.isnan(back_mean((math.nan,) * 5))


# --- board vs PC on the stuck-at-85 day ------------------------------------------------------

WRAP = r"""
#include <math.h>
#include "nasim.h"
#include "nasim_tuned.h"
void nasim_score_nowind(real *input, real *output);
static gbt_detector_t det;
static thr_detector_t thr;
static cusum_inc_t cus;
/* as logger.ino setup() and resetDetectors() */
void b_init(void) {
  gbt_init(&det, nasim_score_nowind, 0, 1, NASIM_TUNED_P_THRESHOLD, NASIM_GBT_PERSIST);
  thr_init(&thr, NASIM_TUNED_THR_RISE_C);
  cusum_inc_init(&cus, NASIM_TUNED_CUSUM_KAPPA_C, NASIM_TUNED_CUSUM_H_C);
}
void b_reset(void) { gbt_reset(&det); thr_reset(&thr); cusum_inc_reset(&cus); }
int b_nfeat(void) { return det.n_features; }
/* as logger.ino sample(), inside `if (complete && in_window)` */
int b_update(const double *t5, double ta, double g, int doy, double minute, double *p,
             double *f) {
  sample_t s;
  for (int k = 0; k < N_BACK; k++) s.t_back[k] = t5[k];
  s.ta = ta; s.g = g; s.wind = NAN; s.doy = doy; s.minute = minute;
  int a = 0;
  if (gbt_update(&det, &s)) a |= NASIM_ALARM_NASIM;
  if (thr_update(&thr, &s)) a |= NASIM_ALARM_THRESHOLD;
  if (cusum_inc_update(&cus, &s)) a |= NASIM_ALARM_CUSUM;
  *p = det.p;
  for (int i = 0; i < det.n_features; i++) f[i] = det.f[i];
  return a;
}
"""


@pytest.fixture(scope="module")
def det_lib():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="board_det_"))
    (tmp / "wrap.c").write_text(WRAP)
    out = tmp / "board_det.so"
    subprocess.run([clib.find_gcc(), "-std=c99", "-O2", "-Wall", "-Werror", "-shared", "-fPIC",
                    f"-I{C_DIR}", f"-I{C_DIR / 'generated'}", str(C_DIR / "nasim.c"),
                    str(C_DIR / "generated/nasim_model_nowind.c"), str(tmp / "wrap.c"),
                    "-o", str(out), "-lm"], check=True)
    so = ctypes.CDLL(str(out))
    D = ctypes.POINTER(ctypes.c_double)
    so.b_update.argtypes = [D, ctypes.c_double, ctypes.c_double, ctypes.c_int, ctypes.c_double,
                            D, D]
    return so


def raw_rows(folder):
    """The rows as the logger wrote them (85 / -127 not masked): what the board had."""
    out = []
    for f in sorted(pathlib.Path(folder).glob("2*.csv")):
        header = None
        for line in f.read_text().splitlines():
            if line.startswith("#") or not line:
                continue
            if line.startswith("date,"):
                header = line.split(",")
                continue
            v = dict(zip(header, line.split(",")))
            num = lambda c: float(v[c]) if v.get(c) not in ("", None) else math.nan  # noqa: E731
            out.append({"date": v["date"], "time": v["time"],
                        "t": [num(s) for s in BACK_SENSORS], "ta": num("T_ambient"),
                        "g": num("irradiance"), "flags": int(v["probe_flag"] or 0)})
    return out


def board_outputs(so, det, rows):
    """Run the firmware's C detector gate (pv_probe_logic.c probe_det_gate_step) and C
    detectors (export/c/nasim.c) row by row: {UTC second: (p, alarm bits, features)} for
    the rows that got an output, plus the count of rows skipped for want of good probes."""
    utc_off = _ino_const("UTC_OFFSET_S")
    start, end = _ino_const("NASIM_START_MIN"), _ino_const("NASIM_END_MIN")
    reset_after = int(_define(C_DIR / "generated/nasim_config.h", "NASIM_DET_RESET_AFTER_FAILS"))
    det.b_init()
    gate_cfg = clib.DetGateCfg(start_min=start, end_min=end, min_good_probes=MIN_GOOD_BOARD,
                               reset_after_fails=reset_after)
    gate = clib.DetGate()
    so.probe_det_gate_init(ctypes.byref(gate), ctypes.byref(gate_cfg))
    got, starved = {}, 0
    nf = det.b_nfeat()
    for r in rows:
        have_time = bool(r["date"])
        unix = int(pd.Timestamp(f"{r['date']} {r['time']}", tz="UTC").timestamp()) \
            if have_time else None
        lt = pd.Timestamp(unix + utc_off, unit="s") if have_time else None
        minute = lt.hour * 60 + lt.minute if have_time else -1
        doy = lt.day_of_year if have_time else -1
        T = (ctypes.c_double * 5)()
        n_good = ctypes.c_int(0)
        mask = ctypes.c_uint8(0)
        act = so.probe_det_gate_step(
            ctypes.byref(gate), int(have_time), doy, minute,
            (ctypes.c_float * 5)(*r["t"]), r["flags"], r["ta"], r["g"],
            T, ctypes.byref(n_good), ctypes.byref(mask))
        if act & clib.PROBE_GATE_RESET:
            det.b_reset()
        if act & clib.PROBE_GATE_RUN:
            p, f = ctypes.c_double(), (ctypes.c_double * 12)()
            a = det.b_update(T, r["ta"], r["g"], doy, minute + lt.second / 60.0,
                             ctypes.byref(p), f)
            got[unix] = (p.value, a, list(f)[:nf])
        elif (act & clib.PROBE_GATE_SKIPPED) and have_time and start <= minute < end \
                and n_good.value < MIN_GOOD_BOARD:
            starved += 1
    return got, starved


def pc_outputs(det, frame):
    """The PC: the same C detectors fed with detector_frame through detect/stream.py."""
    det.b_init()
    got, nf = {}, det.b_nfeat()
    unix = (frame["t_utc"].astype("int64") // 10**9 if frame["t_utc"].dt.unit == "ns"
            else frame["t_utc"].astype("int64") // 10**6).to_numpy()
    for i, (new, s) in enumerate(stream.samples(frame)):
        if new:
            det.b_reset()
        p, f = ctypes.c_double(), (ctypes.c_double * 12)()
        a = det.b_update((ctypes.c_double * 5)(*s.t_back), s.ta, s.g, s.doy, s.minute,
                         ctypes.byref(p), f)
        got[int(unix[i])] = (p.value, a, list(f)[:nf])
    return got


@pytest.fixture(scope="module")
def stuck_day(tmp_path_factory):
    made = dry.make_day(tmp_path_factory.mktemp("stuck85") / "sd_card", "stuck85")
    df = ingest.read_logger(made["folder"])
    return made, df, ingest.detector_frame(df)


def _same(a, b):
    return (math.isnan(a) and math.isnan(b)) or a == b


@needs_gcc
def test_board_and_pc_give_the_same_detector_output_on_the_stuck_at_85_day(stuck_day, det_lib):
    made, df, frame = stuck_day
    so = clib.lib()
    board, starved = board_outputs(so, det_lib, raw_rows(made["folder"]))
    pc = pc_outputs(det_lib, frame)
    assert set(board) == set(pc)                       # the same rows get an output
    assert len(board) == len(frame) == 4319
    for t in board:
        (pb, ab, fb), (pp, ap, fp) = board[t], pc[t]
        assert ab == ap, t
        assert _same(pb, pp), t
        if not math.isnan(pb):                         # det.f is only valid with a p
            assert fb == fp, t
    # the day really tests the rule: 540 rows on 4 probes (T3 at 85) got an output,
    # one row with the whole bus at 85 got none, on both sides
    assert int(df["probe_degraded"].sum()) == 540 and starved == 1
    degraded = frame["t_utc"][frame[BACK_SENSORS].isna().any(axis=1)]
    assert len(degraded) == 540
    assert all(int(t.timestamp()) in board for t in degraded)
    assert sum(not math.isnan(board[int(t.timestamp())][0]) for t in degraded) > 400


@needs_gcc
def test_the_python_detectors_agree_with_the_board_on_the_degraded_rows(stuck_day, det_lib):
    """detect/ (the PC's streaming detectors) also average the good probes only: the same
    threshold and CUSUM alarms and the same features as the C detectors on the board."""
    made, df, frame = stuck_day
    board, _ = board_outputs(clib.lib(), det_lib, raw_rows(made["folder"]))
    order = sorted(board)
    thr = stream.run(ThresholdDetector(rise_c=_define(TUNED, "NASIM_TUNED_THR_RISE_C"),
                                       gate=None), frame)
    cus = stream.run(CusumIncDetector(_define(TUNED, "NASIM_TUNED_CUSUM_KAPPA_C"),
                                      _define(TUNED, "NASIM_TUNED_CUSUM_H_C")), frame)
    assert [bool(board[t][1] & 2) for t in order] == list(thr)
    assert [bool(board[t][1] & 4) for t in order] == list(cus)
    fx, names = FeatureExtractor(use_wind=False, hybrid=True), feature_names(False, True)
    for i, (new, s) in enumerate(stream.samples(frame)):
        if new:
            fx.reset()
        f = fx.update(s)
        c = board[order[i]][2]
        if f is None:
            assert math.isnan(board[order[i]][0])
        else:
            assert np.allclose([f[n] for n in names], c, rtol=1e-9, atol=1e-9), order[i]
    assert not np.isnan([back_mean(s.t_back) for _, s in stream.samples(frame)]).any()


@needs_gcc
def test_probe_det_gate_step_decisions_via_ctypes():
    """The board's detector gate lives in pv_probe_logic.c (probe_det_gate_step) and is
    tested directly through ctypes: windowing, >= MIN_GOOD_PROBES, 4-row bridging / 5-row
    DET_RESET, new-day reset, and DET_RESET on any change of the good-probe bitmask."""
    so = clib.lib()
    cfg = clib.DetGateCfg(start_min=6 * 60, end_min=18 * 60, min_good_probes=3,
                          reset_after_fails=5)
    gate = clib.DetGate()
    so.probe_det_gate_init(ctypes.byref(gate), ctypes.byref(cfg))

    def step(have_time=1, doy=100, minute=600, t=(45.0, 45.2, 45.4, 45.1, 44.9),
             flags=0, ta=30.0, g=800.0):
        out_t = (ctypes.c_double * 5)()
        n_good = ctypes.c_int(0)
        mask = ctypes.c_uint8(0)
        act = so.probe_det_gate_step(
            ctypes.byref(gate), have_time, doy, minute,
            (ctypes.c_float * 5)(*t), flags, ta, g,
            out_t, ctypes.byref(n_good), ctypes.byref(mask))
        return act, list(out_t), n_good.value, mask.value

    RUN = clib.PROBE_GATE_RUN
    RESET = clib.PROBE_GATE_RESET
    SKIPPED = clib.PROBE_GATE_SKIPPED
    RESET_FAILS = clib.PROBE_GATE_RESET_FAILS
    RESET_PROBES = clib.PROBE_GATE_RESET_PROBES

    # 1. Start of day: resets buffers cleanly without ST_DET_RESET, runs
    act, out_t, n_good, mask = step(doy=100, minute=360)
    assert act == (RESET | RUN) and n_good == 5 and mask == 0x1F
    # 2. Steady normal row: runs with no reset
    act, _, n_good, mask = step(doy=100, minute=360)
    assert act == RUN and n_good == 5 and mask == 0x1F
    # 3. Probe T3 flagged -> subset changes (0x1F -> 0x1B): RESET + RESET_PROBES + RUN
    act, out_t, n_good, mask = step(doy=100, minute=361, flags=bit("T3_DEV"))
    assert act == (RESET | RESET_PROBES | RUN) and n_good == 4 and mask == 0x1B
    assert math.isnan(out_t[2])
    # 4. Next row with same 4 good probes: runs without reset
    act, _, n_good, mask = step(doy=100, minute=361, flags=bit("T3_DEV"))
    assert act == RUN and n_good == 4 and mask == 0x1B
    # 5. T3 recovers (0x1B -> 0x1F): RESET + RESET_PROBES + RUN
    act, _, n_good, mask = step(doy=100, minute=362, flags=0)
    assert act == (RESET | RESET_PROBES | RUN) and n_good == 5 and mask == 0x1F
    # 6. Four unusable rows (< 3 good probes) are bridged if the same probe set resumes
    bad_t = (85.0, -127.0, math.nan, 45.0, 45.0)
    for _ in range(4):
        act, _, n_good, _ = step(doy=100, minute=363, t=bad_t)
        assert act == SKIPPED and n_good == 2
    act, _, _, _ = step(doy=100, minute=364)
    assert act == RUN
    # 7. One skipped row followed by a different good-probe mask resets on resume
    assert step(doy=100, minute=365, g=math.nan)[0] == SKIPPED
    assert step(doy=100, minute=365, flags=bit("T1_STUCK"))[0] == (RESET | RESET_PROBES | RUN)
    # 8. Five unusable rows trigger DET_RESET on the 5th only; resuming starts cleanly
    for k in range(1, 7):
        act, _, _, _ = step(have_time=0)
        expected = (SKIPPED | RESET | RESET_FAILS) if k == 5 else SKIPPED
        assert act == expected
    act, _, _, _ = step(doy=100, minute=370)
    assert act == (RESET | RUN)
    # 9. Leaving day window resets once, then stays idle (0)
    assert step(doy=100, minute=18 * 60)[0] == RESET
    assert step(doy=100, minute=18 * 60 + 1)[0] == 0
    # 10. Next day enters cleanly without ST_DET_RESET
    assert step(doy=101, minute=6 * 60)[0] == (RESET | RUN)


@needs_gcc
def test_probe_det_gate_and_pc_agree_on_flag_transition_with_zero_false_alarms(tmp_path, det_lib):
    """End-to-end parity on a biased probe flagged mid-day and unflagged later: the C gate
    (probe_det_gate_step) and PC (analysis/ingest.py) restart on the same rows and emit
    identical detector outputs with zero false alarms."""
    from analysis import fake_logger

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
    days.loc[100:199, "probe_flag"] = bit("T3_DEV")
    days.loc[200:, "T3"] = 60.0
    fake_logger.write_logger_files(days, tmp_path, version=7)

    df = ingest.read_logger(tmp_path)
    frame = ingest.detector_frame(df)
    board, starved = board_outputs(clib.lib(), det_lib, raw_rows(tmp_path))
    pc = pc_outputs(det_lib, frame)
    assert starved == 0 and set(board) == set(pc) and len(board) == n
    for t in board:
        (pb, ab, fb), (pp, ap, fp) = board[t], pc[t]
        assert ab == ap == 0, t
        assert _same(pb, pp), t
        if not math.isnan(pb):
            assert fb == fp, t


