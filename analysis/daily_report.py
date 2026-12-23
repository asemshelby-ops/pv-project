"""One-page daily report of the outdoor campaign, plus a short Telegram message.

    python -m analysis.daily_report --data data/raw              newest day in the folder
    python -m analysis.daily_report --data data/raw --date 2026-12-16
    python -m analysis.daily_report --db out/scada/historian.sqlite
    python -m analysis.daily_report --data data/raw --telegram   also send to the phone

Input: the logger's day files (a copy of the SD card, analysis/ingest.py) or the SCADA
historian (scada/historian.py, opened READ-ONLY). The historian holds fewer columns
(no cycle_ms; bat_V, T_encl and probe_flag only in historians written since 2026-12-20),
so the checks on what it lacks say "not recorded".

Output in <out>/<date>/ (default out/daily):
  NASIM_daily_<date>.pdf / .png   one A4 page: verdict, completeness and gaps, hottest module
                                  and its time above 60 degC, sensor checks, irradiance /
                                  temperature / power plots, thermal spikes
  summary.json                    every number of the page
  telegram.txt                    the text that is (or would be) sent

What is checked
  * completeness: rows in the day window (config.DAY_START..DAY_END, local time) against
    one row per config.DT_S; every gap of GAP_LIST_S or more; restarts of the board;
  * sensors: share of valid readings, range, a back sensor that disagrees with the other
    four or does not move, night offset of the pyranometer, irradiation against clear
    sky, battery minimum, enclosure maximum, the logger's own fault counters;
  * thermal spikes: analysis/events.py (the paper's reference labelling) on the day, and
    the on-board detector's alarms if the logger wrote them.
Every limit below, and config.PROBE_OFF_C / PROBE_OFF_S for leaving a back sensor out, is a
screening limit for a daily look at the data [ASSUMPTION], not a sensor specification and not
a result. The report never changes a data file.

Telegram: the text goes through scada/notify.py (same config file, same client, token never
printed); the PDF is added with sendDocument. A report is sent once per day of data
(<out>/<date>/sent.json); --resend overrides. One sent while the day is still running
(sent-so-far.json) does not hold back the report of the whole day. Data marked synthetic or
replayed is sent only with --allow-test and is then labelled TEST.
"""
import argparse
import datetime
import json
import pathlib
import sqlite3
import sys
import textwrap
import urllib.error
import urllib.request
import uuid
import warnings
from contextlib import closing

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

import config  # noqa: E402
from analysis import events as ev_mod  # noqa: E402
from analysis import ingest  # noqa: E402
from data.schema import (ALARM_BITS, BACK_SENSORS, STATUS_BITS, has_alarm,  # noqa: E402
                         has_status)

# --- screening limits [ASSUMPTION] --------------------------------------------------------
COMPLETE_OK, COMPLETE_BAD = 0.98, 0.90      # share of the day window's rows
GAP_LIST_S = 60.0                           # gaps this long are listed
GAP_CHECK_S, GAP_BAD_S = 5 * 60.0, 30 * 60.0
VALID_OK, VALID_BAD = 0.98, 0.90            # share of rows with a reading, per channel
T_BACK_RANGE_C = (-5.0, 95.0)               # plausible back-sheet temperature
STUCK_ROWS = 180                            # 30 min without any change ...
STUCK_OTHERS_C = 1.0                        # ... while the other sensors moved this much
T_AMBIENT_RANGE_C = (0.0, 55.0)
G_NIGHT_OFFSET_WM2 = 10.0                   # median reading with the sun below the horizon
G_OVER_CLEAR = 1.15                         # day's irradiation / clear-sky irradiation
VOLTAGE_RANGE_V = (-0.5, 25.0)              # listing Voc 21.5 V
CURRENT_RANGE_A = (-0.3, 6.5)               # listing Isc 5.88 A
BAT_CHECK_V, BAT_BAD_V = 11.8, 11.0         # 12 V AGM battery that also feeds the logger
T_ENCL_CHECK_C, T_ENCL_BAD_C = 60.0, 70.0   # logger box
CYCLE_CHECK_MS = 8000                       # one row should take well under the 10 s period

T_HOT_C = 60.0                              # the report says how long the module was above this;
                                            # a round number, not a limit, sets no colour

OK, CHECK, BAD, NA = "ok", "check", "bad", "na"
RANK = {NA: 0, OK: 0, CHECK: 1, BAD: 2}
VERDICT = {0: "GOOD", 1: "CHECK", 2: "PROBLEM"}
INK, MUTED, GRID = "#0b0b0b", "#52514e", "#d9d8d4"
BLUE, ORANGE, AQUA, VIOLET = "#2a78d6", "#eb6834", "#1baf7a", "#8a5bd1"
STATUS_COLOUR = {OK: "#1b8f5a", CHECK: "#d98a00", BAD: "#c8372d", NA: "#9a9993"}
SENTINEL = "SCADA_FOLDER.txt"               # scada/replay.py marks folders it made with it
A4 = (8.27, 11.69)


# --- reading -------------------------------------------------------------------------------

def load_folder(folder):
    """The logger files of `folder` as the ingest table, and the warnings it gave."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        df = ingest.read_logger(folder)
    return df, [str(w.message) for w in caught]


def load_historian(db):
    """The samples of a SCADA historian as the same table. The file is opened read-only.
    Returns (table, mode) with mode = the historian's "live" / "replay"."""
    uri = pathlib.Path(db).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn:
        raw = pd.read_sql_query("SELECT * FROM samples ORDER BY t_utc", conn)
        row = conn.execute("SELECT value FROM meta WHERE key = 'mode'").fetchone()
    if raw.empty:
        raise ValueError(f"no samples in {db}")
    df = raw.drop(columns=["source", "ingested_wall"])
    df["t_utc"] = pd.to_datetime(df["t_utc"], unit="s", utc=True)
    for c in ("bat_V", "T_encl", "cycle_ms", "probe_flag", "p"):
        if c not in df:
            df[c] = np.nan
    for c in ("uptime_ms", "status", "sens_fail", "ring_rows", "ring_dropped", "alarm",
              "probe_flag", "cycle_ms"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    df["charge_limited"] = 0
    return ingest.localise_and_segment(df), (row[0] if row else None)


def due_day(now_local):
    """The local day a report made at `now_local` is about: today once its day window has begun,
    before that the day that just ended."""
    begun = now_local.floor("10s") > pd.Timestamp(f"{now_local:%Y-%m-%d} {config.DAY_START}")
    return f"{now_local if begun else now_local - pd.Timedelta(days=1):%Y-%m-%d}"


def pick_day(df, date=None, now_local=None):
    """(date, rows of that local day). Default: the newest local day in the table. Today counts
    only once its day window has begun; there is nothing to report on it before."""
    days = sorted(df["date"].unique())
    today = None if now_local is None else f"{now_local:%Y-%m-%d}"
    if today and due_day(now_local) != today:
        days = [d for d in days if d != today]
    if not days or date not in (None, *days):
        raise ValueError(f"nothing to report on {date or today}: no rows, or before "
                         f"{config.DAY_START[:5]} of that day")
    date = date or days[-1]
    return date, df[df["date"] == date].reset_index(drop=True)


# --- checks --------------------------------------------------------------------------------

def _window(day):
    return day[(day["time"] >= config.DAY_START) & (day["time"] < config.DAY_END)]


def _hm(t):
    return pd.Timestamp(t).strftime("%H:%M")


def _dur(seconds, h_from=120):
    m = int(round(seconds / 60.0))
    if m == 0 and seconds > 0:
        return "under 1 min"
    return f"{m} min" if m < h_from else f"{m // 60} h {m % 60:02d} min"


def completeness(day, date, now_local=None):
    """Rows of the day window against one per DT_S, and the gaps. `now_local` (naive local
    time) shortens the window of a day that is still running."""
    start = pd.Timestamp(f"{date} {config.DAY_START}")
    end = pd.Timestamp(f"{date} {config.DAY_END}")
    running = now_local is not None and start < now_local < end
    if running:
        end = pd.Timestamp(now_local).floor("10s")
    w = _window(day)
    w = w[w["t_local"] < end]
    expected = max(int((end - start).total_seconds() / config.DT_S), 1)
    t = w["t_local"].to_numpy()
    edges = np.concatenate(([start.to_datetime64() - np.timedelta64(int(config.DT_S), "s")],
                            t, [end.to_datetime64()]))
    step = np.diff(edges) / np.timedelta64(1, "s")
    gaps = [{"start": _hm(pd.Timestamp(edges[k]) + pd.Timedelta(seconds=config.DT_S)),
             "end": _hm(edges[k + 1]), "seconds": float(step[k] - config.DT_S)}
            for k in np.flatnonzero(step - config.DT_S >= GAP_LIST_S)]
    up = day["uptime_ms"].astype("float64")
    restarts = int((up.diff() < 0).sum())
    share = len(w) / expected
    longest = max((g["seconds"] for g in gaps), default=0.0)
    share_status = BAD if share < COMPLETE_BAD else CHECK if share < COMPLETE_OK else OK
    gap_status = BAD if longest >= GAP_BAD_S else CHECK if longest >= GAP_CHECK_S else OK
    return {"rows": int(len(w)), "expected": expected, "share": share,
            "window": f"{config.DAY_START[:5]}-{end:%H:%M}",
            "usable_rows": int((w["segment"] >= 0).sum()),
            "segments": int(w.loc[w["segment"] >= 0, "segment"].nunique()),
            "rows_all_day": int(len(day)), "gaps": gaps, "longest_gap_s": longest,
            "missing_s": float(sum(g["seconds"] for g in gaps)),
            "restarts": restarts, "running": bool(running),
            "first_row": _hm(day["t_local"].iloc[0]) if len(day) else None,
            "last_row": _hm(day["t_local"].iloc[-1]) if len(day) else None,
            "time_rebuilt": int((day["time_source"] != "rtc").sum()),
            "share_status": share_status, "gap_status": gap_status,
            "status": _worst(share_status, gap_status)}


def _valid(series, n):
    return float(series.notna().sum()) / n if n else 0.0


def _valid_status(share):
    return BAD if share < VALID_BAD else CHECK if share < VALID_OK else OK


def _worst(*statuses):
    return max(statuses, key=RANK.get)


def _check(name, value, status, note=""):
    return {"name": name, "value": value, "status": status, "note": note}


def _stuck(w):
    """Back sensors that did not change at all over STUCK_ROWS rows while the mean of the
    other four moved by STUCK_OTHERS_C or more."""
    out = []
    if len(w) <= STUCK_ROWS:
        return out
    for s in BACK_SENSORS:
        own = w[s].rolling(STUCK_ROWS)
        others = w[[c for c in BACK_SENSORS if c != s]].mean(axis=1).rolling(STUCK_ROWS)
        flat = (own.max() - own.min() == 0) & (others.max() - others.min() >= STUCK_OTHERS_C)
        if bool(flat.any()):
            out.append(s)
    return out


def _far_off(day):
    """{back sensor: words} for those that were far from the others for config.PROBE_OFF_S or more."""
    far = ingest.far_off(day)
    return {s: f"{_dur(far[s].sum() * config.DT_S)} over {config.PROBE_OFF_C:.0f} degC from the others, "
               f"first at {_hm(day.loc[far[s].idxmax(), 't_local'])}"
            for s in BACK_SENSORS if far[s].sum() * config.DT_S >= config.PROBE_OFF_S}


def _clear_sky(day):
    from data.synth import clear_sky_poa          # pvlib; imported late: slow to load
    times = pd.DatetimeIndex(day["t_utc"]).tz_convert(config.TZ)
    return clear_sky_poa(times)


def sensor_checks(day, g_clear=None):
    """The table of the page: one line per channel group, each with a status."""
    w = _window(day)
    n = len(w)
    out = []
    if n == 0:
        return [_check("All sensors", "no rows in the day window", BAD)]

    # back-sheet sensors
    valid = {s: _valid(w[s], n) for s in BACK_SENSORS}
    notes, status = [], _valid_status(min(valid.values()))
    low = [f"{s} {valid[s]:.0%}" for s in BACK_SENSORS if valid[s] < VALID_OK]
    if len(low) == len(BACK_SENSORS) and len({x.split()[1] for x in low}) == 1:
        low = ["T1-T5 " + low[0].split()[1]]
    none = ingest.module_temp(day).loc[w.index].isna()          # rows without any usable sensor
    if none.mean() > 1.0 - VALID_OK:
        status = _worst(status, _valid_status(1.0 - none.mean()))
        notes.append(f"no module temperature for {_dur(none.sum() * config.DT_S)}")
    if low:
        notes.append("valid: " + ", ".join(low))
    tb = w[BACK_SENSORS]
    if tb.notna().any().any():
        lo, hi = float(tb.min().min()), float(tb.max().max())
        if lo < T_BACK_RANGE_C[0] or hi > T_BACK_RANGE_C[1]:
            status = _worst(status, CHECK)
            notes.append(f"out of range {lo:.1f}..{hi:.1f} degC")
        off = _far_off(day)
        if off:
            status = _worst(status, CHECK)
            notes += ([f"{s} left out all day: {how}" for s, how in off.items()]
                      if len(BACK_SENSORS) - len(off) >= config.MIN_GOOD_PROBES else
                      [f"{', '.join(off)} far from the others: too many to leave out all day"])
        stuck = [s for s in _stuck(w) if s not in off]
        if stuck:
            status = _worst(status, CHECK)
            notes.append("not moving for 30 min: " + ", ".join(stuck))
        value = f"{lo:.1f} to {hi:.1f} degC"
    else:
        value = "no reading"
    det = detector_rows(day)
    if det["degraded_rows"] or det["probe_stopped_rows"]:
        status = _worst(status, CHECK)
        if not notes:
            notes.append("spike detectors short of sensors for " + _dur(
                (det["degraded_rows"] + det["probe_stopped_rows"]) * config.DT_S))
    out.append(_check("Module back T1-T5", value, status, "; ".join(notes)))

    # ambient and humidity
    v = _valid(w["T_ambient"], n)
    status, notes = _valid_status(v), [] if v >= VALID_OK else [f"valid {v:.0%}"]
    if w["T_ambient"].notna().any():
        lo, hi = float(w["T_ambient"].min()), float(w["T_ambient"].max())
        if lo < T_AMBIENT_RANGE_C[0] or hi > T_AMBIENT_RANGE_C[1]:
            status = _worst(status, CHECK)
            notes.append("outside 0..55 degC: sun on the sensor?")
        value = f"{lo:.1f} to {hi:.1f} degC"
        if w["humidity"].notna().any():
            value += f", RH {w['humidity'].min():.0f} to {w['humidity'].max():.0f} %"
            if w["humidity"].min() < 0 or w["humidity"].max() > 100:
                status = _worst(status, CHECK)
                notes.append("humidity outside 0..100 %")
    else:
        value = "no reading"
    out.append(_check("Air (BME280)", value, status, "; ".join(notes)))

    # irradiance
    v = _valid(w["irradiance"], n)
    status, notes = _valid_status(v), [] if v >= VALID_OK else [f"valid {v:.0%}"]
    if w["irradiance"].notna().any():
        value = f"peak {w['irradiance'].max():.0f} W/m2"
        if g_clear is not None:
            night = day.loc[g_clear <= 0.0, "irradiance"].dropna()
            if len(night) >= 30 and abs(night.median()) > G_NIGHT_OFFSET_WM2:
                status = _worst(status, CHECK)
                notes.append(f"reads {night.median():.0f} W/m2 at night")
            both = day["irradiance"].notna().to_numpy() & (g_clear > 50.0)
            if both.sum() >= 360:
                ratio = float(day["irradiance"].to_numpy()[both].sum() / g_clear[both].sum())
                value += f", {ratio:.2f} of clear sky"
                if ratio > G_OVER_CLEAR:
                    status = _worst(status, CHECK)
                    notes.append("above clear sky all day: check the scaling")
    else:
        value = "no reading"
    out.append(_check("Sun (PYR20)", value, status, "; ".join(notes)))

    # module electrical
    v = min(_valid(w["voltage"], n), _valid(w["current"], n))
    status, notes = _valid_status(v), [] if v >= VALID_OK else [f"valid {v:.0%}"]
    if w["voltage"].notna().any() and w["current"].notna().any():
        vmin, vmax = float(w["voltage"].min()), float(w["voltage"].max())
        imin, imax = float(w["current"].min()), float(w["current"].max())
        if (vmin < VOLTAGE_RANGE_V[0] or vmax > VOLTAGE_RANGE_V[1]
                or imin < CURRENT_RANGE_A[0] or imax > CURRENT_RANGE_A[1]):
            status = _worst(status, CHECK)
            notes.append("voltage or current outside the module's range")
        value = f"up to {vmax:.1f} V, {imax:.2f} A"
        limited = float(w["charge_limited"].mean())
        if limited > 0:
            notes.append(f"battery full {limited:.0%} of the day (module current cut)")
    else:
        value = "no reading"
    out.append(_check("Module V and I (INA226)", value, status, "; ".join(notes)))

    # battery (all 24 h: the night is when it runs low)
    bat = day["bat_V"].dropna()
    if len(bat):
        lo = float(bat.min())
        status = BAD if lo < BAT_BAD_V else CHECK if lo < BAT_CHECK_V else OK
        at = _hm(day.loc[bat.idxmin(), "t_local"])
        out.append(_check("Battery", f"{lo:.2f} to {bat.max():.2f} V", status,
                          f"down to {lo:.2f} V at {at}; the logger runs from this battery"
                          if status != OK else ""))
    else:
        out.append(_check("Battery", "not recorded", NA))

    # enclosure
    te = day["T_encl"].dropna()
    if len(te):
        hi = float(te.max())
        status = BAD if hi > T_ENCL_BAD_C else CHECK if hi > T_ENCL_CHECK_C else OK
        at = _hm(day.loc[te.idxmax(), "t_local"])
        out.append(_check("Logger box temperature", f"max {hi:.1f} degC", status,
                          f"{hi:.0f} degC at {at}: shade or ventilate the box"
                          if status != OK else ""))
    else:
        out.append(_check("Logger box temperature", "not recorded", NA))

    # the logger's own health
    notes, status = [], OK
    bits = {name: int(has_status(day["status"], name).sum()) for name in STATUS_BITS}
    faults = {k: v for k, v in bits.items()
              if v and k not in ("DET_SKIPPED", "DET_RESET", "SD_BUFFERED", "TROM_UNMAPPED")}
    if faults:
        status = CHECK
        notes.append("fault rows: " + ", ".join(f"{k} {v}" for k, v in faults.items()))
    dropped = day["ring_dropped"].dropna()
    restarted = day["uptime_ms"].astype("float64").diff() < 0
    rise = dropped.diff().fillna(dropped)
    # the count starts again at 0 when the buffer is empty, and after a restart from the last saved one
    lost = int(rise.where(rise >= 0, dropped.where(~restarted, 0)).sum())
    if lost:
        status = BAD
        notes.append(f"{lost} rows lost (SD card out, buffer full)")
    waiting = day["ring_rows"].dropna()
    if len(waiting) and int(waiting.iloc[-1]) > 0:
        status = _worst(status, CHECK)
        notes.append(f"{int(waiting.iloc[-1])} rows still waiting for the SD card")
    cyc = day["cycle_ms"].dropna()
    if len(cyc) and int(cyc.max()) > CYCLE_CHECK_MS:
        status = _worst(status, CHECK)
        notes.append(f"slowest row {int(cyc.max())} ms")
    restarts = int(restarted.sum())
    if restarts:
        status = _worst(status, CHECK)
        notes.append(f"{restarts} restart(s)")
    rebuilt = int((day["time_source"] != "rtc").sum())
    if rebuilt:
        status = _worst(status, CHECK)
        notes.append(f"{rebuilt} rows without clock time")
    out.append(_check("Logger health", "no faults" if status == OK else "see note", status,
                      "; ".join(notes)))
    return out


def detector_rows(day):
    """Rows of the day window the detectors used; with the sun up (above config.G_FLOOR), how many
    of them on fewer than 5 good back-sheet probes (probe_degraded), and how many they skipped only
    because fewer than config.MIN_GOOD_PROBES probes were good (time and the other inputs were
    there). Before sunrise there is no spike to miss, and after a still night the logger can take
    healthy probes for stuck."""
    w = _window(day)
    if "probe_degraded" not in w or "n_good_probes" not in w:
        return {"usable_rows": int((w["segment"] >= 0).sum()) if "segment" in w else 0,
                "degraded_rows": 0, "probe_stopped_rows": 0}
    rest_ok = (w[ingest.ENV_REQUIRED].notna().all(axis=1)
               & w["time_source"].isin(["rtc", "estimated"]))
    sun = w["irradiance"] > config.G_FLOOR
    return {"usable_rows": int((w["segment"] >= 0).sum()),
            "degraded_rows": int((sun & (w["probe_degraded"] == 1)).sum()),
            "probe_stopped_rows": int((sun & rest_ok
                                       & (w["n_good_probes"] < config.MIN_GOOD_PROBES)).sum())}


def _detector_words(det):
    """What the bad back sensors did to the on-board spike detectors, "" if nothing."""
    words = []
    if det["degraded_rows"]:
        words.append(f"{_dur(det['degraded_rows'] * config.DT_S)} on only "
                     f"{config.MIN_GOOD_PROBES}-4 good back sensors")
    if det["probe_stopped_rows"]:
        words.append(f"{_dur(det['probe_stopped_rows'] * config.DT_S)} off (fewer than "
                     f"{config.MIN_GOOD_PROBES} good)")
    return "Spike detectors: " + ", ".join(words) if words else ""


def spikes(day):
    """The reference labelling on the day's usable rows, without the back sensors that do not
    count: (event table, summary)."""
    frame = ingest.detector_frame(ingest.report_rows(day))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ev = ev_mod.label(frame) if len(frame) else pd.DataFrame(columns=ev_mod.COLUMNS)
    sp = ev[(ev["class"] == "spike") & ev["valid"].astype(bool)]
    summary = {"usable_rows": int(len(frame)), "spikes": int(len(sp)),
               "minor": int(((ev["class"] == "minor") & ev["valid"].astype(bool)).sum()),
               "by_cause": {k: int(v) for k, v in sp["cause"].value_counts().items()},
               "largest_C": float(sp["size_C"].max()) if len(sp) else None,
               "largest_at": _hm(sp.loc[sp["size_C"].idxmax(), "start"]) if len(sp) else None,
               "onboard_alarms": {}}
    for name in ALARM_BITS:
        on = has_alarm(day["alarm"], name)
        n = int((on & ~on.shift(fill_value=False)).sum())
        if n:
            summary["onboard_alarms"][name] = n
    return ev, summary


def day_numbers(day, expected):
    """Headline numbers of the day. `expected`: rows the day window should have so far; the
    time above T_HOT_C is DT_S per row. "missing_s": how long each was not measured."""
    w = _window(day)
    counted = ingest.counted_probes(day).loc[w.index]
    out = {"t_mod_max_C": None, "t_mod_max_at": None, "t_air_then_C": None,
           "t_mod_hot_s": None, "t_mod_without": [s for s in BACK_SENSORS if not counted[s].any()],
           "g_peak_Wm2": None, "irradiation_kWh_m2": None, "energy_Wh": None,
           "p_max_W": None}
    tm = ingest.module_temp(day).loc[w.index]
    out["missing_s"] = {name: float((expected - v.notna().sum()) * config.DT_S)
                        for name, v in (("t_mod", tm), ("sun", w["irradiance"]), ("power", w["power"]))}
    if tm.notna().any():
        k = tm.idxmax()
        out.update(t_mod_max_C=float(tm[k]), t_mod_max_at=_hm(w.loc[k, "t_local"]),
                   t_mod_hot_s=float((tm > T_HOT_C).sum() * config.DT_S))
        if pd.notna(w.loc[k, "T_ambient"]):
            out["t_air_then_C"] = float(w.loc[k, "T_ambient"])
    if w["irradiance"].notna().any():
        out["g_peak_Wm2"] = float(w["irradiance"].max())
        out["irradiation_kWh_m2"] = float(w["irradiance"].sum() * config.DT_S / 3.6e6)
    if w["power"].notna().any():
        out["p_max_W"] = float(w["power"].max())
        out["energy_Wh"] = float(w["power"].sum() * config.DT_S / 3600.0)
    return out


def _at_least(num, name, words):
    """`words` in front of a maximum or a sum of which GAP_CHECK_S or more was not measured: the
    real one can only be higher. Else nothing."""
    return words if num["missing_s"][name] >= GAP_CHECK_S else ""


def _time_hot(num, at_least):
    """(time above T_HOT_C, time not measured) in words, for the page and the message. With
    GAP_CHECK_S or more not measured the first is only what was seen: a minimum, rounded down,
    with `at_least` in front."""
    hot, lost = num["t_mod_hot_s"], num["missing_s"]["t_mod"]
    if hot is None:
        return "no data", ""
    if lost < GAP_CHECK_S:
        return _dur(hot, 60), ""
    seen = ("not seen" if hot == 0 else at_least + f"{hot:.0f} s" if hot < 60
            else at_least + _dur(hot // 60 * 60, 60))
    return seen, f"{_dur(lost)} not measured"


def campaign(df, date):
    """Totals over every day in the table up to `date` (cheap; recomputed each run)."""
    past = df[df["date"] <= date]
    q = ingest.day_quality(past)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ev = ev_mod.label(ingest.detector_frame(ingest.report_rows(past)))
    sp = ev[(ev["class"] == "spike") & ev["valid"].astype(bool)]
    return {"days": int(past["date"].nunique()), "first_day": str(past["date"].min()),
            "mean_completeness": float(q["completeness"].mean()) if len(q) else 0.0,
            "spikes": int(len(sp)),
            "spikes_not_irradiance": int((sp["cause"] != "irradiance").sum())}


def build_summary(df, date=None, source="", test_note=None, now_local=None, notes=()):
    """Everything the page and the message show, as plain numbers. Returns
    (summary, day rows, event table, clear-sky irradiance per day row)."""
    date, day = pick_day(df, date, now_local)
    try:
        g_clear = _clear_sky(day)
    except Exception as e:              # the page is still worth having without it
        g_clear, notes = None, [*notes, f"clear-sky curve not available ({e})"]
    comp = completeness(day, date, now_local)
    checks = sensor_checks(day, g_clear)
    ev, sp = spikes(day)
    level = max([RANK[comp["status"]]] + [RANK[c["status"]] for c in checks])
    reasons = []
    if comp["status"] != OK:
        reasons.append(f"data {comp['share']:.0%} complete, longest gap "
                       f"{_dur(comp['longest_gap_s'])}")
    reasons += [f"{c['name']}: {c['note'] or c['value']}" for c in checks
                if c["status"] in (CHECK, BAD)]
    summary = {"date": date, "source": source, "test_note": test_note,
               "verdict": VERDICT[level], "reasons": reasons, "completeness": comp,
               "checks": checks, "numbers": day_numbers(day, comp["expected"]), "spikes": sp,
               "detector": detector_rows(day),
               "campaign": campaign(df, date), "notes": list(notes),
               "limits": "screening limits [ASSUMPTION], see analysis/daily_report.py"}
    return summary, day, ev, g_clear


# --- the page ------------------------------------------------------------------------------

def _style():
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "Liberation Sans", "Helvetica", "DejaVu Sans"],
        "font.size": 8.5, "axes.titlesize": 9, "axes.labelsize": 8.5,
        "axes.edgecolor": MUTED, "axes.labelcolor": INK, "text.color": INK,
        "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelsize": 8,
        "ytick.labelsize": 8, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False, "pdf.fonttype": 42})


def _tile(fig, x, y, w, h, label, value, sub="", colour=INK):
    ax = fig.add_axes([x, y, w, h])
    ax.axis("off")
    ax.add_patch(FancyBboxPatch((0.01, 0.03), 0.98, 0.94, boxstyle="round,pad=0,rounding_size=0.06",
                                fc="#f6f5f2", ec=GRID, lw=0.8, transform=ax.transAxes))
    ax.text(0.07, 0.78, label, fontsize=8, color=MUTED, va="center", transform=ax.transAxes)
    ax.text(0.07, 0.47, value, fontsize=15, color=colour, va="center", weight="bold",
            transform=ax.transAxes)
    ax.text(0.07, 0.17, sub, fontsize=7.5, color=MUTED, va="center", transform=ax.transAxes)


def _wrap(text, width, lines=None):
    """`text` in lines of `width` characters; what does not fit in `lines` of them ends in "…"."""
    return "\n".join(textwrap.wrap(text, width, max_lines=lines, placeholder=" …"))


def _with_breaks(day):
    """The day's rows with one empty row inside every hole, so plotted lines stop at a gap
    and do not bridge it."""
    step = day["t_local"].diff().dt.total_seconds()
    holes = day.index[step > 2.5 * config.DT_S]
    if len(holes) == 0:
        return day
    blank = pd.DataFrame({"t_local": day.loc[holes, "t_local"] - pd.Timedelta(seconds=1)})
    return (pd.concat([day, blank], ignore_index=True)
            .sort_values("t_local", kind="stable").reset_index(drop=True))


def render(summary, day, ev, g_clear, out):
    """Write the A4 page as PDF and PNG into `out`. Returns the two paths."""
    _style()
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    comp, num, sp = summary["completeness"], summary["numbers"], summary["spikes"]
    fig = plt.figure(figsize=A4)
    L, R = 0.07, 0.93
    W = R - L

    # header
    fig.text(L, 0.962, "NASIM daily data report", fontsize=17, weight="bold")
    camp = summary["campaign"]
    fig.text(L, 0.942, f"{summary['date']}  |  day {camp['days']} of the data since "
             f"{camp['first_day']}  |  source: {summary['source']}", fontsize=8.5, color=MUTED)
    colour = {"GOOD": STATUS_COLOUR[OK], "CHECK": STATUS_COLOUR[CHECK],
              "PROBLEM": STATUS_COLOUR[BAD]}[summary["verdict"]]
    ax = fig.add_axes([R - 0.19, 0.938, 0.19, 0.04])
    ax.axis("off")
    ax.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.08",
                                fc=colour, ec="none", transform=ax.transAxes))
    ax.text(0.5, 0.48, summary["verdict"], color="white", fontsize=14, weight="bold",
            ha="center", va="center", transform=ax.transAxes)
    if summary["test_note"]:
        fig.text(0.5, 0.925, f"TEST DATA, NOT MEASUREMENTS: {summary['test_note']}"[:130],
                 fontsize=8, color=STATUS_COLOUR[BAD], ha="center", weight="bold")
    why = ("Everything checked looks normal." if not summary["reasons"]
           else "Look at: " + "  |  ".join(_wrap(r, 95, 1) for r in summary["reasons"][:3])
           + (f"  (+{len(summary['reasons']) - 3} more below)"
              if len(summary["reasons"]) > 3 else ""))
    fig.text(L, 0.914, _wrap(why.replace("degC", "°C"), 125, 3), fontsize=8.5, va="top")

    # tiles
    y, h, gap = 0.805, 0.065, 0.010
    tw = (0.194, 0.152, 0.139, 0.164, 0.171)        # each as wide as its words need
    x = [L + sum(tw[:k]) + k * gap for k in range(5)]
    _tile(fig, x[0], y, tw[0], h, f"Data received ({comp['window']})", f"{comp['share']:.1%}",
          f"{comp['rows']} of {comp['expected']} rows"
          + (" so far" if comp["running"] else ""), STATUS_COLOUR[comp["share_status"]])
    _tile(fig, x[1], y, tw[1], h, "Longest gap",
          _dur(comp["longest_gap_s"]) if comp["gaps"] else "none",
          f"{len(comp['gaps'])} gap(s), {comp['restarts']} restart(s)",
          INK if comp["gap_status"] == OK else STATUS_COLOUR[comp["gap_status"]])
    _tile(fig, x[2], y, tw[2], h, "Hottest module",
          f"{_at_least(num, 't_mod', '≥ ')}{num['t_mod_max_C']:.1f} °C"
          if num["t_mod_max_C"] is not None else "no data",
          (f"at {num['t_mod_max_at']}" + (f", air {num['t_air_then_C']:.1f} °C"
                                          if num["t_air_then_C"] is not None else ""))
          if num["t_mod_max_C"] is not None else "no back sensor")
    hot, lost = _time_hot(num, "≥ ")
    basis = f"without {', '.join(num['t_mod_without'])}" if num["t_mod_without"] else "mean of T1-T5"
    _tile(fig, x[3], y, tw[3], h, f"Module above {T_HOT_C:.0f} °C", hot,
          lost or (basis if num["t_mod_hot_s"] is not None else ""))
    cause = sp["by_cause"]
    _tile(fig, x[4], y, tw[4], h, "Spikes (≥ 3 °C in 10 min)",
          str(sp["spikes"]) if sp["usable_rows"] else "no data",
          "" if not sp["usable_rows"]
          else f"largest {sp['largest_C']:.1f} °C at {sp['largest_at']}" if sp["spikes"]
          else f"{sp['minor']} smaller rise(s)")

    # plots
    day = _with_breaks(day)
    t = day["t_local"]
    if g_clear is not None:
        g_clear = pd.Series(g_clear, index=day.index[day["t_utc"].notna()]).reindex(day.index)
    x0 = pd.Timestamp(f"{summary['date']} 05:00")
    x1 = pd.Timestamp(f"{summary['date']} 19:00")
    top, ph, pg = 0.775, 0.094, 0.022
    axes = []
    for k in range(3):
        axes.append(fig.add_axes([L + 0.03, top - (k + 1) * ph - k * pg, W - 0.03, ph],
                                 sharex=axes[0] if axes else None))
    a_g, a_t, a_p = axes
    if g_clear is not None:
        a_g.plot(t, g_clear, color=MUTED, lw=0.9, ls="--", label="clear sky (model)")
    a_g.plot(t, day["irradiance"], color=ORANGE, lw=0.9, label="measured")
    a_g.set_ylabel("Sun, W/m²")
    a_g.set_ylim(bottom=0)
    a_g.legend(loc="lower right", bbox_to_anchor=(1.0, 0.98), frameon=False, fontsize=7.5,
               ncol=2, borderaxespad=0)
    counted = ingest.counted_probes(day)
    good, bad = day[BACK_SENSORS].where(counted), day[BACK_SENSORS].where(~counted)
    a_t.fill_between(t, good.min(axis=1), good.max(axis=1), color=BLUE, alpha=0.22, lw=0,
                     label="back sensors, range")
    for k, s in enumerate(bad.columns[bad.notna().any()]):
        a_t.plot(t, bad[s], color=MUTED, lw=0.9, ls=":", label=None if k else "left out")
    a_t.plot(t, good.mean(axis=1), color=BLUE, lw=1.0, label="module (their mean)")
    a_t.plot(t, day["T_ambient"], color=AQUA, lw=0.9, label="air")
    a_t.set_ylabel("Temperature, °C")
    valid_ev = ev[ev["valid"].astype(bool)] if len(ev) else ev
    first = True
    for _, e in valid_ev[valid_ev["class"] == "spike"].iterrows():
        for a in (a_g, a_t):
            a.axvspan(pd.Timestamp(e["start"]), pd.Timestamp(e["end"]), color=VIOLET,
                      alpha=0.25, lw=0, label="spike" if first and a is a_t else None)
        first = False
    a_t.legend(loc="lower right", bbox_to_anchor=(1.0, 0.98), frameon=False, fontsize=7.5,
               ncol=5, borderaxespad=0)
    a_p.plot(t, day["power"], color=VIOLET, lw=0.9)
    a_p.set_ylabel("Module power, W")
    a_p.set_ylim(bottom=0)
    # missing data, drawn on every panel as a grey band
    for g in comp["gaps"]:
        g0 = pd.Timestamp(f"{summary['date']} {g['start']}")
        g1 = pd.Timestamp(f"{summary['date']} {g['end']}")
        for a in axes:
            a.axvspan(g0, g1, color="#c8372d", alpha=0.10, lw=0)
    if comp["gaps"]:
        a_p.text(0.995, 0.9, "red bands = no data", transform=a_p.transAxes, ha="right",
                 fontsize=7.5, color=STATUS_COLOUR[BAD])
    for a in axes:
        a.set_xlim(x0, x1)
        a.xaxis.set_major_locator(mdates.HourLocator(interval=2))
        a.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        a.yaxis.set_major_locator(plt.MaxNLocator(4))
    for a in axes[:-1]:
        plt.setp(a.get_xticklabels(), visible=False)
    a_p.set_xlabel("Makkah time")

    # sensor table
    y = 0.385
    fig.text(L, y, "Sensor checks", fontsize=10.5, weight="bold")
    fig.text(L + 0.25, y, "● ok", color=STATUS_COLOUR[OK], fontsize=8)
    fig.text(L + 0.30, y, "● look at it", color=STATUS_COLOUR[CHECK], fontsize=8)
    fig.text(L + 0.385, y, "● problem", color=STATUS_COLOUR[BAD], fontsize=8)
    fig.text(L + 0.46, y, "● not recorded", color=STATUS_COLOUR[NA], fontsize=8)
    y -= 0.008
    for c in summary["checks"]:
        y -= 0.0185
        fig.text(L, y, "●", color=STATUS_COLOUR[c["status"]], fontsize=11, va="center")
        fig.text(L + 0.022, y, c["name"], fontsize=8.5, va="center")
        fig.text(L + 0.21, y, c["value"].replace("degC", "°C").replace("W/m2", "W/m²"),
                 fontsize=8.5, va="center")
        fig.text(L + 0.47, y, _wrap(c["note"].replace("degC", "°C"), 62, 2), fontsize=7.5,
                 va="center", color=MUTED, linespacing=0.95)
    fig.add_artist(plt.Line2D([L, R], [y - 0.014, y - 0.014], color=GRID, lw=0.8))

    # spikes and gaps, side by side
    y -= 0.034
    fig.text(L, y, "Thermal spikes today", fontsize=10.5, weight="bold")
    fig.text(L + 0.47, y, "Gaps in the data", fontsize=10.5, weight="bold")
    yl = y - 0.006
    spk = valid_ev[valid_ev["class"] == "spike"] if len(valid_ev) else valid_ev
    words = {"irradiance": "sun came back", "non_irradiance": "not the sun (wind?)",
             "mixed": "mixed"}
    if len(spk) == 0:
        none = "None today." if sp["usable_rows"] else "No data."
        fig.text(L, yl - 0.018, none + (f" {sp['minor']} smaller rise(s) of 2-3 °C."
                                        if sp["minor"] else ""), fontsize=8.5)
    for k, (_, e) in enumerate(spk.sort_values("size_C", ascending=False).head(5).iterrows()):
        yl -= 0.018
        fig.text(L, yl, f"{_hm(e['start'])}", fontsize=8.5)
        fig.text(L + 0.055, yl, f"+{e['size_C']:.1f} °C in {e['duration_s'] / 60:.0f} min",
                 fontsize=8.5)
        fig.text(L + 0.20, yl, words.get(e["cause"], str(e["cause"])), fontsize=8.5,
                 color=MUTED)
    if len(spk) > 5:
        fig.text(L, yl - 0.018, f"... and {len(spk) - 5} more (largest shown)", fontsize=7.5,
                 color=MUTED)
    if sp["onboard_alarms"]:
        fig.text(L, y - 0.127, "On-board alarms: " + ", ".join(
            f"{k} {v}" for k, v in sp["onboard_alarms"].items()), fontsize=8, color=MUTED)
    fig.text(L, y - 0.142, _detector_words(summary["detector"]), fontsize=8,
             color=STATUS_COLOUR[CHECK])
    yr = y - 0.006
    if not comp["gaps"]:
        fig.text(L + 0.47, yr - 0.018, "None of 1 min or more.", fontsize=8.5)
    big = sorted(comp["gaps"], key=lambda g: -g["seconds"])[:5]
    for g in sorted(big, key=lambda g: g["start"]):
        yr -= 0.018
        fig.text(L + 0.47, yr, f"{g['start']} to {g['end']}", fontsize=8.5)
        fig.text(L + 0.60, yr, _dur(g["seconds"]), fontsize=8.5, color=MUTED)
    if len(comp["gaps"]) > 5:
        fig.text(L + 0.47, yr - 0.018, f"... and {len(comp['gaps']) - 5} shorter",
                 fontsize=7.5, color=MUTED)

    # footer
    energy = (f"Energy into the charge controller {_at_least(num, 'power', '≥ ')}{num['energy_Wh']:.0f} Wh, "
              if num["energy_Wh"] is not None else "")
    sun = (f"sun {_at_least(num, 'sun', '≥ ')}{num['irradiation_kWh_m2']:.2f} kWh/m². "
           if num["irradiation_kWh_m2"] is not None else "")
    foot = (f"{energy}{sun}Campaign so far: {camp['days']} day(s), "
            f"{camp['mean_completeness']:.0%} complete on average, {camp['spikes']} spike(s) "
            f"({camp['spikes_not_irradiance']} not caused by the sun returning).")
    fig.text(L, 0.060, _wrap(foot, 125), fontsize=8.5, va="top")
    small = " ".join([*summary["notes"],
                      f"{T_HOT_C:.0f} °C is a round number to compare days with, not a limit. "
                      "Power is what the charge controller takes from the module, not its maximum "
                      "power. Spikes are labelled offline (analysis/events.py). The colours follow "
                      "screening limits chosen for a daily look, not sensor specifications."])
    fig.text(L, 0.032, _wrap(small, 155, 3), fontsize=7, color=MUTED, va="top")

    stem = out / f"NASIM_daily_{summary['date']}"
    fig.savefig(stem.with_suffix(".pdf"))
    fig.savefig(stem.with_suffix(".png"), dpi=150)
    plt.close(fig)
    return stem.with_suffix(".pdf"), stem.with_suffix(".png")


# --- Telegram ------------------------------------------------------------------------------

def telegram_text(summary, label="PV rig", due=None):
    """The short message. `due` (due_day) adds a line when the data is older than that day."""
    comp, num, sp = summary["completeness"], summary["numbers"], summary["spikes"]
    mark = {"GOOD": "OK"}.get(summary["verdict"], summary["verdict"])
    lines = []
    if summary["test_note"]:
        lines.append("TEST, not measurements")
    lines.append(f"{label} daily report {summary['date']}"
                 + (" so far" if comp["running"] else "") + f": {mark}")
    gap = (f", longest gap {_dur(comp['longest_gap_s'])} at "
           f"{max(comp['gaps'], key=lambda g: g['seconds'])['start']}" if comp["gaps"] else
           ", no gaps")
    lines.append(f"Data: {comp['share']:.1%} of {comp['window']} ({comp['rows']}/"
                 f"{comp['expected']} rows){gap}")
    bad = [c for c in summary["checks"] if c["status"] in (CHECK, BAD)]
    if bad:
        lines += [_wrap(f"- {c['name']}: {c['note'] or c['value']}", 200, 1) for c in bad[:4]]
        if len(bad) > 4:
            lines.append(f"- and {len(bad) - 4} more in the PDF")
    else:
        lines.append("Sensors: all checks passed")
    if num["g_peak_Wm2"] is not None:
        least = _at_least(num, "sun", "at least ")
        lines.append(f"Sun: peak {least}{num['g_peak_Wm2']:.0f} W/m2, "
                     f"{least}{num['irradiation_kWh_m2']:.2f} kWh/m2")
    if num["t_mod_max_C"] is not None:
        air = f" (air {num['t_air_then_C']:.1f})" if num["t_air_then_C"] is not None else ""
        lines.append(f"Module: max {_at_least(num, 't_mod', 'at least ')}{num['t_mod_max_C']:.1f} degC "
                     f"at {num['t_mod_max_at']}{air}")
        hot, lost = _time_hot(num, "at least ")
        lines.append(f"Module above {T_HOT_C:.0f} degC: {hot}" + (f" ({lost})" if lost else ""))
    else:
        lines.append("Module: no usable back sensor")
    if sp["spikes"]:
        c = sp["by_cause"]
        lines.append(f"Spikes: {sp['spikes']} ({c.get('irradiance', 0)} sun returning, "
                     f"{sp['spikes'] - c.get('irradiance', 0)} other), largest "
                     f"{sp['largest_C']:.1f} degC at {sp['largest_at']}")
    elif sp["usable_rows"]:
        lines.append(f"Spikes: none ({sp['minor']} smaller rises)")
    else:
        lines.append("Spikes: no data")
    if _detector_words(summary["detector"]):
        lines.append(_detector_words(summary["detector"]))
    camp = summary["campaign"]
    lines.append(f"Campaign: day {camp['days']}, {camp['spikes']} spikes so far")
    if due and summary["date"] < due and not summary["test_note"]:
        lines.append(f"NOTE: the newest data is from {summary['date']}, not from {due}. "
                     "Copy the SD card or check the logger.")
    return "\n".join(lines)


def send_document(client, path, caption=""):
    """Upload one file to the chat of `client` (scada.notify.TelegramClient) with the Bot
    API's sendDocument. Errors come back as scada.notify.TelegramError without the token."""
    from scada import notify
    path = pathlib.Path(path)
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (("chat_id", str(client.chat_id)), ("caption", caption[:1000])):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                     f"{value}\r\n".encode("utf-8"))
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
                 f'filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
                 .encode("utf-8") + path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    req = urllib.request.Request(
        f"{client.api_url}/bot{client.token}/sendDocument", method="POST",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=max(client.timeout, 30.0)) as r:
            body = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise notify.TelegramError(client._redact(f"HTTP {e.code}: {e.reason}")) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise notify.TelegramError(
            client._redact(f"Telegram not reachable: {getattr(e, 'reason', e)}")) from None
    if not isinstance(body, dict) or not body.get("ok"):
        raise notify.TelegramError("Telegram refused the document")
    return body.get("result")


def send(summary, pdf, out_dir, config_path=None, resend=False, client=None, due=None,
         log=print):
    """Send the message and the PDF once per day of data, and once more if the first went out
    while the day was still running. Returns True if sent."""
    from scada import notify
    marker = pathlib.Path(out_dir) / ("sent-so-far.json" if summary["completeness"]["running"]
                                      else "sent.json")
    if marker.exists() and not resend:
        log(f"already sent for {summary['date']} ({marker}); use --resend to send again")
        return False
    if client is None:
        path = config_path or notify.CONFIG_PATH
        cfg = notify.load_config(path)
        try:            # newer notify: keeps the config file right when a group's ID changes
            client = notify.TelegramClient.from_config(cfg, path=path)
        except TypeError:
            client = notify.TelegramClient.from_config(cfg)
        label = cfg.label
    else:
        label = "PV rig"
    text = telegram_text(summary, label, due)
    client.send(text)
    send_document(client, pdf, f"{label} daily report {summary['date']}")
    marker.write_text(json.dumps({"date": summary["date"], "sent_wall":
                                  datetime.datetime.now(datetime.timezone.utc).isoformat()}))
    return True


# --- command line ----------------------------------------------------------------------------

def run(data=None, db=None, date=None, out="out/daily", telegram=False, allow_test=False,
        resend=False, config_path=None, client=None, now=None, log=print):
    """Build the report of one day. Returns (summary, folder of the day's files)."""
    notes, test_note = [], None
    if db:
        df, mode = load_historian(db)
        source = f"SCADA historian ({pathlib.Path(db).name})"
        lacking = [n for c, n in (("bat_V", "battery"), ("T_encl", "box temperature"),
                                  ("probe_flag", "probe flags")) if df[c].isna().all()]
        if lacking:
            notes.append("Read from the SCADA historian: " + ", ".join(lacking)
                         + " not recorded there.")
        if mode != "live":
            test_note = f"a '{mode}' historian"
    else:
        df, warned = load_folder(data)
        source = f"logger files (folder {pathlib.Path(data).name})"
        notes += [w.split(" (see df.attrs")[0][:160] + "." for w in warned[:2]]
        sentinel = pathlib.Path(data) / SENTINEL
        if sentinel.exists():
            test_note = sentinel.read_text(encoding="utf-8").strip()[:110]
    now = now or pd.Timestamp.now(tz=config.TZ)
    now_local = now.tz_localize(None)
    summary, day, ev, g_clear = build_summary(df, date, source, test_note, now_local, notes)
    folder = pathlib.Path(out) / summary["date"]
    pdf, png = render(summary, day, ev, g_clear, folder)
    text = telegram_text(summary, due=due_day(now_local))
    (folder / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    (folder / "telegram.txt").write_text(text + "\n", encoding="utf-8")
    ev.to_csv(folder / "spikes.csv", index=False)
    log(text)
    log(f"\nwrote {pdf}")
    if telegram:
        if test_note and not allow_test:
            log("not sent: this is test data (add --allow-test to send it labelled TEST)")
        elif send(summary, pdf, folder, config_path, resend, client, due_day(now_local), log):
            log("sent to Telegram")
    return summary, folder


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--data", default=None,
                   help="folder with the logger's YYYYMMDD.csv files (default: data/raw)")
    g.add_argument("--db", help="SCADA historian file instead of a folder")
    ap.add_argument("--date", help="local date YYYY-MM-DD (default: the newest day)")
    ap.add_argument("--out", default="out/daily")
    ap.add_argument("--telegram", action="store_true",
                    help="send the message and the PDF (scada/telegram.local.json)")
    ap.add_argument("--allow-test", action="store_true",
                    help="send even when the data is synthetic or replayed, labelled TEST")
    ap.add_argument("--resend", action="store_true", help="send again for the same day")
    ap.add_argument("--config", default=None, help="Telegram config file")
    a = ap.parse_args(argv)
    from scada import notify
    try:
        run(a.data or (None if a.db else "data/raw"), a.db, a.date, a.out, a.telegram,
            a.allow_test, a.resend, a.config)
    except (FileNotFoundError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except (notify.ConfigError, notify.TelegramError) as e:
        print(f"report written, but Telegram failed: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
